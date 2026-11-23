import asyncio
import os

import pytest

from app.sandbox import docker as dsb
from tests.helpers import bot_texts, messages, setup_project, wait_for, agent_env  # noqa: F401


@pytest.fixture
def claude_models(monkeypatch):
    monkeypatch.setenv("TB_MODELS", "gpt-4o,claude-opus-5-5,claude-sonnet-5-5")


def test_coding_bot_needs_a_claude_model(login, claude_models):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Coder", "model": "claude-opus-5-5", "kind": "coding"})
    assert r.status_code == 200 and (r.json()["kind"], r.json()["engine"]) == ("coding", "claude-code")
    bad = a.post(f"/api/projects/{pid}/bots", json={"name": "C2", "model": "gpt-4o", "kind": "coding"})
    assert bad.status_code == 400 and "Claude" in bad.json()["detail"]
    assert a.post(f"/api/projects/{pid}/bots", json={"name": "C3", "model": "gpt-4o", "kind": "x"}).status_code == 422
    chat = a.post(f"/api/projects/{pid}/bots", json={"name": "Dev", "model": "gpt-4o"}).json()
    assert (chat["kind"], chat["engine"]) == ("chat", "")
    coder = r.json()["id"]
    assert a.patch(f"/api/bots/{coder}", json={"model": "gpt-4o"}).status_code == 400


def test_only_admins_set_project_memory(login, monkeypatch):
    from app.sandbox.local import LocalSandbox
    calls = []

    async def fake(self, project_id, gb):
        calls.append((project_id, gb))
    monkeypatch.setattr(LocalSandbox, "set_memory", fake)
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    admin = login("admin@ict.nl")
    assert a.patch(f"/api/admin/projects/{pid}", json={"memory_gb": 4}).status_code == 403
    assert admin.patch(f"/api/admin/projects/{pid}", json={"memory_gb": 3}).status_code == 400
    r = admin.patch(f"/api/admin/projects/{pid}", json={"memory_gb": 4})
    assert r.status_code == 200 and calls == [(pid, 4)]
    assert [p["memory_gb"] for p in admin.get("/api/admin/projects").json() if p["id"] == pid] == [4]


def test_docker_sandbox_applies_memory(monkeypatch):
    seen = []

    async def fake_docker(argv, stdin, timeout):
        seen.append(argv)
        return dsb.ExecResult("", 1 if argv[0] == "inspect" else 0)
    monkeypatch.setattr(dsb, "docker", fake_docker)
    monkeypatch.setattr(dsb, "_memory_gb", {})
    sb = dsb.DockerDirectSandbox()
    asyncio.run(sb.set_memory(7, 8))  # no container yet: remembered for creation
    assert not any(a[0] == "update" for a in seen)
    args = sb._run_args(7)
    assert args[args.index("--memory") + 1] == "8g" and args[args.index("--memory-swap") + 1] == "8g"

    async def running(argv, stdin, timeout):
        seen.append(argv)
        return dsb.ExecResult("true", 0)
    monkeypatch.setattr(dsb, "docker", running)
    asyncio.run(sb.set_memory(7, 4))
    assert ["update", "--memory", "4g", "--memory-swap", "4g", "tb-p7"] in seen


