import json
import os
import subprocess

import pytest
from sqlmodel import Session, select

from app import bridge, db, llm, opencode
from tests.helpers import bot_texts, messages, setup_project, wait_for


FAKE_OPENCODE = r'''#!/usr/bin/env python3
import json, os, sqlite3, sys, time, uuid
a = sys.argv[1:]
def opt(name):
    return a[a.index(name) + 1] if name in a else None
config = json.load(open(os.environ["OPENCODE_CONFIG"]))
prompt = a[-1]
if "SLOW" in prompt:
    time.sleep(60)
if "FAIL" in prompt:
    print(json.dumps({"type": "error", "error": {"name": "APIError", "data": {"message": "model unavailable"}}}), flush=True)
    sys.exit(1)
sid = opt("--session") or "ses_" + uuid.uuid4().hex[:8]
os.makedirs(os.environ["XDG_DATA_HOME"] + "/opencode", exist_ok=True)
with sqlite3.connect(os.environ["XDG_DATA_HOME"] + "/opencode/opencode.db") as db:
    db.execute("CREATE TABLE IF NOT EXISTS session (id TEXT PRIMARY KEY)")
    db.execute("INSERT OR IGNORE INTO session VALUES (?)", (sid,))
def out(kind, part):
    print(json.dumps({"type": kind, "sessionID": sid, "part": part}), flush=True)
out("step_start", {})
if "SILENT" in prompt:
    print("provider unavailable; retrying", file=sys.stderr, flush=True)
    time.sleep(60)
out("teambots_tool_start", {"callID": "t1", "tool": "bash", "state": {"input": {"command": "ls"}}})
if "WAITINGTOOL" in prompt:
    time.sleep(0.7)
out("tool_use", {"callID": "t1", "tool": "bash", "state": {"status": "completed", "input": {"command": "ls"}, "output": "a.txt"}})
out("step_finish", {"reason": "tool-calls", "tokens": {"input": 10, "output": 2, "cache": {"read": 3, "write": 0}}})
out("step_start", {})
provider = config["provider"]["teambots"]
info = {"resume": opt("--session"), "sid": sid, "model": opt("--model"), "prompt": prompt,
        "base": provider["options"]["baseURL"], "package": provider["npm"],
        "mcp_url": config["mcp"]["teambots"]["url"],
        "mcp_auth": config["mcp"]["teambots"]["headers"]["Authorization"].startswith("Bearer tbt_"),
        "data": os.environ["XDG_DATA_HOME"],
        "system": open(config["instructions"][0]).read(), "plugin": os.path.exists(config["plugin"][0][7:])}
out("text", {"id": "p1", "text": "KLAAR " + json.dumps(info)})
out("step_finish", {"reason": "stop", "tokens": {"input": 4, "output": 1, "cache": {"read": 0, "write": 0}}})
'''


@pytest.fixture
def fake_opencode(tmp_path, monkeypatch):
    binary = tmp_path / "bin"
    binary.mkdir()
    (binary / "opencode").write_text(FAKE_OPENCODE)
    (binary / "opencode").chmod(0o755)
    monkeypatch.setenv("PATH", f"{binary}:{os.environ['PATH']}")
    monkeypatch.setenv("TB_MODELS", "gpt-4o,claude-sonnet-5-5")
    from app import coding
    monkeypatch.setattr(coding, "POLL_SECONDS", 0.1)
    runs = tmp_path / "turns"
    runs.mkdir()
    monkeypatch.setattr(coding, "RUN_ROOT", str(runs))


def _coder(client, project):
    r = client.post(f"/api/projects/{project}/bots", json={
        "name": "OpenCoder", "model": "gpt-4o", "kind": "coding", "engine": "opencode"})
    assert r.status_code == 200, r.text
    return r.json()


