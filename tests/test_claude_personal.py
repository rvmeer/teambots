"""Personal bots on Claude Code with the owner's own Claude subscription (besluit 038): login via the browser
(`claude setup-token`, the code typed into a pseudo-terminal), runs in the owner's own computer without the Foundry,
resume, and a refused login. `claude` is a fake."""
import json
import os

import pytest

from app import claude_personal as cp
from tests.helpers import bot_texts, messages, setup_project, wait_for

TOKEN = "sk-ant-oat01-" + "x" * 40

FAKE_CLAUDE = r'''#!/usr/bin/env python3
"""Stands in for Claude Code: `setup-token` (sign-in URL, code from the terminal, token) and `-p` (stream-json)."""
import json, os, sys, uuid
a = sys.argv[1:]
if a[:1] == ["setup-token"]:
    url = "https://claude.ai/oauth/authorize?code=true&client_id=abc&state=xyz"
    print("\x1b[2GBrowser\x1b[10Gdidn't open? Use the url below to sign in\r\n\x1b]8;id=1;" + url + "\x07" + url
          + "\x1b]8;;\x07\r\n\x1b[2GPaste code here if prompted", flush=True)
    if not sys.stdin.isatty():
        sys.exit(2)
    code = input().strip()
    if code != "GOOD#code-1234":
        print("OAuth error: Invalid code", flush=True)
        sys.exit(1)
    print("Your OAuth token (valid for 1 year):\r\n\r\n\x1b[2G__TOKEN__\r\n\r\nStore this token securely.", flush=True)
    sys.exit(0)
def opt(name):
    return a[a.index(name) + 1] if name in a else None
prompt = a[a.index("-p") + 1]
conf = os.environ["CLAUDE_CONFIG_DIR"]
sid = opt("--resume") or f"s-{uuid.uuid4().hex[:6]}"
os.makedirs(f"{conf}/projects/ws", exist_ok=True)
open(f"{conf}/projects/ws/{sid}.jsonl", "a").close()
def out(o):
    print(json.dumps(o), flush=True)
out({"type": "system", "subtype": "init", "session_id": sid})
if "AUTHFAIL" in prompt:
    out({"type": "result", "subtype": "success", "is_error": True, "session_id": sid,
         "result": "Failed to authenticate. API Error: 401 OAuth token has expired."})
    sys.exit(1)
if "QUOTA" in prompt:
    out({"type": "result", "is_error": True, "errors": ["You've hit your limit · resets 10pm (Europe/Amsterdam)"]})
    sys.exit(1)
if "ECHOTOKEN" in prompt:
    out({"type": "result", "is_error": True, "result": "Diagnostic: " + os.environ["CLAUDE_CODE_OAUTH_TOKEN"]})
    sys.exit(1)
info = {"model": opt("--model"), "resume": opt("--resume"), "conf": conf, "sid": sid,
        "oauth_ok": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") == "__TOKEN__", "prompt_tool": opt("--permission-prompt-tool"),
        "foundry": [k for k in os.environ if "FOUNDRY" in k or k in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL")],
        "mcp_url": json.load(open(opt("--mcp-config")))["mcpServers"]["teambots"]["url"]}
out({"type": "result", "subtype": "success", "is_error": False, "session_id": sid, "result": "KLAAR " + json.dumps(info)})
'''.replace("__TOKEN__", TOKEN)


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").write_text(FAKE_CLAUDE)
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("TB_CLAUDE_PERSONAL", "1")
    monkeypatch.setenv("TB_CLAUDE_PERSONAL_HOME", str(tmp_path / "claude-home"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-reach-claude")
    from app import coding
    monkeypatch.setattr(coding, "POLL_SECONDS", 0.1)
    monkeypatch.setattr(coding, "RUN_ROOT", str(tmp_path / "turns"))
    return tmp_path / "claude-home"


def _personal(c, pid, kind="coding", model="claude:opus"):
    r = c.post(f"/api/projects/{pid}/bots", json={"name": "Mine", "model": model, "kind": kind, "personal": True})
    assert r.status_code == 200, r.text
    return r.json()


def _result(text):
    assert text.startswith("KLAAR "), text
    return json.loads(text[6:])


def test_claude_models_only_for_personal_bots(login, fake_claude):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert {"name": "claude:opus", "model": "opus", "format": "Claude"} in a.get("/api/models").json()
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Shared", "model": "claude:opus", "kind": "coding"})
    assert r.status_code == 400 and "persoonlijke bot" in r.json()["detail"]
    coder = _personal(a, pid)
    assert (coder["kind"], coder["engine"], coder["personal"]) == ("coding", "claude-personal", True)


def test_personal_claude_and_project_engine_selection_remain_separate(login, fake_claude):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    coder = _personal(a, pid)
    changed = a.patch(f"/api/bots/{coder['id']}", json={"model": "claude:sonnet"})
    assert changed.status_code == 200 and changed.json()["engine"] == "claude-personal"
    assert a.patch(f"/api/bots/{coder['id']}", json={"engine": "opencode"}).status_code == 400
    assert a.post(f"/api/projects/{pid}/bots", json={
        "name": "Bad", "model": "claude:opus", "kind": "coding", "personal": True,
        "engine": "opencode"}).status_code == 400
    project = a.post(f"/api/projects/{pid}/bots", json={
        "name": "Project", "model": "gpt-4o", "kind": "coding", "engine": "opencode"})
    assert project.status_code == 200 and project.json()["engine"] == "opencode"


def test_login_via_the_browser_then_the_bot_runs_on_the_own_subscription(login, fake_claude):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _personal(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@mine maak een README"})
    assert "nog niet ingelogd" in wait_for(lambda: bot_texts(a, chat))[0]  # no login yet: it runs nothing

    assert a.get(f"/api/projects/{pid}/claude").json() == {"state": "none"}
    r = a.post(f"/api/projects/{pid}/claude/login").json()
    assert r == {"state": "waiting", "url": "https://claude.ai/oauth/authorize?code=true&client_id=abc&state=xyz"}
    assert a.post(f"/api/projects/{pid}/claude/login/code", json={"code": "nope"}).status_code == 400
    assert a.post(f"/api/projects/{pid}/claude/login/code", json={"code": "GOOD#code-1234"}).json() == \
        {"state": "linked"}
    token_file = fake_claude / cp.TOKEN_FILE
    assert token_file.read_text() == TOKEN and oct(token_file.stat().st_mode & 0o777) == "0o600"
    assert TOKEN not in (fake_claude / ".teambots-login" / "out").read_text()  # the log never keeps the token
    assert b.get(f"/api/projects/{pid}/claude").json()["state"] == "linked"  # one machine in tests: no isolation

    a.post(f"/api/chats/{chat}/messages", json={"content": "@mine maak een README"})
    info = _result(wait_for(lambda: len(bot_texts(a, chat)) == 2 and bot_texts(a, chat))[1])
    assert info["oauth_ok"] and info["foundry"] == [] and info["model"] == "opus"
    assert info["conf"] == f"{fake_claude}/config" and info["resume"] is None
    assert info["mcp_url"].endswith(":8091/mcp")

    a.post(f"/api/chats/{chat}/messages", json={"content": "@mine en nu tests"})
    assert _result(wait_for(lambda: len(bot_texts(a, chat)) == 3 and bot_texts(a, chat))[2])["resume"] == info["sid"]

    assert a.delete(f"/api/projects/{pid}/claude/login").json() == {"state": "none"}
    assert not token_file.exists() and a.get(f"/api/projects/{pid}/claude").json() == {"state": "none"}


def test_a_wrong_code_fails_the_login(login, fake_claude):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert a.post(f"/api/projects/{pid}/claude/login").json()["state"] == "waiting"
    r = a.post(f"/api/projects/{pid}/claude/login/code", json={"code": "WRONG#code-1234"}).json()
    assert r["state"] == "failed" and "Invalid code" in r["detail"]
    assert not (fake_claude / cp.TOKEN_FILE).exists()


def test_a_refused_login_asks_to_log_in_again(login, fake_claude):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _personal(a, pid, kind="chat")
    fake_claude.mkdir(parents=True)
    (fake_claude / cp.TOKEN_FILE).write_text(TOKEN)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@mine AUTHFAIL"})
    assert "Log opnieuw in" in wait_for(lambda: bot_texts(a, chat))[0]
    assert not (fake_claude / cp.TOKEN_FILE).exists()


def test_off_by_default(login, monkeypatch):
    monkeypatch.delenv("TB_CLAUDE_PERSONAL", raising=False)
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert a.get(f"/api/projects/{pid}/claude").json() == {"state": "off"}
    assert a.post(f"/api/projects/{pid}/claude/login").status_code == 404
    assert a.put(f"/api/projects/{pid}/claude/login/token", json={"token": TOKEN}).status_code == 404
    assert not any(m["format"] == "Claude" for m in a.get("/api/models").json())


def test_paste_setup_token_replace_and_run(login, fake_claude, monkeypatch):
    from app.sandbox.local import LocalSandbox
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    outsider = login("outsider@ict.nl")
    seen = []
    original = LocalSandbox.run_personal

    async def record(self, project_id, user_id, argv, stdin, env, timeout):
        seen.append((project_id, user_id, argv, stdin))
        return await original(self, project_id, user_id, argv, stdin, env, timeout)

    monkeypatch.setattr(LocalSandbox, "run_personal", record)
    url = f"/api/projects/{pid}/claude/login/token"
    assert outsider.put(url, json={"token": TOKEN}).status_code == 404
    first = a.put(url, json={"token": " \n" + TOKEN + "\n "})
    assert first.json() == {"state": "linked"} and TOKEN not in first.text
    assert TOKEN not in a.get(f"/api/projects/{pid}/claude").text
    assert all(c[1] == a.get("/api/me").json()["id"] for c in seen)
    assert any(c[3] == TOKEN.encode() for c in seen) and all(TOKEN not in str(c[2]) for c in seen)
    file = fake_claude / cp.TOKEN_FILE
    assert file.read_text() == TOKEN and file.stat().st_mode & 0o777 == 0o600
    assert fake_claude.stat().st_mode & 0o777 == 0o700
    assert a.put(url, json={"token": "not-a-token"}).status_code == 400
    assert file.read_text() == TOKEN
    assert a.put(url, json={"token": "sk-ant-oat01-" + "y" * 40}).status_code == 200
    assert file.read_text() != TOKEN
    assert a.put(url, json={"token": TOKEN}).status_code == 200
    _personal(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@mine maak een README"})
    info = _result(wait_for(lambda: bot_texts(a, chat))[0])
    assert info["oauth_ok"] and info["foundry"] == [] and info["model"] == "opus"
    assert TOKEN not in str(messages(a, chat))
    b.get(f"/api/projects/{pid}/claude")
    assert seen[-1][1] == b.get("/api/me").json()["id"]  # Docker selects that person's own volume


def test_paste_does_not_race_browser_login_and_reports_storage_errors(login, fake_claude, monkeypatch):
    from app.sandbox.base import ExecResult
    from app.sandbox.local import LocalSandbox
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    url = f"/api/projects/{pid}/claude/login/token"
    assert a.post(f"/api/projects/{pid}/claude/login").json()["state"] == "waiting"
    assert a.put(url, json={"token": TOKEN}).status_code == 409
    assert not (fake_claude / cp.TOKEN_FILE).exists()
    a.delete(f"/api/projects/{pid}/claude/login")
    original = LocalSandbox.run_personal

    async def failed(self, project_id, user_id, argv, stdin, env, timeout):
        if argv[0] == "python3":
            return ExecResult("diagnostic with " + TOKEN, 1)
        return await original(self, project_id, user_id, argv, stdin, env, timeout)

    monkeypatch.setattr(LocalSandbox, "run_personal", failed)
    result = a.put(url, json={"token": TOKEN})
    assert result.status_code == 502 and TOKEN not in result.text


@pytest.mark.parametrize(("prompt", "expected"), [
    ("QUOTA", "abonnementslimiet"), ("ECHOTOKEN", "[Claude-token afgeschermd]")])
def test_subscription_limit_and_token_redaction(login, fake_claude, prompt, expected):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    a.put(f"/api/projects/{pid}/claude/login/token", json={"token": TOKEN})
    _personal(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": f"@mine {prompt}"})
    text = wait_for(lambda: bot_texts(a, chat))[0]
    assert expected in text and TOKEN not in str(messages(a, chat))
    if prompt == "QUOTA":
        assert "resets 10pm" in text
        assert (fake_claude / cp.TOKEN_FILE).read_text() == TOKEN
