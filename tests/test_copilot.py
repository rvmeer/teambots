"""Personal bots on the owner's own GitHub Copilot CLI (besluit 033): login with a device code, runs in the owner's own
computer, JSONL events become steps, resume, approval hook. `copilot` is a fake that prints the CLI's events."""
import json
import os
import subprocess

import pytest
from fastapi.testclient import TestClient

from app import copilot
from tests.helpers import bot_texts, messages, setup_project, wait_for

FAKE_COPILOT = r'''#!/usr/bin/env python3
"""Stands in for the Copilot CLI: `login --device-code`, `logout`, and `-p ... --output-format json` (JSONL)."""
import json, os, sys, time, uuid
a = sys.argv[1:]
home = os.environ["COPILOT_HOME"]
if a[:1] == ["login"]:
    host = os.environ.get("GH_HOST", "github.com")
    print(f"To authenticate, visit https://{host}/login/device and enter code ABCD-1234", flush=True)
    print("Waiting for authorization...", flush=True)
    time.sleep(1)
    # Like the real CLI without a system keychain: asks to store the token in plain text, only on a terminal.
    if not (sys.stdin.isatty() and input("Store token in plaintext config file? (y/N) ").strip() == "y"):
        print("Login succeeded, but the token was not saved. Install a system keychain or rerun login and accept "
              "plaintext storage.", flush=True)
        sys.exit(1)
    open(f"{home}/config.json", "w").write("{}")
    sys.exit(0)
if a[:1] == ["logout"]:
    sys.exit(0)
def opt(name):
    return a[a.index(name) + 1] if name in a else None
prompt = a[a.index("-p") + 1]
def out(o):
    print(json.dumps(o), flush=True)
sid = opt("--resume") or f"c-{uuid.uuid4().hex[:6]}"
os.makedirs(f"{home}/session-state/{sid}", exist_ok=True)
out({"type": "session.start", "data": {"sessionId": sid, "copilotVersion": "1.0.117"}})
if "AUTHFAIL" in prompt:
    print("Error: Authentication failed. If using a Fine-Grained PAT, ensure it has the 'Copilot Requests' permission",
          file=sys.stderr)
    out({"type": "result", "sessionId": sid, "exitCode": 1, "usage": {"premiumRequests": 0}})
    sys.exit(1)
out({"type": "assistant.turn_start", "data": {"turnId": "1"}})
out({"type": "assistant.message", "data": {"messageId": "m1", "content": "ik kijk even"}})
out({"type": "tool.execution_start", "data": {"toolCallId": "t1", "toolName": "bash", "arguments": {"command": "ls"}}})
out({"type": "tool.execution_complete", "data": {"toolCallId": "t1", "success": True, "result": {"content": "a.txt"}}})
mcp = json.load(open(opt("--additional-mcp-config")[1:]))["mcpServers"]["teambots"]
info = {"prompt": prompt, "resume": opt("--resume"), "model": opt("--model"), "home": home,
        "gh_host": os.environ.get("GH_HOST"), "allow_all": "--allow-all-tools" in a,
        "mcp_url": mcp["url"], "mcp_auth": mcp["headers"]["Authorization"].startswith("Bearer tbt_"),
        "hook": json.load(open(f"{home}/hooks/teambots.json"))["hooks"]["preToolUse"][0],
        "turn_dir": os.environ.get("TB_TURN_DIR"),
        "tb_mcp": os.path.exists(os.environ["TB_TURN_DIR"] + "/tb_mcp.py"), "sid": sid, "chat": os.environ.get("TB_CHAT_ID"),
        "token_env": [k for k in os.environ if k in ("GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN")]}
out({"type": "assistant.message", "data": {"messageId": "m2", "content": "KLAAR " + json.dumps(info)}})
out({"type": "result", "sessionId": sid, "exitCode": 0, "usage": {"premiumRequests": 1}})
'''


@pytest.fixture
def fake_copilot(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "copilot").write_text(FAKE_COPILOT)
    (bin_dir / "copilot").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("TB_COPILOT_CLI", "1")
    monkeypatch.setenv("TB_COPILOT_HOME", str(tmp_path / "copilot-home"))
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    from app import coding
    monkeypatch.setattr(coding, "POLL_SECONDS", 0.1)
    copilot._account_cache.clear()
    return tmp_path / "copilot-home"


def _personal_coder(c, pid, model="copilot:gpt-6.2-sol", kind="coding"):
    r = c.post(f"/api/projects/{pid}/bots", json={"name": "Coder", "model": model, "kind": kind, "personal": True})
    assert r.status_code == 200, r.text
    return r.json()


def _result(text):
    assert text.startswith("KLAAR "), text
    return json.loads(text[6:])


