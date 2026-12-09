"""The MCP server: keys, transport, auth, rate limits, audit, scope and membership per tool, redaction, Origin."""
import json
from datetime import timedelta

import pytest
from sqlmodel import Session, select

from app import db
from app.mcp import keys
from tests.helpers import setup_project

H = {"Accept": "application/json, text/event-stream"}


def rpc(c, key, method, params=None, id_=1, headers=None):
    h = {**H, **({"Authorization": f"Bearer {key}"} if key else {}), **(headers or {})}
    return c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})


def call(c, key, name, **arguments):
    r = rpc(c, key, "tools/call", {"name": name, "arguments": arguments})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def data(result):
    assert not result["isError"], result
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]


def _add(s, model, **fields):
    row = model(**fields)
    s.add(row)
    s.commit()
    s.refresh(row)
    return row


@pytest.fixture
def world(login):
    (a, b), pid, main = setup_project(login, "a@ict.nl", "b@ict.nl")
    (c,), other_pid, other_chat = setup_project(login, "c@ict.nl")
    ua, ub = a.get("/api/me").json()["id"], b.get("/api/me").json()["id"]
    with Session(db.get_engine()) as s:
        bot = _add(s, db.Bot, project_id=pid, name="Dev", handle="dev")
        side = _add(s, db.Chat, project_id=pid, name="side")
        gone = _add(s, db.Chat, project_id=pid, name="gone", deleted_at=db.now())
        _add(s, db.Message, chat_id=main, author_user_id=ua, content="Kick-off: we kiezen Postgres")
        q = _add(s, db.Message, chat_id=side.id, author_bot_id=bot.id,
                 content="@a wil je Postgres? token: ghp_abcdefghijklmnopqrstuvwxyz0123456789")
        _add(s, db.Message, chat_id=gone.id, author_user_id=ub, content="geheim Postgres")
        _add(s, db.Message, chat_id=other_chat, author_user_id=ub, content="Postgres elders")
        _add(s, db.Question, chat_id=side.id, bot_id=bot.id, user_id=ua, requester_id=ua, message_id=q.id)
        _add(s, db.Mention, user_id=ua, chat_id=side.id, message_id=q.id)
        _add(s, db.Turn, bot_id=bot.id, chat_id=side.id, requested_by=ua, status="running", trigger_message_id=q.id)
        ids = {"pid": pid, "other_pid": other_pid, "main": main, "side": side.id, "gone": gone.id,
               "other_chat": other_chat, "ua": ua, "ub": ub}
    key = a.post("/api/me/api-keys", json={"name": "Grok"}).json()["key"]
    return a, key, ids


def test_key_lifecycle_only_hash_stored(world):
    a, key, _ = world
    assert key.startswith("tbk_")
    listed = a.get("/api/me/api-keys").json()
    assert listed[0]["status"] == "active" and listed[0]["scope"] == "read" and "key" not in listed[0]
    with Session(db.get_engine()) as s:
        row = s.exec(select(db.ApiKey)).one()
        assert key not in (row.key_hash, row.prefix) and row.key_hash == keys.key_hash(key)
    assert a.post("/api/me/api-keys", json={"name": "x", "expires_days": 400}).status_code == 422
    assert a.post("/api/me/api-keys", json={"name": "x", "scope": "admin"}).status_code == 422
    assert a.delete(f"/api/me/api-keys/{listed[0]['id']}").json()["status"] == "revoked"


