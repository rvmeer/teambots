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


def test_opencode_project_bot_model_selection_and_engine_switch(login, claude_models):
    from app import db
    from sqlmodel import select
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    r = a.post(f"/api/projects/{pid}/bots", json={
        "name": "OpenCoder", "model": "gpt-4o", "kind": "coding", "engine": "opencode"})
    assert r.status_code == 200 and r.json()["engine"] == "opencode"
    coder = r.json()["id"]
    assert a.patch(f"/api/bots/{coder}", json={"model": "claude-sonnet-5-5"}).json()["engine"] == "opencode"
    with db.Session(db.get_engine()) as s:
        s.add(db.CodingSession(bot_id=coder, chat_id=chat, session_id="ses_old"))
        s.commit()
    assert a.patch(f"/api/bots/{coder}", json={"engine": "claude-code"}).json()["engine"] == "claude-code"
    with db.Session(db.get_engine()) as s:
        assert s.exec(select(db.CodingSession).where(db.CodingSession.bot_id == coder)).all() == []
    assert a.patch(f"/api/bots/{coder}", json={"model": "gpt-4o"}).status_code == 400
    assert a.patch(f"/api/bots/{coder}", json={"model": "gpt-4o", "engine": "opencode"}).status_code == 200
    for data in ({"kind": "chat", "engine": "opencode"},
                 {"kind": "coding", "engine": "opencode", "personal": True},
                 {"kind": "coding", "engine": "opencode", "model": "unknown"}):
        body = {"name": "Invalid", "model": "gpt-4o", **data}
        assert a.post(f"/api/projects/{pid}/bots", json=body).status_code == 400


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
    assert args[args.index("--cpus") + 1] == "4" and args[args.index("--pids-limit") + 1] == "1024"

    async def running(argv, stdin, timeout):
        seen.append(argv)
        return dsb.ExecResult("true", 0)
    monkeypatch.setattr(dsb, "docker", running)
    asyncio.run(sb.set_memory(7, 4))
    assert ["update", "--memory", "4g", "--memory-swap", "4g", "--cpus", "2", "tb-p7"] in seen
    asyncio.run(sb.set_memory(7, 8))
    assert ["update", "--memory", "8g", "--memory-swap", "8g", "--cpus", "4", "tb-p7"] in seen