def test_copilot_models_only_for_personal_bots(login, fake_copilot):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    names = [m["name"] for m in a.get("/api/models").json()]
    assert "copilot:gpt-6.2-sol" in names and {"name": "copilot:gpt-6.2-sol", "model": "gpt-6.2-sol", "format": "Copilot"} in \
        a.get("/api/models").json()
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Shared", "model": "copilot:gpt-6.2-sol", "kind": "coding"})
    assert r.status_code == 400 and "persoonlijke bot" in r.json()["detail"]
    coder = _personal_coder(a, pid)
    assert (coder["kind"], coder["engine"], coder["personal"]) == ("coding", "copilot", True)
    chat_bot = a.post(f"/api/projects/{pid}/bots",
                      json={"name": "Chatty", "model": "copilot:gpt-6.2-sol", "personal": True}).json()
    assert (chat_bot["kind"], chat_bot["engine"]) == ("chat", "copilot")  # a chat bot on the CLI too (ghe.com)


def test_login_with_a_device_code_then_the_bot_runs_on_copilot(login, fake_copilot):
    from app import bridge
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _personal_coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder maak een README"})
    first = wait_for(lambda: bot_texts(a, chat))[0]
    assert "nog niet ingelogd" in first and "Instellingen" in first  # no login yet: it asks for one, runs nothing

    assert a.get(f"/api/projects/{pid}/copilot").json() == [{"host": "github.com", "state": "none"}]
    r = a.post(f"/api/projects/{pid}/copilot/github.com/login").json()
    assert r == {"host": "github.com", "state": "waiting", "url": "https://github.com/login/device", "code": "ABCD-1234"}
    wait_for(lambda: a.get(f"/api/projects/{pid}/copilot").json()[0]["state"] == "linked")
    assert a.post(f"/api/projects/{pid}/copilot/elsewhere.ghe.com/login").status_code == 404

    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder maak een README"})
    info = _result(wait_for(lambda: len(bot_texts(a, chat)) == 2 and bot_texts(a, chat))[1])
    assert "maak een README" in info["prompt"] and "Team" in info["prompt"]  # system text leads the prompt
    assert info["tb_mcp"] and "tb_mcp.py\" call" in info["prompt"]  # the bridge's tools by a direct call
    assert info["model"] == "gpt-6.2-sol" and info["resume"] is None and info["allow_all"]
    assert info["home"] == f"{fake_copilot}/github.com" and info["gh_host"] is None and info["token_env"] == []
    assert info["mcp_url"].endswith(":8091/mcp") and info["mcp_auth"] and info["chat"] == str(chat)
    assert "permission.py" in info["hook"]["bash"] and info["hook"]["timeoutSec"] > 90 * 60  # outlasts any approval
    steps = [m for m in messages(a, chat) if m["kind"] == "step" and not m["meta"].get("note")]
    assert steps[-1]["meta"]["tool"] == "bash" and steps[-1]["meta"]["output"] == "a.txt"
    assert bridge._turns == {}

    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder en nu tests"})
    second = _result(wait_for(lambda: len(bot_texts(a, chat)) == 3 and bot_texts(a, chat))[2])
    assert second["resume"] == info["sid"]

    b.post(f"/api/chats/{chat}/messages", json={"content": "@coder doe jij ook iets"})  # not b's bot
    assert len(bot_texts(a, chat)) == 3

    assert a.delete(f"/api/projects/{pid}/copilot/github.com/login").json()["state"] == "none"
    assert a.get(f"/api/projects/{pid}/copilot").json()[0]["state"] == "none"


def test_a_ghe_host_logs_in_there(login, fake_copilot, monkeypatch):
    monkeypatch.setenv("TB_GITHUB_HOSTS", '{"acme.ghe.com": {}}')
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    assert [h["host"] for h in a.get(f"/api/projects/{pid}/copilot").json()] == ["github.com", "acme.ghe.com"]
    r = a.post(f"/api/projects/{pid}/copilot/acme.ghe.com/login").json()
    assert r["url"] == "https://acme.ghe.com/login/device"
    wait_for(lambda: a.get(f"/api/projects/{pid}/copilot").json()[1]["state"] == "linked")
    _personal_coder(a, pid, model="copilot:acme.ghe.com/gpt-6.2-sol", kind="chat")
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder hoi"})
    info = _result(wait_for(lambda: bot_texts(a, chat))[0])
    assert info["gh_host"] == "acme.ghe.com" and info["home"] == f"{fake_copilot}/acme.ghe.com"


def test_a_refused_login_asks_to_log_in_again(login, fake_copilot):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _personal_coder(a, pid)
    (fake_copilot / "github.com").mkdir(parents=True)
    (fake_copilot / "github.com" / copilot.MARKER).touch()
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder AUTHFAIL"})
    text = wait_for(lambda: bot_texts(a, chat))[0]
    assert "Log opnieuw in" in text
    assert not (fake_copilot / "github.com" / copilot.MARKER).exists()