def test_opencode_runner_steps_usage_and_resume(login, fake_opencode):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    coder = _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@opencoder maak een README"})
    first = json.loads(wait_for(lambda: bot_texts(a, chat))[0][6:])
    wait_for(lambda: a.get(f"/api/chats/{chat}/turns").json()[0]["status"] == "done")
    assert first["resume"] is None and first["model"] == "teambots/gpt-4o"
    assert first["package"] == "@ai-sdk/openai-compatible" and first["base"].endswith("/openai/v1")
    assert first["mcp_auth"] and first["mcp_url"].endswith("/mcp") and first["plugin"]
    assert first["data"].endswith("/.teambots/opencode/data") and "tb-worktree" in first["system"]
    assert "maak een README" in first["prompt"] and bridge._turns == {}
    steps = [m for m in messages(a, chat) if m["kind"] == "step" and not m["meta"].get("note")]
    assert len(steps) == 1 and steps[0]["meta"]["output"] == "a.txt"
    with Session(db.get_engine()) as s:
        assert s.exec(select(db.CodingSession).where(db.CodingSession.bot_id == coder["id"])).one().session_id == first["sid"]
        assert s.exec(select(db.Usage).where(db.Usage.bot_id == coder["id"])).all() == []  # counted by the bridge
        assert s.exec(select(db.ToolCall).where(db.ToolCall.tool == "bash")).one().status == "ok"
    a.post(f"/api/chats/{chat}/messages", json={"content": "@opencoder en nu tests"})
    second = json.loads(wait_for(lambda: len(bot_texts(a, chat)) == 2 and bot_texts(a, chat))[1][6:])
    assert second["resume"] == first["sid"] and "en nu tests" in second["prompt"]
    wait_for(lambda: a.get(f"/api/chats/{chat}/turns").json()[0]["status"] == "done")
    import sqlite3
    with sqlite3.connect(first["data"] + "/opencode/opencode.db") as data:
        data.execute("DELETE FROM session")
    a.post(f"/api/chats/{chat}/messages", json={"content": "@opencoder herstel de context"})
    third = json.loads(wait_for(lambda: len(bot_texts(a, chat)) == 3 and bot_texts(a, chat))[2][6:])
    assert third["resume"] is None and "maak een README" in third["prompt"]


def test_opencode_error_is_not_reported_as_success(login, fake_opencode):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@opencoder FAIL"})
    assert "model unavailable" in wait_for(lambda: bot_texts(a, chat))[0]
    with Session(db.get_engine()) as s:
        assert "model unavailable" in s.exec(select(db.Turn)).one().error
    wait_for(lambda: not bridge._turns)


@pytest.mark.parametrize("finish_already_read", [False, True])
def test_opencode_restart_replays_parser_state_without_duplicate_steps(login, fake_opencode, finish_already_read):
    from pathlib import Path
    import secrets
    from app import coding
    from tests.test_resume import _restart, _running_turn
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    coder = _coder(a, pid)
    tid = _running_turn(a, chat, coder["id"], "@opencoder hervat", bridge_key="opencode-old",
                        id=secrets.randbelow(1_000_000) + 1_000_000)
    directory = Path(coding.RUN_ROOT) / str(tid)
    directory.mkdir()
    before = [{"type": "step_start", "sessionID": "ses_old", "part": {}},
              {"type": "text", "sessionID": "ses_old", "part": {"id": "p1", "text": "HERVAT"}}]
    already_read = "".join(json.dumps(e) + "\n" for e in before)
    finish = {"type": "step_finish", "sessionID": "ses_old",
              "part": {"reason": "stop", "tokens": {"input": 1, "output": 1}}}
    for name, value in {"pid": "99999999", "run.sh": "true", "exit": "0",
                        "out.jsonl": already_read + json.dumps(finish) + "\n"}.items():
        (directory / name).write_text(value)
    with Session(db.get_engine()) as s:
        turn = s.get(db.Turn, tid)
        turn.cc_offset = len((already_read + (json.dumps(finish) + "\n" if finish_already_read else "")).encode())
        s.add(turn)
        s.commit()
    _restart(login)
    assert wait_for(lambda: bot_texts(a, chat))[0] == "HERVAT"
    wait_for(lambda: not directory.exists())
    with Session(db.get_engine()) as s:
        assert s.exec(select(db.CodingSession).where(db.CodingSession.bot_id == coder["id"])).one().session_id == "ses_old"


