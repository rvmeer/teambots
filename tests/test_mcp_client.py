"""TeamBots as an MCP client (app/mcp_client.py, app/api/mcp_servers.py, besluit 027)."""
import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlmodel import select

from app import bridge, db, mcp_client, tools
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401

FAKE = os.path.join(os.path.dirname(__file__), "fake_mcp_server.py")
COMMAND = f"{sys.executable} {FAKE}"


def _add(c, pid, name="fake", **body):
    r = c.put(f"/api/projects/{pid}/mcp-servers/{name}", json={"command": COMMAND} | body)
    assert r.status_code == 200, r.text
    return r.json()


def _post(c, chat, text):
    r = c.post(f"/api/chats/{chat}/messages", json={"content": text})
    assert r.status_code == 200, r.text


def _calls():
    with db.Session(db.get_engine()) as s:
        return s.exec(select(db.McpCall).order_by(db.McpCall.id)).all()


def test_owner_adds_a_server_and_its_tools_are_listed(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    s = _add(a, pid)
    assert s["error"] == "" and s["owner_only"] and s["mine"]
    by_name = {t["name"]: t for t in s["tools"]}
    assert set(by_name) == {"echo", "wipe", "boom"}  # both pages of tools/list
    assert by_name["echo"]["access"] == "read" and by_name["wipe"]["access"] == "write"
    assert by_name["echo"]["fn"] == "mcp__fake__echo" and all(t["enabled"] for t in s["tools"])
    seen = b.get(f"/api/projects/{pid}/mcp-servers").json()
    assert seen[0]["name"] == "fake" and not seen[0]["can_edit"] and not seen[0]["mine"]
    # Only owners add, change or delete; a member reads.
    assert b.put(f"/api/projects/{pid}/mcp-servers/x", json={"command": COMMAND}).status_code == 403
    assert b.delete(f"/api/projects/{pid}/mcp-servers/fake").status_code == 403
    assert b.get(f"/api/projects/{pid}/mcp-calls").status_code == 403
    assert login("c@ict.nl").get(f"/api/projects/{pid}/mcp-servers").status_code == 404


def test_validation_and_a_broken_server_is_saved_with_its_error(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    put = lambda name, **body: a.put(f"/api/projects/{pid}/mcp-servers/{name}", json=body)  # noqa: E731
    assert put("Bad_Name", command=COMMAND).status_code == 400
    assert put("x", command="").status_code == 400
    assert put("x", command=COMMAND, secret="bestaat-niet").status_code == 400
    assert put("x", transport="http", url="ftp://x").status_code == 400
    r = put("kapot", command="/bestaat/niet --stdio")
    assert r.status_code == 200 and r.json()["error"] and r.json()["tools"] == []


def test_choices_per_tool_survive_a_refresh(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _add(a, pid)
    r = a.patch(f"/api/projects/{pid}/mcp-servers/fake/tools/wipe", json={"enabled": False})
    assert r.status_code == 200
    a.patch(f"/api/projects/{pid}/mcp-servers/fake/tools/echo", json={"access": "write"})
    s = a.post(f"/api/projects/{pid}/mcp-servers/fake/refresh").json()
    by_name = {t["name"]: t for t in s["tools"]}
    assert not by_name["wipe"]["enabled"] and by_name["echo"]["access"] == "write"
    me = a.get("/api/me").json()["id"]
    names = {d["function"]["name"] for d in mcp_client.definitions(pid, me)}
    assert names == {"mcp__fake__echo", "mcp__fake__boom"}


def test_chat_bot_uses_a_read_tool_without_approval_and_secrets_are_masked(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    a.put(f"/api/projects/{pid}/secrets/fake", json={"entries": [{"key": "SECRET_TOKEN", "value": "zeer-geheim-123"}]})
    _add(a, pid, secret="fake")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("mcp__fake__echo", text="hallo", secret=True))
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert reply.startswith("RESULT: hallo [geheim]")  # the server got the secret in its env; nobody sees it
    assert not [m for m in messages(a, chat) if m["kind"] == "approval"]
    call = _calls()[-1]
    assert (call.server, call.tool, call.outcome) == ("fake", "echo", "ok")
    audit = a.get(f"/api/projects/{pid}/mcp-calls").json()
    assert audit[0]["tool"] == "echo" and audit[0]["bot"] == "Dev" and "zeer-geheim" not in json.dumps(audit)


def test_write_tool_asks_for_approval_and_errors_come_back(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _add(a, pid)
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("mcp__fake__wipe"))
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"), None))
    assert card["meta"]["tool"] == "mcp__fake__wipe"
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_once"})
    assert wait_for(lambda: bot_texts(a, chat))[0] == "RESULT: gewist"
    a.patch(f"/api/projects/{pid}/mcp-servers/fake/tools/boom", json={"access": "read"})
    _post(a, chat, "@dev " + tool("mcp__fake__boom"))
    assert wait_for(lambda: len(bot_texts(a, chat)) == 2 and bot_texts(a, chat))[1] == "RESULT: fout: kapot"
    assert [c.outcome for c in _calls()] == ["ok", "error"]


def test_owner_only_server_is_not_there_for_someone_else(login, agent_env):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _add(a, pid)  # owner_only is the default
    make_bot(a, pid)
    ids = {c: c.get("/api/me").json()["id"] for c in (a, b)}
    assert mcp_client.definitions(pid, ids[a]) and not mcp_client.definitions(pid, ids[b])
    _post(b, chat, "@dev " + tool("mcp__fake__echo", text="van b"))
    assert "niet beschikbaar" in wait_for(lambda: bot_texts(b, chat))[0]
    assert _calls()[-1].outcome == "unavailable"
    _add(a, pid, owner_only=False)
    assert mcp_client.definitions(pid, ids[b])
    _add(a, pid, owner_only=False, enabled=False)
    assert not mcp_client.definitions(pid, ids[a])


def test_approval_policy():
    assert mcp_client.approval_policy("run_command", 1) is None
    assert tools.approval_policy("mcp__x__y", {}) == "default"  # unknown: ask


def test_coding_bot_gets_the_tools_through_the_bridge(login, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("TB_MODELS", "gpt-4o,claude-opus-5-5")
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _add(a, pid)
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
    try:
        with TestClient(bridge.app) as c:
            def rpc(method, params):
                r = c.post("/mcp", headers={"Authorization": f"Bearer {token}"},
                           json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                return r.json()["result"]
            names = {t["name"] for t in rpc("tools/list", {})["tools"]}
            assert {"mcp__fake__echo", "mcp__fake__wipe"} <= names
            out = rpc("tools/call", {"name": "mcp__fake__echo", "arguments": {"text": "via bridge"}})
            assert not out["isError"] and out["content"][0]["text"] == "via bridge"
    finally:
        bridge.revoke(token)


class _HttpMcp(BaseHTTPRequestHandler):
    """Streamable HTTP: initialize answers as JSON with a session id, the rest as server-sent events."""
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _HttpMcp.seen.append((msg.get("method"), self.headers.get("Authorization"), self.headers.get("Mcp-Session-Id")))
        if "id" not in msg:
            self.send_response(202)
            self.end_headers()
            return
        if msg["method"] == "initialize":
            body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {
                "protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "h", "version": "1"}}})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Mcp-Session-Id", "s-1")
            self.end_headers()
            self.wfile.write(body.encode())
            return
        result = ({"tools": [{"name": "zoek", "inputSchema": {"type": "object"}}]} if msg["method"] == "tools/list"
                  else {"content": [{"type": "text", "text": "gevonden: " + msg["params"]["arguments"]["q"]}]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "method": "notifications/x"}).encode()
                         + b"\n\n")
        self.wfile.write(b"data: " + json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode()
                         + b"\n\n")


@pytest.fixture
def http_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _HttpMcp)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _HttpMcp.seen = []
    yield f"http://127.0.0.1:{srv.server_address[1]}/mcp"
    srv.shutdown()


def test_http_server_with_header_from_a_secret(login, agent_env, http_server):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    a.put(f"/api/projects/{pid}/secrets/svc", json={"entries": [{"key": "TOKEN", "value": "tok-abcdef"}]})
    s = _add(a, pid, "remote", transport="http", url=http_server, secret="svc",
             headers={"Authorization": "Bearer ${TOKEN}"})
    assert s["error"] == "" and [t["name"] for t in s["tools"]] == ["zoek"]
    assert s["headers"] == {"Authorization": "Bearer ${TOKEN}"}  # the template, never the value
    a.patch(f"/api/projects/{pid}/mcp-servers/remote/tools/zoek", json={"access": "read"})
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("mcp__remote__zoek", q="koffie"))
    assert wait_for(lambda: bot_texts(a, chat))[0] == "RESULT: gevonden: koffie"
    assert ("tools/call", "Bearer tok-abcdef", "s-1") in _HttpMcp.seen