FAKE_CLAUDE = r'''#!/usr/bin/env python3
"""Stands in for Claude Code: prints stream-json like `claude -p --output-format stream-json`."""
import json, os, sys, time
a = sys.argv[1:]
def opt(name):
    return a[a.index(name) + 1] if name in a else None
prompt = a[a.index("-p") + 1]
if "SLOW" in prompt:
    time.sleep(60)
progress = "PROGRESS" in prompt
if "LEAK" in prompt:  # a background task in its own process group that outlives claude, like Bash(run_in_background)
    import subprocess
    marker = prompt.split("LEAK ")[1].split()[0]
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)", marker], preexec_fn=os.setpgrp,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
import uuid
sid = opt("--resume") or f"s-{uuid.uuid4().hex[:6]}"
conf = os.environ.get("CLAUDE_CONFIG_DIR", "")
if opt("--resume") and not os.path.exists(f"{conf}/projects/ws/{sid}.jsonl"):
    print(f"No conversation found with session ID: {sid}", file=sys.stderr)
    print(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": sid}))
    sys.exit(1)
os.makedirs(f"{conf}/projects/ws", exist_ok=True)
open(f"{conf}/projects/ws/{sid}.jsonl", "a").close()
mcp = json.load(open(opt("--mcp-config")))["mcpServers"]["teambots"]
def out(o):
    print(json.dumps(o), flush=True)
out({"type": "system", "subtype": "init", "session_id": sid})
out({"type": "assistant", "session_id": sid, "message": {"content": [
    {"type": "text", "text": "ik kijk even"}, {"type": "tool_use", "id": "tu1", "name": "Bash", "input": {"command": "ls"}}]}})
out({"type": "user", "session_id": sid, "message": {"content": [
    {"type": "tool_result", "tool_use_id": "tu1", "content": "a.txt"}]}})
if progress:
    out({"type": "system", "subtype": "thinking_tokens", "estimated_tokens": 50, "session_id": sid})
    out({"type": "assistant", "session_id": sid, "message": {"content": [
        {"type": "tool_use", "id": "tc1", "name": "TaskCreate", "input": {"subject": "Backend", "description": "x"}},
        {"type": "tool_use", "id": "tc2", "name": "TaskCreate", "input": {"subject": "Frontend", "description": "y"}}]}})
    out({"type": "user", "session_id": sid, "message": {"content": [
        {"type": "tool_result", "tool_use_id": "tc1", "content": "Task #1 created successfully: Backend"},
        {"type": "tool_result", "tool_use_id": "tc2", "content": [{"type": "text", "text": "Task #2 created successfully: Frontend"}]}]}})
    out({"type": "assistant", "session_id": sid, "message": {"content": [
        {"type": "tool_use", "id": "tu2", "name": "TaskUpdate", "input": {"taskId": "1", "status": "completed"}}]}})
    out({"type": "user", "session_id": sid, "message": {"content": [
        {"type": "tool_result", "tool_use_id": "tu2", "content": "Updated task #1 status"}]}})
    out({"type": "assistant", "session_id": sid, "message": {"content": [
        {"type": "text", "text": "Backend klaar. Nu de frontend."}]}})
    out({"type": "assistant", "session_id": sid, "message": {"content": [
        {"type": "tool_use", "id": "tu3", "name": "Bash", "input": {"command": "pytest"}}]}})
    out({"type": "tool_progress", "tool_use_id": "tu3", "tool_name": "Bash", "elapsed_time_seconds": 65,
         "session_id": sid})
    time.sleep(1)  # one poll sees the running tool
    out({"type": "user", "session_id": sid, "message": {"content": [
        {"type": "tool_result", "tool_use_id": "tu3", "content": "ok"}]}})
    out({"type": "assistant", "session_id": sid, "message": {"content": [{"type": "text", "text": "Alles klaar."}]}})
    out({"type": "result", "subtype": "success", "is_error": False, "session_id": sid, "result": "Alles klaar."})
    sys.exit(0)
info = {"prompt": prompt, "resume": opt("--resume"), "model": opt("--model"),
        "skip": "--dangerously-skip-permissions" in a, "prompt_tool": opt("--permission-prompt-tool"),
        "mcp_url": mcp["url"], "mcp_auth": mcp["headers"]["Authorization"].startswith("Bearer tbt_"),
        "foundry": os.environ.get("CLAUDE_CODE_USE_FOUNDRY"), "base": os.environ.get("ANTHROPIC_FOUNDRY_BASE_URL"),
        "key": os.environ.get("ANTHROPIC_FOUNDRY_API_KEY", "")[:4], "system": "Team" in opt("--append-system-prompt"),
        "conf": conf, "sid": sid, "tasks": os.environ.get("CLAUDE_CODE_ENABLE_TODO_TOOLS"),
        "mcp_timeout": os.environ.get("MCP_TOOL_TIMEOUT")}
out({"type": "result", "subtype": "success", "is_error": False, "session_id": sid, "result": "KLAAR " + json.dumps(info)})
'''


@pytest.fixture
def fake_claude(tmp_path, monkeypatch, claude_models):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").write_text(FAKE_CLAUDE)
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    from app import coding
    monkeypatch.setattr(coding, "POLL_SECONDS", 0.1)