FAKE_CLAUDE = r'''#!/usr/bin/env python3
"""Stands in for Claude Code: prints stream-json like `claude -p --output-format stream-json`."""
import json, os, sys, time
a = sys.argv[1:]
def opt(name):
    return a[a.index(name) + 1] if name in a else None
prompt = a[a.index("-p") + 1]
if "SLOW" in prompt:
    time.sleep(60)
if "OOM" in prompt:  # what the kernel does when the container's memory limit is hit
    import signal
    os.kill(os.getpid(), signal.SIGKILL)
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
        "skills": "## Skills" in opt("--append-system-prompt") and "teambots MCP tool use_skill" in opt("--append-system-prompt"),
        "conf": conf, "sid": sid, "tasks": os.environ.get("CLAUDE_CODE_ENABLE_TODO_TOOLS"),
        "mcp_timeout": os.environ.get("MCP_TOOL_TIMEOUT"),
        "chat": os.environ.get("TB_CHAT_ID"), "handle": os.environ.get("TB_BOT_HANDLE"),
        "worktree_rule": "tb-worktree" in opt("--append-system-prompt"),
        "hook": json.load(open(opt("--settings")))["hooks"]["PreToolUse"][0]["hooks"][0]["command"]}
info["hook_src"] = open(info["hook"].split()[1]).read()  # the turn's folder is gone once it ends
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


def test_coding_bot_runs_claude_code_and_resumes(login, fake_claude, tmp_path):
    from app import bridge
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder maak een README"})
    first = _result(wait_for(lambda: bot_texts(a, chat))[0])
    assert "maak een README" in first["prompt"] and first["resume"] is None and first["model"] == "claude-opus-5-5"
    assert first["prompt_tool"] == "mcp__teambots__approve" and not first["skip"]
    assert first["mcp_url"].endswith(":8091/mcp") and first["mcp_auth"] and first["system"] and first["skills"]
    assert first["tasks"] == "1"
    assert int(first["mcp_timeout"]) >= 60 * 60 * 1000  # waiting for a person's approval must not time out
    assert first["foundry"] == "1" and first["base"].endswith(":8091/anthropic") and first["key"] == "tbt_"
    assert first["chat"] == str(chat) and first["handle"] == "coder" and first["worktree_rule"]
    _check_no_wait_hook(first["hook"], first["hook_src"], tmp_path)
    steps = [m for m in messages(a, chat) if m["kind"] == "step" and not m["meta"].get("note")]
    assert steps and steps[0]["meta"]["tool"] == "Bash" and steps[0]["meta"]["output"] == "a.txt"
    assert bridge._turns == {}  # the turn's token is revoked
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder en nu tests"})
    second = _result(wait_for(lambda: len(bot_texts(a, chat)) == 2 and bot_texts(a, chat))[1])
    assert second["resume"] == first["sid"] and "en nu tests" in second["prompt"]


def _check_no_wait_hook(command, source, tmp_path):
    """The PreToolUse hook refuses long waits (a bot waiting for a build hangs for everyone) and allows the rest."""
    import json
    import shlex
    import subprocess

    python, path, *args = shlex.split(command)
    (tmp_path / "no_wait.py").write_text(source)

    def decide(cmd):
        out = subprocess.run([python, str(tmp_path / "no_wait.py"), *args], input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}}),
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out.strip() else "allow"
    assert decide("sleep 420") == decide("ls && sleep 5m") == decide("timeout 200 tail -f /dev/null") == "deny"
    assert decide("sleep 2; pytest -x") == decide("tail -f app.log") == "allow"


def test_auto_approve_skips_permission_prompts(login, fake_claude):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid, auto_approve=True)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder doe iets"})
    r = _result(wait_for(lambda: bot_texts(a, chat))[0])
    assert r["skip"] and r["prompt_tool"] is None


def test_without_approvals_claude_code_skips_permission_prompts(login, fake_claude, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "APPROVALS", False)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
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


# ---------------------------------------------------------------- several coding runs at the same time

def test_coding_advice_follows_memory():
    from app.coding import coding_advice
    from app.sandbox.base import cpus_for_memory
    assert [coding_advice(gb) for gb in (2, 4, 8)] == [1, 2, 4]
    assert [cpus_for_memory(gb) for gb in (2, 4, 8)] == [2, 2, 4]
    assert coding_advice(8, cpus=2) == 2  # never more runs than CPUs


def test_only_owner_sets_parallel_coding_runs(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    coding = a.get(f"/api/projects/{pid}").json()["coding"]
    assert coding == {"max_parallel": None, "advised": 1, "limit": 1, "memory_gb": 2, "cpus": 2}
    assert b.patch(f"/api/projects/{pid}", json={"max_parallel_coding": 2}).status_code == 403
    assert b.patch(f"/api/projects/{pid}", json={"description": "mag wel"}).status_code == 200
    for bad in (0, 7):
        assert a.patch(f"/api/projects/{pid}", json={"max_parallel_coding": bad}).status_code == 400
    r = a.patch(f"/api/projects/{pid}", json={"max_parallel_coding": 3})
    assert r.status_code == 200 and r.json()["coding"]["limit"] == 3 and r.json()["coding"]["max_parallel"] == 3
    assert a.patch(f"/api/projects/{pid}", json={"name": "Q"}).json()["coding"]["max_parallel"] == 3  # untouched
    r = a.patch(f"/api/projects/{pid}", json={"max_parallel_coding": None})  # follow the advice again
    assert r.json()["coding"]["max_parallel"] is None and r.json()["coding"]["limit"] == 1
    admin = login("admin@ict.nl")
    admin.patch(f"/api/admin/projects/{pid}", json={"memory_gb": 8})
    assert a.get(f"/api/projects/{pid}").json()["coding"] == {
        "max_parallel": None, "advised": 4, "limit": 4, "memory_gb": 8, "cpus": 4}


def _turn(c, chat):
    turns = c.get(f"/api/chats/{chat}/turns").json()
    return turns[0] if turns else None


def test_coding_runs_wait_for_a_slot_and_a_raise_lets_them_start(login, fake_claude):
    (a,), pid, chat1 = setup_project(login, "a@ict.nl")
    chats = [chat1] + [a.post(f"/api/projects/{pid}/chats", json={"name": f"c{i}"}).json()["id"] for i in (2, 3)]
    _coder(a, pid)
    assert a.patch(f"/api/projects/{pid}", json={"max_parallel_coding": 2}).status_code == 200
    try:
        for chat in chats[:2]:  # the same bot in two chats: both run
            a.post(f"/api/chats/{chat}/messages", json={"content": "@coder SLOW"})
        for chat in chats[:2]:
            wait_for(lambda: (_turn(a, chat) or {}).get("status") == "running")
        a.post(f"/api/chats/{chats[2]}/messages", json={"content": "@coder SLOW"})
        third = wait_for(lambda: (t := _turn(a, chats[2])) and t["waiting_for"] == "slot" and t)
        assert third["status"] == "queued"
        import time
        time.sleep(1)
        assert _turn(a, chats[2])["status"] == "queued"  # the limit holds
        a.patch(f"/api/projects/{pid}", json={"max_parallel_coding": 3})
        wait_for(lambda: _turn(a, chats[2])["status"] == "running", timeout=3)
        assert _turn(a, chats[2])["waiting_for"] == ""
    finally:
        for chat in chats:
            t = _turn(a, chat)
            if t:
                a.post(f"/api/turns/{t['id']}/stop")
        for chat in chats:
            wait_for(lambda: _turn(a, chat) is None or _turn(a, chat)["status"] not in ("queued", "running"))


def test_stop_while_waiting_for_a_slot(login, fake_claude):
    from app import coding
    (a,), pid, chat1 = setup_project(login, "a@ict.nl")
    chat2 = a.post(f"/api/projects/{pid}/chats", json={"name": "twee"}).json()["id"]
    _coder(a, pid)  # 2 GB: advice 1
    a.post(f"/api/chats/{chat1}/messages", json={"content": "@coder SLOW"})
    first = wait_for(lambda: (t := _turn(a, chat1)) and t["status"] == "running" and t)
    a.post(f"/api/chats/{chat2}/messages", json={"content": "@coder snel"})
    waiting = wait_for(lambda: (t := _turn(a, chat2)) and t["waiting_for"] == "slot" and t)
    assert waiting["slots"] == {"busy": 1, "max": 1}
    a.post(f"/api/turns/{waiting['id']}/stop")
    wait_for(lambda: _turn(a, chat2)["status"] == "stopped")
    a.post(f"/api/turns/{first['id']}/stop")
    wait_for(lambda: _turn(a, chat1)["status"] == "stopped", timeout=10)
    wait_for(lambda: coding.busy(pid) == 0)
    assert bot_texts(a, chat2) == []
    assert not coding._waiting[pid]


def test_out_of_memory_explains_the_limit(login, fake_claude):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _coder(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@coder OOM"})
    text = wait_for(lambda: bot_texts(a, chat))[0]
    assert "geheugentekort" in text and "exit 137" in text and "advies: 1" in text
    from sqlmodel import Session
    from app import db
    turn = wait_for(lambda: next((t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "done"), None))
    with Session(db.get_engine()) as s:
        assert "geheugentekort" in s.get(db.Turn, turn["id"]).error


def _bash_major() -> int:
    import subprocess
    try:
        out = subprocess.run(["bash", "-c", "echo ${BASH_VERSINFO[0]}"], capture_output=True, text=True).stdout
        return int(out.strip() or 0)
    except (OSError, ValueError):
        return 0


@pytest.mark.skipif(__import__("shutil").which("tmux") is None, reason="tmux missing")
# bash 3.2 (macOS) carries on with the rest of a sourced script after Ctrl-C; the sandbox image has bash 5
@pytest.mark.skipif(_bash_major() < 4, reason="needs bash 4 or newer, like the sandbox image")
def test_stop_interrupts_only_the_bots_shell_in_that_chat(tmp_path, monkeypatch):
    from app import config
    from app.sandbox.local import LocalSandbox
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    sb = LocalSandbox()

    async def scenario():
        # chat 1 and chat 11: tmux would match "bot5-c1" as a prefix of "bot5-c11" without exact targets
        runs = [asyncio.ensure_future(sb.exec_in_session(1, 5, "sleep 2; echo klaar", {}, 20, chat)) for chat in (1, 11)]
        await asyncio.sleep(0.8)
        await sb.interrupt(1, 5, 1)
        return await asyncio.gather(*runs)
    try:
        stopped, other = asyncio.run(scenario())
        assert "klaar" not in stopped.output and stopped.exit_code != 0
        assert "klaar" in other.output and other.exit_code == 0
    finally:
        asyncio.run(sb.stop(1))


# ---------------------------------------------------------------- tb-worktree

def _git(*args, cwd=None):
    import subprocess
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout


def _tb_worktree(ws, chat, *args):
    import subprocess
    script = os.path.join(os.path.dirname(__file__), "..", "sandbox", "tb-worktree")
    env = {**os.environ, "TB_WORKSPACE": str(ws), "TB_CHAT_ID": str(chat), "TB_BOT_HANDLE": "code",
           "GIT_CONFIG_GLOBAL": "/dev/null"}
    return subprocess.run(["sh", script, *args], env=env, capture_output=True, text=True)


@pytest.fixture
def ws_with_repo(tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    _git("init", "-q", "-b", "main", cwd=origin)
    (origin / "a.txt").write_text("a")
    _git("add", ".", cwd=origin)
    _git("commit", "-qm", "eerste", cwd=origin)
    ws = tmp_path / "ws"
    (ws / "repos").mkdir(parents=True)
    _git("clone", "-q", str(origin), str(ws / "repos" / "app"))
    return ws


def test_tb_worktree_gives_each_chat_its_own_branch(ws_with_repo):
    ws = ws_with_repo
    r = _tb_worktree(ws, 1, "app")
    assert r.returncode == 0, r.stderr
    path = r.stdout.strip()
    assert path == f"{ws}/work/chat-1/app" and (ws / "work/chat-1/app/a.txt").exists()
    assert _git("branch", "--show-current", cwd=path).strip() == "bot/code/chat-1"
    assert _tb_worktree(ws, 1, "app").stdout.strip() == path  # again: the same worktree
    r2 = _tb_worktree(ws, 2, "app", "feature/x")
    assert r2.returncode == 0 and _git("branch", "--show-current", cwd=r2.stdout.strip()).strip() == "feature/x"
    # the commit made in a worktree is a branch of repos/app, so scm_push from there finds it
    (ws / "work/chat-2/app/b.txt").write_text("b")
    _git("add", ".", cwd=r2.stdout.strip())
    _git("commit", "-qm", "b", cwd=r2.stdout.strip())
    assert "b" in _git("log", "--format=%s", "feature/x", cwd=ws / "repos/app").split()
    assert _git("status", "--porcelain", cwd=ws / "repos/app") == ""  # the clone itself is untouched


def test_tb_worktree_refuses_a_branch_in_use_by_another_chat(ws_with_repo):
    ws = ws_with_repo
    assert _tb_worktree(ws, 1, "app", "feature/x").returncode == 0
    r = _tb_worktree(ws, 2, "app", "feature/x")
    assert r.returncode == 3 and "al in gebruik" in r.stderr
    assert not (ws / "work/chat-2").exists()
    assert _tb_worktree(ws, 3, "bestaatniet").returncode == 2
    assert _tb_worktree(ws, 1, "app", "ander").returncode == 3  # chat 1 already has a worktree on feature/x


def test_deleting_a_chat_removes_its_clean_worktrees(ws_with_repo):
    import subprocess
    from app.coding import REMOVE_WORKTREES
    ws = ws_with_repo
    clean = _tb_worktree(ws, 1, "app").stdout.strip()
    dirty = _tb_worktree(ws, 2, "app").stdout.strip()
    (ws / "work/chat-2/app/a.txt").write_text("gewijzigd")
    for chat in (1, 2):
        subprocess.run(["sh", "-c", REMOVE_WORKTREES, "tb-clean", str(ws), str(chat)], check=True,
                       capture_output=True, env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null"})
    assert not os.path.exists(clean) and not (ws / "work/chat-1").exists()
    assert os.path.exists(dirty)  # uncommitted work is kept
    assert "bot/code/chat-1" in _git("branch", "--list", cwd=ws / "repos/app")  # the branch stays


def test_delete_chat_api_cleans_up_its_worktree(login, tmp_path):
    from app import config
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    chat2 = a.post(f"/api/projects/{pid}/chats", json={"name": "twee"}).json()["id"]
    ws = tmp_path / "workspaces" / f"p{pid}"
    assert str(ws).startswith(config.DATA_DIR)
    (ws / "repos").mkdir(parents=True)
    origin = tmp_path / "origin"
    origin.mkdir()
    _git("init", "-q", "-b", "main", cwd=origin)
    _git("commit", "-q", "--allow-empty", "-m", "eerste", cwd=origin)
    _git("clone", "-q", str(origin), str(ws / "repos" / "app"))
    path = _tb_worktree(ws, chat2, "app").stdout.strip()
    assert os.path.isdir(path)
    assert a.post(f"/api/chats/{chat2}/archive").status_code == 200
    assert a.delete(f"/api/chats/{chat2}").status_code == 200
    wait_for(lambda: not os.path.exists(path))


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
    # Every tool call is in the trace, paired with its result (trace.py).
    from sqlmodel import Session, select
    from app import db
    with Session(db.get_engine()) as s:
        calls = s.exec(select(db.ToolCall).where(db.ToolCall.turn_id == turn["id"]).order_by(db.ToolCall.id)).all()
        assert s.get(db.Turn, turn["id"]).model == "claude-opus-5-5"
    assert [(c.tool, c.tool_use_id, c.status) for c in calls] == [
        ("Bash", "tu1", "ok"), ("TaskCreate", "tc1", "ok"), ("TaskCreate", "tc2", "ok"), ("TaskUpdate", "tu2", "ok"),
        ("Bash", "tu3", "ok")]
    assert calls[0].output == "a.txt" and calls[0].args == {"command": "ls"} and calls[0].message_id


def test_progress_follows_todowrite():
    from app.coding import Progress
    p = Progress()
    p.tool_use("t1", "TodoWrite", {"todos": [{"content": "A", "status": "completed"},
                                             {"content": "B", "status": "in_progress"}]})
    assert p.data["todos"] == [{"text": "A", "status": "completed"}, {"text": "B", "status": "in_progress"}]
    assert p.data["activity"].startswith("TodoWrite") and p.data["steps"] == 1 and p.changed
