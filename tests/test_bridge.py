import asyncio
import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app import bridge, db, llm, trace
from tests.helpers import messages, setup_project, wait_for


@pytest.fixture
def turn(login, monkeypatch):
    """A coding bot with a running turn registered on the bridge. Returns (owner client, token, ids)."""
    monkeypatch.setenv("TB_MODELS", "gpt-4o,claude-opus-5-5")
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = a.post(f"/api/projects/{pid}/bots", json={"name": "Coder", "model": "claude-opus-5-5",
                                                    "kind": "coding"}).json()
    uid = a.get("/api/me").json()["id"]
    with db.Session(db.get_engine()) as s:
        t = db.Turn(bot_id=bot["id"], chat_id=chat, requested_by=uid, status="running")
        s.add(t)
        s.commit()
        s.refresh(t)
        turn_id = t.id
    token = bridge.issue(turn_id, asyncio.Event())
    yield a, token, {"project": pid, "chat": chat, "bot": bot["id"], "turn": turn_id, "user": uid}
    bridge.revoke(token)
    trace.forget(turn_id)


@pytest.fixture
def client():
    with TestClient(bridge.app) as c:
        yield c


def _rpc(c, token, method, params=None, id_=1):
    r = c.post("/mcp", headers={"Authorization": f"Bearer {token}"},
               json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_token_required_and_revoked_tokens_refused(client, turn):
    _, token, _ = turn
    body = {"model": "claude-opus-5-5", "messages": []}
    assert client.post("/anthropic/v1/messages", json=body).status_code == 401
    assert client.post("/anthropic/v1/messages", json=body, headers={"x-api-key": "nope"}).status_code == 401
    bridge.revoke(token)
    assert client.post("/mcp", headers={"Authorization": f"Bearer {token}"}, json={}).status_code == 401


def test_nothing_else_is_reachable(client, turn):
    _, token, _ = turn
    h = {"x-api-key": token}
    assert client.get("/anthropic/v1/messages", headers=h).status_code == 405
    assert client.post("/anthropic/v1/complete", headers=h, json={}).status_code == 404
    assert client.get("/api/me", headers=h).status_code == 404


def test_proxy_forwards_claude_with_the_apps_identity(client, turn, monkeypatch):
    _, token, _ = turn
    monkeypatch.delenv("TB_LLM_BASE_URL", raising=False)
    monkeypatch.setattr(llm, "_bearer", lambda scope: "mi-token")
    seen = {}

    def upstream(request: httpx.Request):
        seen.update(url=str(request.url), auth=request.headers.get("authorization"),
                    key=request.headers.get("x-api-key"), beta=request.headers.get("anthropic-beta"))
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=b"event: message_start\ndata: {}\n\n")
    monkeypatch.setattr(llm, "_transport", httpx.MockTransport(upstream))
    r = client.post("/anthropic/v1/messages?beta=true", json={"model": "claude-opus-5-5", "messages": []},
                    headers={"x-api-key": token, "anthropic-version": "2023-06-01", "anthropic-beta": "b1"})
    assert r.status_code == 200 and r.text.startswith("event: message_start")
    assert seen["url"].endswith("/anthropic/v1/messages?beta=true") and seen["auth"] == "Bearer mi-token"
    assert seen["key"] is None and seen["beta"] == "b1"  # the turn token never leaves the bridge


def test_proxy_refuses_other_models(client, turn):
    _, token, _ = turn
    r = client.post("/anthropic/v1/messages", json={"model": "gpt-4o", "messages": []}, headers={"x-api-key": token})
    assert r.status_code == 403