def test_opencode_stop_revokes_token(login, fake_opencode):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@opencoder SLOW"})
    turn = wait_for(lambda: next((t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "running"), None))
    assert a.post(f"/api/turns/{turn['id']}/stop").status_code == 200
    wait_for(lambda: a.get(f"/api/chats/{chat}/turns").json()[0]["status"] == "stopped")
    assert bridge._turns == {}


@pytest.mark.parametrize("prompt", ["SILENT", "SLOW"])
def test_opencode_idle_watchdog_stops_retries_and_cleans_up(login, fake_opencode, monkeypatch, prompt):
    from app import coding
    from pathlib import Path
    monkeypatch.setattr(coding, "OPENCODE_IDLE_SECONDS", 0.3)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@opencoder " + prompt})
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert "geen events" in reply
    if prompt == "SILENT":
        assert "provider unavailable" in reply
    wait_for(lambda: a.get(f"/api/chats/{chat}/turns").json()[0]["status"] == "done")
    with Session(db.get_engine()) as s:
        turn = s.exec(select(db.Turn)).one()
        assert "geen events" in turn.error
    assert not (Path(coding.RUN_ROOT) / str(turn.id)).exists() and not bridge._turns


def test_opencode_idle_watchdog_allows_tool_and_approval_waits(login, fake_opencode, monkeypatch):
    from app import coding
    monkeypatch.setattr(coding, "OPENCODE_IDLE_SECONDS", 0.3)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@opencoder WAITINGTOOL"})
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert reply.startswith("KLAAR "), reply
    wait_for(lambda: not bridge._turns)


@pytest.mark.parametrize("info,package,path", [
    (llm.ModelInfo("claude", "claude-sonnet-5-5", "Anthropic"), "@ai-sdk/anthropic", "/anthropic/v1"),
    (llm.ModelInfo("sol", "gpt-6.1-sol"), "@ai-sdk/openai", "/openai/v1"),
    (llm.ModelInfo("gpt", "gpt-4o"), "@ai-sdk/openai-compatible", "/openai/v1"),
])
def test_provider_uses_deployment_not_underlying_model(info, package, path):
    config = opencode.configuration(info, "http://bridge", "turn-token", "/tmp/turn")
    assert config["model"] == "teambots/" + info.name
    provider = config["provider"]["teambots"]
    assert provider["npm"] == package and provider["options"]["baseURL"] == "http://bridge" + path
    assert list(provider["models"]) == [info.name]


def test_permission_plugin_fails_closed_and_reports_start(tmp_path):
    plugin = tmp_path / "permission.mjs"
    plugin.write_text(opencode.PERMISSION_PLUGIN)
    config = tmp_path / "opencode.json"
    config.write_text(json.dumps({"mcp": {"teambots": {"headers": {"Authorization": "Bearer turn-token"}}}}))
    script = r'''
const {TeamBots} = await import(process.argv[1]);
globalThis.fetch = async (url, request) => {
  if (request.headers.Authorization !== "Bearer turn-token") throw new Error("wrong token");
  if (JSON.parse(request.body).tool_name !== "bash") throw new Error("wrong tool");
  return {ok: true, json: async () => ({decision: "deny", reason: "refused"})};
};
try {
  await (await TeamBots())["tool.execute.before"]({tool: "bash", sessionID: "s1", callID: "c1"}, {args: {command: "ls"}});
  process.exitCode = 1;
} catch (error) {
  if (error.message !== "refused") throw error;
}
globalThis.fetch = async () => { throw new Error("offline"); };
try {
  await (await TeamBots())["tool.execute.before"]({tool: "bash"}, {args: {}});
  process.exitCode = 1;
} catch (error) {
  if (error.message !== "offline") throw error;
}
'''
    result = subprocess.run(["node", "--input-type=module", "-e", script, str(plugin)], capture_output=True,
                            text=True, env={**os.environ, "OPENCODE_CONFIG": str(config),
                                            "TB_BRIDGE_URL": "http://bridge"}, check=True)
    event = json.loads(result.stdout.splitlines()[0])
    assert event["type"] == "teambots_tool_start" and event["part"]["callID"] == "c1"