def test_permission_hook_refuses_long_waits_and_fails_closed(tmp_path):
    d = tmp_path / "turn"
    d.mkdir()
    (d / "max_wait").write_text("30")
    (d / "bridge_url").write_text("http://127.0.0.1:9")  # nobody listens: no approval means no
    (d / "mcp.json").write_text(json.dumps({"mcpServers": {"teambots": {"headers": {"Authorization": "Bearer x"}}}}))
    (d / "permission.py").write_text(copilot.PERMISSION_HOOK)

    def decide(event):
        out = subprocess.run(["python3", str(d / "permission.py")], input=json.dumps(event), capture_output=True,
                             text=True, env={**os.environ, "TB_TURN_DIR": str(d)}, check=True).stdout
        return json.loads(out)

    r = decide({"toolName": "bash", "toolArgs": json.dumps({"command": "sleep 600 && az pipelines"})})
    assert r["permissionDecision"] == "deny" and "30 seconds" in r["permissionDecisionReason"]
    r = decide({"toolName": "bash", "toolArgs": {"command": "ls"}})
    assert r["permissionDecision"] == "deny" and "geen goedkeuring" in r["permissionDecisionReason"]


def test_bridge_permission_endpoint(login, fake_copilot):
    import asyncio
    from app import bridge
    with TestClient(bridge.app) as c:
        assert c.post("/copilot/permission", json={"tool_name": "bash"}).status_code == 401
        token = bridge.issue(1, asyncio.Event())
        try:
            r = c.post("/copilot/permission", headers={"Authorization": f"Bearer {token}"},
                       json={"tool_name": "scm_push", "mcp_server": "teambots"})
            assert r.json() == {"decision": "allow"}  # our own tools approve themselves in the MCP call
        finally:
            bridge.revoke(token)


def test_events_become_steps_and_an_answer():
    seen = []
    ev = copilot.Events(lambda *a: seen.append(("tool",) + a), lambda *a: seen.append(("result",) + a),
                        lambda t: seen.append(("text", t)), lambda: seen.append(("thinking",)))
    for e in [{"type": "session.start", "data": {"sessionId": "s1"}},
              {"type": "assistant.reasoning", "data": {"reasoningId": "r", "content": "hmm"}},
              {"type": "assistant.message", "data": {"messageId": "x", "content": "sub", "parentToolCallId": "t0"}},
              {"type": "tool.execution_start", "data": {"toolCallId": "t1", "toolName": "edit", "arguments": {"path": "a"}}},
              {"type": "tool.execution_complete", "data": {"toolCallId": "t1", "success": False,
                                                           "error": {"message": "nope"}}},
              {"type": "assistant.message", "data": {"messageId": "y", "content": "Klaar."}},
              {"type": "result", "sessionId": "s1", "exitCode": 0, "usage": {"premiumRequests": 2}}]:
        ev.handle(e)
    assert ("text", "sub") not in seen  # a sub-agent's text is not the answer
    assert ("tool", "t1", "edit", {"path": "a"}) in seen and ("result", "t1", "nope", True) in seen
    assert (ev.final, ev.session_id, ev.usage["premiumRequests"]) == ("Klaar.", "s1", 2)
    assert copilot.parse("copilot:acme.ghe.com/gpt-5") == ("acme.ghe.com", "gpt-5")
    with pytest.raises(ValueError):
        copilot.home("evil host; rm -rf /")


def test_pick_keeps_the_chat_models_of_the_plan():
    data = [{"id": "claude-opus-5.5", "model_picker_enabled": True, "policy": {"state": "enabled"},
             "capabilities": {"type": "chat"}},
            {"id": "gpt-5.3-codex", "model_picker_enabled": True, "capabilities": {"type": "chat"}},
            {"id": "gemini-x", "model_picker_enabled": True, "policy": {"state": "disabled"},
             "capabilities": {"type": "chat"}},
            {"id": "gpt-4", "model_picker_enabled": False, "capabilities": {"type": "chat"}},
            {"id": "gpt-4", "model_picker_enabled": False, "capabilities": {"type": "chat"}},
            {"id": "blocked", "model_picker_enabled": False, "policy": {"state": "disabled"},
             "capabilities": {"type": "chat"}},
            {"id": "embedding", "model_picker_enabled": False, "capabilities": {"type": "embeddings"}},
            {"id": "bad id", "model_picker_enabled": False, "capabilities": {"type": "chat"}},
            {"id": "newline\n", "model_picker_enabled": False, "capabilities": {"type": "chat"}},
            {"id": "text-embedding-3-small", "model_picker_enabled": True, "capabilities": {"type": "embeddings"}},
            {"id": "bad id; rm -rf", "model_picker_enabled": True, "capabilities": {"type": "chat"}}]
    assert copilot.pick(data) == copilot.ModelGroups(["auto", "claude-opus-5.5", "gpt-5.3-codex"], ["gpt-4"])
    assert copilot.pick("nonsense") == copilot.ModelGroups(["auto"], [])