@pytest.mark.parametrize("endpoint", ["chat/completions", "responses"])
def test_openai_proxy_identity_stream_and_trace(client, turn, monkeypatch, endpoint):
    _, token, ids = turn
    with db.Session(db.get_engine()) as s:
        bot = s.get(db.Bot, ids["bot"])
        bot.engine = "opencode"
        s.add(bot)
        s.commit()
    monkeypatch.delenv("TB_LLM_BASE_URL", raising=False)
    monkeypatch.setattr(llm, "_bearer", lambda scope: "mi-token")
    seen = {}
    data = {"usage": {"prompt_tokens": 12, "completion_tokens": 4}, "choices": []}
    if endpoint == "responses":
        data = {"type": "response.completed", "response": {
            "usage": {"input_tokens": 12, "output_tokens": 4}, "output": []}}
    stream = f"data: {json.dumps(data)}\n\ndata: [DONE]\n\n".encode()

    def upstream(request):
        seen.update(url=str(request.url), headers=request.headers, body=json.loads(request.content))
        return httpx.Response(200, headers={"content-type": "text/event-stream", "x-request-id": "r1"},
                              content=stream)
    monkeypatch.setattr(llm, "_transport", httpx.MockTransport(upstream))
    body = {"model": "gpt-4o", "stream": True}
    body.update({"input": "hoi", "instructions": "wees kort"} if endpoint == "responses" else {
        "max_tokens": 64, "messages": [{"role": "system", "content": "wees kort"}, {"role": "user", "content": "hoi"}]})
    r = client.post(f"/openai/v1/{endpoint}", json=body, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.content == stream and r.headers["x-request-id"] == "r1"
    assert seen["url"].endswith(f"/openai/v1/{endpoint}")
    assert seen["headers"]["authorization"] == "Bearer mi-token"
    assert "api-key" not in seen["headers"] and token not in str(seen)
    expected = dict(body)
    if endpoint == "chat/completions":
        expected["max_completion_tokens"] = expected.pop("max_tokens")
    assert seen["body"] == expected
    with db.Session(db.get_engine()) as s:
        call = s.exec(select(db.LlmCall).where(db.LlmCall.turn_id == ids["turn"])).one()
        assert (call.input_tokens, call.output_tokens) == (12, 4)
        assert s.get(db.PromptBlob, call.system_sha).content == "wees kort"
        assert trace.request_messages(s, call) == [{"role": "user", "content": "hoi"}]
        counted = s.exec(select(db.Usage).where(db.Usage.turn_id == ids["turn"])).one()
        assert (counted.input_tokens, counted.output_tokens) == (12, 4)


@pytest.mark.parametrize("engine,rows", [("opencode", 2), ("claude-code", 0)])
def test_bridge_counts_all_opencode_calls_without_double_counting_claude(client, turn, monkeypatch, engine, rows):
    _, token, ids = turn
    with db.Session(db.get_engine()) as s:
        bot = s.get(db.Bot, ids["bot"])
        bot.engine = engine
        s.add(bot)
        s.commit()
    monkeypatch.setenv("TB_LLM_BASE_URL", "https://foundry.test")
    events = [
        {"type": "message_start", "message": {"usage": {
            "input_tokens": 10, "cache_read_input_tokens": 3, "cache_creation_input_tokens": 2}}},
        {"type": "message_delta", "usage": {"output_tokens": 7}},
    ]
    raw = "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode()
    monkeypatch.setattr(llm, "_transport", httpx.MockTransport(lambda request: httpx.Response(
        200, content=raw, headers={"content-type": "text/event-stream"})))
    for _ in range(2):  # also calls that do not appear in the CLI's top-level stream, such as a subagent
        r = client.post("/anthropic/v1/messages", json={"model": "claude-opus-5-5", "messages": []},
                        headers={"x-api-key": token})
        assert r.status_code == 200
    with db.Session(db.get_engine()) as s:
        counts = s.exec(select(db.Usage).where(db.Usage.turn_id == ids["turn"])).all()
        assert len(counts) == rows
        assert all((u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens) == (15, 7, 3, 2)
                   for u in counts)


@pytest.mark.parametrize("endpoint", ["chat/completions", "responses"])
def test_openai_proxy_auth_allowlist_and_upstream_errors(client, turn, monkeypatch, endpoint):
    _, token, _ = turn
    path = f"/openai/v1/{endpoint}"
    assert client.post(path, json={"model": "gpt-4o"}).status_code == 401
    h = {"api-key": token}
    for model in ("claude-opus-5-5", "unknown", "github:openai/gpt-4o", ["gpt-4o"]):
        assert client.post(path, json={"model": model}, headers=h).status_code == 403
    assert client.post(path, json=[], headers=h).status_code == 400
    monkeypatch.setenv("TB_LLM_BASE_URL", "https://foundry.test")
    monkeypatch.setenv("TB_LLM_API_KEY", "upstream-key")

    def upstream(request):
        assert request.headers["api-key"] == "upstream-key" and "authorization" not in request.headers
        return httpx.Response(429, json={"error": {"message": "quota"}}, headers={"retry-after": "9"})
    monkeypatch.setattr(llm, "_transport", httpx.MockTransport(upstream))
    r = client.post(path, json={"model": "gpt-4o"}, headers=h)
    assert r.status_code == 429 and r.json()["error"]["message"] == "quota"
    assert r.headers["retry-after"] == "9"
    bridge.revoke(token)
    assert client.post(path, json={"model": "gpt-4o"}, headers=h).status_code == 401


def test_opencode_permissions_use_existing_cards_and_fail_closed(client, turn):
    a, token, ids = turn
    headers = {"Authorization": f"Bearer {token}"}
    for name in ("read", "grep", "todowrite", "teambots_scm_push"):
        assert client.post("/opencode/permission", json={"tool_name": name}, headers=headers).json() == {
            "decision": "allow"}
    out = {}
    thread = threading.Thread(target=lambda: out.update(result=client.post(
        "/opencode/permission", json={"tool_name": "bash", "input": {"command": "ls"}}, headers=headers).json()))
    thread.start()
    card = wait_for(lambda: next((m for m in messages(a, ids["chat"]) if m["kind"] == "approval"), None))
    assert card["meta"]["tool"] == "Bash"
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "deny"})
    thread.join(10)
    assert out["result"]["decision"] == "deny"
    with db.Session(db.get_engine()) as s:
        bot = s.get(db.Bot, ids["bot"])
        bot.auto_approve = True
        s.add(bot)
        s.commit()
    assert client.post("/opencode/permission", json={"tool_name": "bash", "input": {"command": "ls"}},
                       headers=headers).json()["decision"] == "allow"
    r = client.post("/opencode/permission", json={"tool_name": "bash", "input": {"command": "sleep 600"}},
                    headers=headers)
    assert r.json()["decision"] == "deny" and "30 seconds" in r.json()["reason"]
    bridge.revoke(token)
    assert client.post("/opencode/permission", json={"tool_name": "read"}, headers=headers).status_code == 401