def _coder(c, pid, **kw):
    r = c.post(f"/api/projects/{pid}/bots", json={"name": "Coder", "model": "claude-opus-5-5", "kind": "coding", **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _result(text):
    import json
    assert text.startswith("KLAAR "), text
    return json.loads(text[6:])


def test_coding_bot_runs_claude_code_and_resumes(login, fake_claude):
    from app import bridge
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder maak een README"})
    first = _result(wait_for(lambda: bot_texts(a, chat))[0])
    assert "maak een README" in first["prompt"] and first["resume"] is None and first["model"] == "claude-opus-5-5"
    assert first["prompt_tool"] == "mcp__teambots__approve" and not first["skip"]
    assert first["mcp_url"].endswith(":8091/mcp") and first["mcp_auth"] and first["system"]
    assert first["tasks"] == "1"
    assert int(first["mcp_timeout"]) >= 60 * 60 * 1000  # waiting for a person's approval must not time out
    assert first["foundry"] == "1" and first["base"].endswith(":8091/anthropic") and first["key"] == "tbt_"
    steps = [m for m in messages(a, chat) if m["kind"] == "step" and not m["meta"].get("note")]
    assert steps and steps[0]["meta"]["tool"] == "Bash" and steps[0]["meta"]["output"] == "a.txt"
    assert bridge._turns == {}  # the turn's token is revoked
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder en nu tests"})
    second = _result(wait_for(lambda: len(bot_texts(a, chat)) == 2 and bot_texts(a, chat))[1])
    assert second["resume"] == first["sid"] and "en nu tests" in second["prompt"]


def test_auto_approve_skips_permission_prompts(login, fake_claude):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid, auto_approve=True)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder doe iets"})
    r = _result(wait_for(lambda: bot_texts(a, chat))[0])
    assert r["skip"] and r["prompt_tool"] is None


def test_stop_kills_claude_code(login, fake_claude):
    import time
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder SLOW"})
    turn = wait_for(lambda: next((t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "running"), None))
    time.sleep(0.5)
    started = time.monotonic()
    assert a.post(f"/api/turns/{turn['id']}/stop").status_code == 200
    wait_for(lambda: a.get(f"/api/chats/{chat}/turns").json()[0]["status"] == "stopped", timeout=10)
    assert time.monotonic() - started < 8
    import subprocess
    assert "SLOW" not in subprocess.run(["ps", "ax", "-o", "command"], capture_output=True, text=True).stdout


def test_turn_end_cleans_up_left_behind_processes(login, fake_claude):
    import subprocess
    import uuid
    marker = f"tb-leak-{uuid.uuid4().hex[:8]}"
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": f"@coder LEAK {marker} klaar"})
    wait_for(lambda: bot_texts(a, chat))
    wait_for(lambda: a.get(f"/api/chats/{chat}/turns").json()[0]["status"] != "running", timeout=10)
    ps = lambda: subprocess.run(["ps", "ax", "-o", "command"], capture_output=True, text=True).stdout
    try:
        assert marker not in ps()
    finally:
        subprocess.run(["pkill", "-f", marker])


def test_lost_session_starts_fresh_with_the_chat(login, fake_claude):
    """A recreated project container may have lost Claude Code's session: start a new one with the chat."""
    import json
    import shutil
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder maak een README"})
    first = _result(wait_for(lambda: bot_texts(a, chat))[0])
    assert first["conf"].endswith("/.teambots/claude")
    shutil.rmtree(first["conf"])
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder ga door"})
    second = _result(wait_for(lambda: len(bot_texts(a, chat)) == 2 and bot_texts(a, chat))[1])
    assert second["resume"] is None
    assert "maak een README" in second["prompt"] and "ga door" in second["prompt"]
    assert "KLAAR" in second["prompt"]  # its own earlier reply is part of the context again
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder en verder"})
    third = _result(wait_for(lambda: len(bot_texts(a, chat)) == 3 and bot_texts(a, chat))[2])
    assert third["resume"] == second["sid"]  # the new session is remembered in place of the lost one


def test_coding_bot_reports_progress(login, fake_claude, monkeypatch):
    from app import events
    published = []
    real = events.publish
    monkeypatch.setattr(events, "publish", lambda pid, e: (published.append(e), real(pid, e)))
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder PROGRESS"})
    assert wait_for(lambda: bot_texts(a, chat)) == ["Alles klaar."]
    turn = wait_for(lambda: next((t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "done"), None))
    p = turn["progress"]
    assert p["steps"] == 5 and p["note"] == "Alles klaar." and p["started"]
    assert p["todos"] == [{"text": "Backend", "status": "completed"}, {"text": "Frontend", "status": "pending"}]
    running = [e["turn"]["progress"] for e in published if e["type"] == "turn" and e["turn"]["status"] == "running"]
    bash = [r for r in running if r.get("tool") == "Bash" and r.get("activity") == "Bash: pytest"]
    assert bash and bash[-1]["note"] == "Backend klaar. Nu de frontend."
    from datetime import datetime, timezone
    assert (datetime.now(timezone.utc) - datetime.fromisoformat(bash[-1]["since"])).total_seconds() >= 60
    # In-between texts are steps too, the final answer only once.
    notes = [m["content"] for m in messages(a, chat) if m["kind"] == "step" and m["meta"].get("note")]
    assert notes == ["ik kijk even", "Backend klaar. Nu de frontend."]


def test_progress_follows_todowrite():
    from app.coding import Progress
    p = Progress()
    p.tool_use("t1", "TodoWrite", {"todos": [{"content": "A", "status": "completed"},
                                             {"content": "B", "status": "in_progress"}]})
    assert p.data["todos"] == [{"text": "A", "status": "completed"}, {"text": "B", "status": "in_progress"}]
    assert p.data["activity"].startswith("TodoWrite") and p.data["steps"] == 1 and p.changed