def test_the_models_script_without_a_login(tmp_path):
    r = subprocess.run(["python3", "-c", copilot.MODELS_SCRIPT, str(tmp_path), "github.com"], capture_output=True)
    assert r.returncode == 3
    (tmp_path / "config.json").write_text('// managed\n{"authTokens": {"https://acme.ghe.com:me": {"token": "x"}}}')
    r = subprocess.run(["python3", "-c", copilot.MODELS_SCRIPT, str(tmp_path), "github.com"], capture_output=True)
    assert r.returncode == 3  # a login at another host only


def test_model_list_without_login_is_marked_as_defaults(login, fake_copilot, monkeypatch):
    monkeypatch.setenv("TB_GITHUB_HOSTS", '{"acme.ghe.com": {}}')
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    models = a.get(f"/api/projects/{pid}/copilot/models").json()
    assert [m["name"] for m in models] == copilot.models()
    assert all(m["group"] == "default" for m in models)
    assert a.get(f"/api/projects/{pid}/copilot").json() == [
        {"host": "github.com", "state": "none"}, {"host": "acme.ghe.com", "state": "none"}]


@pytest.mark.parametrize("picker_enabled", [True, False])
def test_after_the_login_the_models_of_the_own_plan(login, fake_copilot, monkeypatch, picker_enabled):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    names = [m["name"] for m in a.get(f"/api/projects/{pid}/copilot/models").json()]
    assert names == copilot.models()  # not logged in: the fixed list
    plan = [{"id": "claude-opus-5.5", "model_picker_enabled": picker_enabled, "capabilities": {"type": "chat"}}]
    monkeypatch.setattr(copilot, "MODELS_SCRIPT", f"print({json.dumps(json.dumps(plan))})")
    expected = [
        {"name": "copilot:auto", "model": "auto", "format": "Copilot", "group": "standard"},
        {"name": "copilot:claude-opus-5.5", "model": "claude-opus-5.5", "format": "Copilot",
         "group": "standard" if picker_enabled else "extra"}]
    assert a.get(f"/api/projects/{pid}/copilot/models").json() == expected
    monkeypatch.setattr(copilot, "MODELS_SCRIPT", "raise RuntimeError('use cached groups')")
    assert a.get(f"/api/projects/{pid}/copilot/models").json() == expected
    coder = _personal_coder(a, pid, model="copilot:claude-opus-5.5")
    assert a.patch(f"/api/bots/{coder['id']}", json={"model": "copilot:auto"}).status_code == 200
    assert a.patch(f"/api/bots/{coder['id']}", json={"model": "copilot:claude-opus-5.5"}).status_code == 200
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Other", "model": "copilot:gpt-6.2-sol", "kind": "coding",
                                                   "personal": True})
    assert r.status_code == 400 and "Copilot-abonnement" in r.json()["detail"]
    assert a.patch(f"/api/bots/{coder['id']}", json={"model": "copilot:claude-opus-5.5\n"}).status_code == 400


def test_the_mcp_client_calls_the_bridge_directly(tmp_path):
    import http.server
    import threading
    seen = []

    class Bridge(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.headers["Authorization"], msg["method"], msg.get("params")))
            result = ({"tools": [{"name": "post_chat", "description": "post", "inputSchema": {"type": "object"}}]}
                      if msg["method"] == "tools/list" else
                      {"content": [{"type": "text", "text": "geplaatst"}], "isError": msg["params"]["name"] != "post_chat"})
            body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Bridge)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": {"teambots": {
        "url": f"http://127.0.0.1:{srv.server_port}/mcp", "headers": {"Authorization": "Bearer tbt_x"}}}}))
    (tmp_path / "tb_mcp.py").write_text(copilot.MCP_CLIENT)
    run = lambda *a, **kw: subprocess.run(["python3", str(tmp_path / "tb_mcp.py"), *a], capture_output=True,  # noqa
                                          text=True, env={**os.environ, "TB_TURN_DIR": str(tmp_path)}, **kw)
    assert run("list").stdout.strip() == "post_chat: post"
    r = run("call", "post_chat", '{"chat_id": 5, "content": "hoi"}')
    assert (r.returncode, r.stdout.strip()) == (0, "geplaatst")
    assert run("call", "post_chat", "-", input='{"content": "x"}').returncode == 0
    assert run("call", "other").returncode == 1
    assert run("nonsense").returncode != 0
    srv.shutdown()
    assert seen[1] == ("Bearer tbt_x", "tools/call", {"name": "post_chat", "arguments": {"chat_id": 5, "content": "hoi"}})