def test_mcp_offers_approve_chat_and_scm_tools_only_when_enabled(client, turn):
    _, token, ids = turn
    init = _rpc(client, token, "initialize", {"protocolVersion": "2025-06-18"})
    assert init["serverInfo"]["name"] == "teambots" and "tools" in init["capabilities"]
    assert [t["name"] for t in _rpc(client, token, "tools/list")["tools"]] == ["approve", "browser_screenshot", "drawio_render", "browser_open", "browser_click",
        "browser_type", "browser_press", "browser_snapshot", "screen", "list_chats", "read_chat", "post_chat", "request_secret",
        "schedule_create", "schedule_list", "schedule_delete", "deliverable_set", "chat_notes_append", "chat_notes_set", "chat_rename", "use_skill", "skill_manage"]
    with db.Session(db.get_engine()) as s:
        p = s.get(db.Project, ids["project"])
        p.scm_provider, p.scm_org, p.scm_project = "azure-devops", "ictnv", "Center of Innovation"
        b = s.get(db.Bot, ids["bot"])
        b.scm_enabled = True
        s.add(p)
        s.add(b)
        s.commit()
    names = [t["name"] for t in _rpc(client, token, "tools/list")["tools"]]
    assert names[0] == "approve" and "scm_push" in names


def _approve_in_background(client, token, tool, tool_input):
    out = {}

    def call():
        out["result"] = _rpc(client, token, "tools/call",
                             {"name": "approve", "arguments": {"tool_name": tool, "input": tool_input}})
    th = threading.Thread(target=call)
    th.start()
    return th, out