def test_keys_can_not_manage_keys(client, world):
    _, key, _ = world
    r = client.get("/api/me/api-keys", headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 401


def test_initialize_and_list(client, world):
    _, key, _ = world
    r = rpc(client, key, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "t", "version": "1"}})
    res = r.json()["result"]
    assert r.headers["content-type"].startswith("application/json")
    assert res["protocolVersion"] == "2025-06-18" and res["serverInfo"]["name"] == "teambots"
    assert rpc(client, key, "initialize", {"protocolVersion": "1999-01-01"}).json()["result"]["protocolVersion"] \
        == "2025-06-18"
    assert client.post("/mcp", headers={**H, "Authorization": f"Bearer {key}"},
                       json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    names = [t["name"] for t in rpc(client, key, "tools/list").json()["result"]["tools"]]
    assert names == ["projects_list", "project_status", "chats_list", "chat_read", "chat_info", "chats_search", "my_open_items",
                     "tasks_list", "pr_status"]
    tool = rpc(client, key, "tools/list").json()["result"]["tools"][3]
    assert tool["annotations"]["readOnlyHint"] and tool["inputSchema"]["required"] == ["project_id", "chat_id"]
    assert client.get("/mcp").status_code == 405


@pytest.mark.parametrize("header", [None, "Bearer nope", "Bearer tbk_unknownunknownunknown", "Basic abc"])
def test_without_a_valid_key_401(client, world, header):
    r = client.post("/mcp", headers={**H, **({"Authorization": header} if header else {})},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401 and "Bearer" in r.headers["www-authenticate"]


def test_revoked_and_expired_keys_stop_working(client, world):
    a, key, _ = world
    assert rpc(client, key, "ping").status_code == 200
    with Session(db.get_engine()) as s:
        row = s.exec(select(db.ApiKey)).one()
        row.expires_at = db.now() - timedelta(seconds=1)
        s.add(row)
        s.commit()
    assert rpc(client, key, "ping").status_code == 401
    key2 = a.post("/api/me/api-keys", json={"name": "b"}).json()
    a.delete(f"/api/me/api-keys/{key2['id']}")
    assert rpc(client, key2["key"], "ping").status_code == 401


def test_x_api_key_header_works(client, world):
    _, key, _ = world
    r = client.post("/mcp", headers={**H, "X-API-Key": key}, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert r.status_code == 200


def test_origin_is_checked(client, world, monkeypatch):
    _, key, _ = world
    assert rpc(client, key, "ping", headers={"Origin": "https://evil.example"}).status_code == 403
    assert rpc(client, key, "ping", headers={"Origin": "http://testserver"}).status_code == 200
    monkeypatch.setenv("TB_MCP_ALLOWED_ORIGINS", "https://grok.com")
    assert rpc(client, key, "ping", headers={"Origin": "https://grok.com"}).status_code == 200


def test_bad_protocol_version_header(client, world):
    _, key, _ = world
    assert rpc(client, key, "ping", headers={"MCP-Protocol-Version": "2020-01-01"}).status_code == 400
    assert rpc(client, key, "ping", headers={"MCP-Protocol-Version": "2025-03-26"}).status_code == 200


def test_rate_limit_per_key(client, world, monkeypatch):
    _, key, _ = world
    monkeypatch.setenv("TB_MCP_RATE_PER_MINUTE", "3")
    codes = [rpc(client, key, "ping").status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_rate_limit_on_bad_keys(client, world, monkeypatch):
    monkeypatch.setenv("TB_MCP_AUTH_FAILURES_PER_MINUTE", "2")
    codes = [rpc(client, "tbk_wrongwrongwrongwrong", "ping").status_code for _ in range(3)]
    assert codes == [401, 401, 429]


def test_tools_stay_in_the_persons_projects(client, world):
    _, key, ids = world
    projects = data(call(client, key, "projects_list"))["projects"]
    assert [p["project_id"] for p in projects] == [ids["pid"]]
    chats = data(call(client, key, "chats_list", project_id=ids["pid"]))["chats"]
    assert {c["id"] for c in chats} == {ids["main"], ids["side"]}
    for name, args in [("chats_list", {"project_id": ids["other_pid"]}),
                       ("chat_read", {"project_id": ids["other_pid"], "chat_id": ids["other_chat"]}),
                       ("chat_read", {"project_id": ids["pid"], "chat_id": ids["other_chat"]}),
                       ("chat_read", {"project_id": ids["pid"], "chat_id": ids["gone"]}),
                       ("project_status", {"project_id": ids["other_pid"]}),
                       ("tasks_list", {"project_id": ids["other_pid"]}),
                       ("my_open_items", {"project_id": ids["other_pid"]})]:
        res = call(client, key, name, **args)
        assert res["isError"], (name, args)
    hits = data(call(client, key, "chats_search", project_id=ids["pid"], query="postgres"))["hits"]
    assert {h["chat_id"] for h in hits} == {ids["main"], ids["side"]}


def test_read_search_open_items_tasks(client, world):
    _, key, ids = world
    msgs = data(call(client, key, "chat_read", project_id=ids["pid"], chat_id=ids["side"]))["messages"]
    assert msgs[0]["author"] == "Dev (@dev)" and msgs[0]["author_type"] == "bot"
    mine = data(call(client, key, "my_open_items"))
    assert len(mine["questions"]) == 1 and len(mine["notifications"]) == 1 and len(mine["bot_tasks"]) == 1
    tasks = data(call(client, key, "tasks_list", project_id=ids["pid"]))["tasks"]
    assert [t["type"] for t in tasks] == ["bot_task"]
    status = data(call(client, key, "project_status", project_id=ids["pid"]))
    assert status["project_id"] == ids["pid"]


def test_secrets_are_redacted(client, world):
    _, key, ids = world
    out = call(client, key, "chat_read", project_id=ids["pid"], chat_id=ids["side"])
    text = out["content"][0]["text"]
    assert "ghp_abc" not in text and "[verborgen]" in text


def test_invalid_arguments_and_unknown_tool(client, world):
    _, key, ids = world
    res = call(client, key, "chat_read", project_id="x", chat_id=1)
    assert res["isError"] and "project_id" in res["content"][0]["text"]
    assert call(client, key, "chat_read", project_id=ids["pid"], chat_id=1, evil=1)["isError"]
    r = rpc(client, key, "tools/call", {"name": "drop_tables", "arguments": {}})
    assert r.json()["error"]["code"] == -32602
    assert rpc(client, key, "resources/list").json()["error"]["code"] == -32601


def test_scope_is_checked_per_tool(client, world, monkeypatch):
    from app.mcp import tools as mcp_tools
    _, key, _ = world
    write_tool = mcp_tools.Tool("post_message", "Post", "test", "write", mcp_tools.NoArgs, lambda s, u, a: {"ok": 1})
    monkeypatch.setitem(mcp_tools.TOOLS, "post_message", write_tool)
    names = [t["name"] for t in rpc(client, key, "tools/list").json()["result"]["tools"]]
    assert "post_message" not in names
    res = call(client, key, "post_message")
    assert res["isError"] and "scope read" in res["content"][0]["text"]


def test_every_call_is_audited_without_secrets(client, world):
    _, key, ids = world
    call(client, key, "chats_search", project_id=ids["pid"], query="password=hunter2secret")
    call(client, key, "chats_list", project_id=ids["other_pid"])
    rpc(client, "tbk_badbadbadbadbadbad", "ping")
    with Session(db.get_engine()) as s:
        rows = s.exec(select(db.McpAudit).order_by(db.McpAudit.id)).all()
    calls = [r for r in rows if r.method == "tools/call"]
    assert [(r.tool, r.outcome) for r in calls] == [("chats_search", "ok"), ("chats_list", "denied")]
    assert calls[0].user_id == ids["ua"] and calls[0].api_key_id is not None
    assert "hunter2" not in calls[0].arguments and "[verborgen]" in calls[0].arguments
    assert rows[-1].outcome == "unauthorized" and rows[-1].api_key_id is None
    assert all(key not in (r.arguments + r.detail) for r in rows)


def test_pr_status_azure_devops(client, world, monkeypatch):
    from app.scm.azure_devops import AzureDevOpsProvider
    _, key, ids = world
    with Session(db.get_engine()) as s:
        p = s.get(db.Project, ids["pid"])
        p.scm_provider, p.scm_org, p.scm_project = "azure-devops", "ictnv", "Center of Innovation"
        s.add(p)
        s.commit()
    seen = []

    async def fake_api(self, user_id, org, method, path, body):
        seen.append((user_id, method, path))
        return 200, json.dumps({"value": [{
            "pullRequestId": 7, "title": "feat: MCP", "status": "active", "isDraft": False,
            "repository": {"name": "teambots"}, "createdBy": {"displayName": "Koen"},
            "sourceRefName": "refs/heads/feature/mcp", "targetRefName": "refs/heads/main",
            "creationDate": "2026-11-26T10:00:00Z", "mergeStatus": "succeeded",
            "reviewers": [{"displayName": "Ralf", "vote": 10}], "_links": {"x": "https://secret?token=abcdefghijkl"}}]})
    monkeypatch.setattr(AzureDevOpsProvider, "api", fake_api)
    out = data(call(client, key, "pr_status", project_id=ids["pid"]))
    pr = out["pull_requests"][0]
    assert pr["id"] == 7 and pr["source_branch"] == "feature/mcp" and pr["reviewers"] == [
        {"name": "Ralf", "vote": "approved"}]
    assert pr["url"].endswith("/_git/teambots/pullrequest/7") and "_links" not in pr
    assert seen[0][0] == ids["ua"] and seen[0][1] == "GET" and "searchCriteria.status=active" in seen[0][2]


def test_pr_status_unlinked_project(client, world):
    _, key, ids = world
    res = call(client, key, "pr_status", project_id=ids["pid"])
    assert res["isError"] and "niet gekoppeld" in res["content"][0]["text"]


def test_v1_endpoints_need_the_session(client, world):
    a, key, ids = world
    assert a.get(f"/api/v1/projects/{ids['pid']}/chats").status_code == 200
    assert a.get(f"/api/v1/projects/{ids['pid']}/search", params={"q": "postgres"}).json()["hits"]
    assert client.get(f"/api/v1/projects/{ids['pid']}/chats",
                      headers={"Authorization": f"Bearer {key}"}).status_code == 401


def test_without_pepper_the_server_is_off(client, world, monkeypatch):
    _, key, _ = world
    monkeypatch.delenv("TB_SECRET_TEAMBOTS_MCP_KEY_PEPPER")
    keys._pepper.cache_clear()
    try:
        assert rpc(client, key, "ping").status_code == 503
    finally:
        keys._pepper.cache_clear()


@pytest.fixture
def writer(world):
    a, _, ids = world
    return a, a.post("/api/me/api-keys", json={"name": "Grok auto", "scope": "write"}).json()["key"], ids


def test_chat_post_starts_the_named_bot_and_is_labelled(client, writer, monkeypatch):
    from app import agent
    a, key, ids = writer
    started = []
    monkeypatch.setattr(agent, "_start_turn", lambda session, p, bot, m, *rest: started.append((bot.handle, m.id)))
    out = data(call(client, key, "chat_post", project_id=ids["pid"], chat_id=ids["main"],
                    content="@dev kun je de PR checken? token=ghp_abcdefghijklmnopqrstuvwxyz0123456789"))
    assert started == [("dev", out["message_id"])]
    assert "ghp_abc" not in json.dumps(out)  # what comes back is redacted, what is stored is what was typed
    with Session(db.get_engine()) as s:
        m = s.get(db.Message, out["message_id"])
        assert m.author_user_id == ids["ua"] and m.meta["via"] == {
            "source": "mcp", "credential": "api_key", "client": "Grok auto", "key_id": m.meta["via"]["key_id"]}
        assert agent.via_label(m) == " (via Grok auto)"
    msgs = data(call(client, key, "chat_read", project_id=ids["pid"], chat_id=ids["main"]))["messages"]
    assert msgs[-1]["via"] == "Grok auto" and msgs[0]["via"] is None


def test_chat_post_checks(client, writer, monkeypatch):
    a, key, ids = writer
    for args in ({"project_id": ids["other_pid"], "chat_id": ids["other_chat"]},
                 {"project_id": ids["pid"], "chat_id": ids["gone"]},
                 {"project_id": ids["pid"], "chat_id": ids["other_chat"]}):
        assert call(client, key, "chat_post", content="hoi", **args)["isError"]
    assert call(client, key, "chat_post", project_id=ids["pid"], chat_id=ids["main"], content="")["isError"]
    assert call(client, key, "chat_post", project_id=ids["pid"], chat_id=ids["main"], content="x" * 8001)["isError"]
    with Session(db.get_engine()) as s:
        c = s.get(db.Chat, ids["side"])
        c.archived_at = db.now()
        s.add(c)
        s.commit()
    res = call(client, key, "chat_post", project_id=ids["pid"], chat_id=ids["side"], content="hoi")
    assert res["isError"] and "gearchiveerd" in res["content"][0]["text"]
    monkeypatch.setenv("TB_MCP_WRITES_PER_MINUTE", "1")
    from app.mcp import server as mcp_server
    mcp_server.limiter.clear()
    assert not call(client, key, "chat_post", project_id=ids["pid"], chat_id=ids["main"], content="een")["isError"]
    res = call(client, key, "chat_post", project_id=ids["pid"], chat_id=ids["main"], content="twee")
    assert res["isError"] and "Te veel" in res["content"][0]["text"]


def test_read_key_does_not_see_or_use_chat_post(client, world):
    _, key, ids = world
    assert "chat_post" not in [t["name"] for t in rpc(client, key, "tools/list").json()["result"]["tools"]]
    assert call(client, key, "chat_post", project_id=ids["pid"], chat_id=ids["main"], content="x")["isError"]