@pytest.mark.parametrize("decision,behavior", [("allow_once", "allow"), ("deny", "deny")])
def test_approve_asks_the_requester_in_the_chat(client, turn, decision, behavior):
    a, token, ids = turn
    th, out = _approve_in_background(client, token, "Bash", {"command": "rm -rf build"})
    card = wait_for(lambda: next((m for m in messages(a, ids["chat"]) if m["kind"] == "approval"), None))
    assert card["meta"]["tool"] == "Bash" and card["meta"]["args"] == {"command": "rm -rf build"}
    assert a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": decision}).status_code == 200
    th.join(10)
    import json
    answer = json.loads(out["result"]["content"][0]["text"])
    assert answer["behavior"] == behavior
    if behavior == "allow":
        assert answer["updatedInput"] == {"command": "rm -rf build"}


def test_allow_always_is_remembered_per_bot_and_chat(client, turn):
    a, token, ids = turn
    with db.Session(db.get_engine()) as s:
        s.add(db.AlwaysAllow(bot_id=ids["bot"], chat_id=ids["chat"], tool="Edit"))
        s.commit()
    r = _rpc(client, token, "tools/call", {"name": "approve", "arguments": {"tool_name": "Edit", "input": {"x": 1}}})
    assert '"allow"' in r["content"][0]["text"]
    assert not [m for m in messages(a, ids["chat"]) if m["kind"] == "approval"]


def test_scm_write_through_mcp_needs_approval(client, turn, monkeypatch):
    a, token, ids = turn
    with db.Session(db.get_engine()) as s:
        p = s.get(db.Project, ids["project"])
        p.scm_provider, p.scm_org, p.scm_project = "azure-devops", "ictnv", "Center of Innovation"
        b = s.get(db.Bot, ids["bot"])
        b.scm_enabled = True
        s.add(p)
        s.add(b)
        s.commit()
    from app import tools
    ran = []

    async def fake_execute(ctx, name, args):
        ran.append((name, args, ctx.requester.id))
        return "gepusht"
    monkeypatch.setattr(tools, "execute", fake_execute)
    out = {}
    th = threading.Thread(target=lambda: out.update(r=_rpc(client, token, "tools/call", {
        "name": "scm_push", "arguments": {"repo": "teambots", "branch": "main"}})))
    th.start()
    card = wait_for(lambda: next((m for m in messages(a, ids["chat"]) if m["kind"] == "approval"), None))
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_once"})
    th.join(10)
    assert out["r"]["content"][0]["text"] == "gepusht" and ran == [("scm_push", {"repo": "teambots", "branch": "main"},
                                                                    ids["user"])]
    with db.Session(db.get_engine()) as s:
        assert s.exec(select(db.Approval)).one().tool == "scm_push"


def test_own_mcp_tools_get_no_second_card(client, turn):
    """scm tools approve themselves; Claude Code's permission prompt for them passes straight through."""
    a, token, ids = turn
    r = _rpc(client, token, "tools/call", {"name": "approve", "arguments": {
        "tool_name": "mcp__teambots__scm_push", "input": {"repo": "x"}}})
    assert '"allow"' in r["content"][0]["text"]
    assert not [m for m in messages(a, ids["chat"]) if m["kind"] == "approval"]


def test_mcp_reads_another_chat_without_approval(client, turn):
    a, token, ids = turn
    other = a.post(f"/api/projects/{ids['project']}/chats", json={"name": "ontwerp"}).json()["id"]
    a.post(f"/api/chats/{other}/messages", json={"content": "we kiezen voor optie B"})
    out = _rpc(client, token, "tools/call", {"name": "read_chat", "arguments": {"chat": "ontwerp"}})
    assert not out["isError"] and "we kiezen voor optie B" in out["content"][0]["text"]
