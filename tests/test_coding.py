"""Personal coding bots: creation, settings validation and shielding.

Does not import app at collection time, so test_flow can set TB_DATA_DIR first.
"""
import json
import os
import sys
import tempfile

os.environ.setdefault("TB_DATA_DIR", tempfile.mkdtemp(prefix="teambots-coding-"))
os.environ.setdefault("TB_SECRET_KEY", "test-secret")
os.environ.setdefault("TB_SANDBOX", "local")

import pytest  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _register(c, username):
    r = c.post("/api/register", json={"username": username, "password": "password123", "display_name": username})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _client(enabled):
    from fastapi.testclient import TestClient
    from app.main import app
    from app import config
    old = config.CODING_BOTS
    config.CODING_BOTS = enabled
    try:
        with TestClient(app) as c:
            yield c
    finally:
        config.CODING_BOTS = old


@pytest.fixture
def client():
    yield from _client(True)


@pytest.fixture
def client_off():
    yield from _client(False)


def test_coding_routes_hidden_when_disabled(client_off):
    h = _register(client_off, "coding_off")
    assert client_off.get("/api/coding-bots", headers=h).status_code == 404
    assert client_off.post("/api/coding-bots", headers=h, json={"name": "Coder"}).status_code == 404


def test_create_coding_bot(client):
    from app import home
    from app.db import Bot, session
    h = _register(client, "coding_creator")
    r = client.post("/api/coding-bots", headers=h, json={"name": "Coder"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["runner"] == "claude_code" and b["model"] == "opus" and b["workdir"] == ""
    assert b["handle"] == f"code-{b['id']}"
    assert b["conversation"]["kind"] == "dm" and b["conversation"]["team_id"] == 0
    with session() as s:
        bot = s.get(Bot, b["id"])
        assert home.sandbox_key(bot) == f"home-u{bot.owner_id}"
        assert (bot.is_team, bot.published, bot.computer_use, bot.endpoint_id) == (False, False, True, 0)
        assert (bot.team_id, bot.is_home) == (0, False)
    assert [x["id"] for x in client.get("/api/coding-bots", headers=h).json()] == [b["id"]]


def test_patch_coding_bot(client):
    h = _register(client, "coding_patcher")
    bid = client.post("/api/coding-bots", headers=h, json={"name": "Coder"}).json()["id"]
    r = client.patch(f"/api/coding-bots/{bid}", headers=h,
                     json={"name": "Renamed", "model": "sonnet", "workdir": "proj/app", "instructions": "be brief"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert (b["name"], b["model"], b["workdir"], b["instructions"]) == ("Renamed", "sonnet", "proj/app", "be brief")
    assert b["conversation"]["id"]
    r = client.patch(f"/api/coding-bots/{bid}", headers=h, json={"workdir": ""})
    assert r.json()["workdir"] == "" and r.json()["name"] == "Renamed"


def test_coding_bot_rejects_bad_settings(client):
    h = _register(client, "coding_badsettings")
    assert client.post("/api/coding-bots", headers=h, json={"name": "x", "model": "opus; rm -rf /"}).status_code == 400
    assert client.post("/api/coding-bots", headers=h, json={"name": "x", "workdir": "../etc"}).status_code == 400
    assert client.post("/api/coding-bots", headers=h, json={"name": " "}).status_code == 400
    bid = client.post("/api/coding-bots", headers=h, json={"name": "ok"}).json()["id"]
    assert client.patch(f"/api/coding-bots/{bid}", headers=h, json={"model": "a b"}).status_code == 400
    assert client.patch(f"/api/coding-bots/{bid}", headers=h, json={"workdir": "/abs"}).status_code == 400


def test_coding_bot_cannot_be_shared_or_used_by_others(client):
    h = _register(client, "coding_sharer")
    bid = client.post("/api/coding-bots", headers=h, json={"name": "Coder"}).json()["id"]
    assert client.put(f"/api/bots/{bid}/share", headers=h, json={"published": True, "access": "team"}).status_code == 400
    assert client.patch(f"/api/bots/{bid}", headers=h, json={"endpoint_id": 1}).status_code == 400
    other = _register(client, "coding_other")
    assert client.patch(f"/api/coding-bots/{bid}", headers=other, json={"name": "mine"}).status_code == 404
    assert client.get("/api/coding-bots", headers=other).json() == []


def test_generic_bot_patch_keeps_coding_bot_invariants(client):
    h = _register(client, "coding_generic_patch")
    bid = client.post("/api/coding-bots", headers=h, json={"name": "Coder"}).json()["id"]
    assert client.patch(f"/api/bots/{bid}", headers=h, json={"model": "opus; rm -rf /"}).status_code == 400
    assert client.patch(f"/api/bots/{bid}", headers=h, json={"computer_use": False}).status_code == 400
    r = client.patch(f"/api/bots/{bid}", headers=h, json={"model": "sonnet"})
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "sonnet"


def test_parse_init():
    from app import coding
    assert coding.parse_event('{"type":"system","subtype":"init","session_id":"s1"}') == [{"kind": "session", "session_id": "s1"}]


def test_parse_assistant_text_and_tool_use():
    from app import coding
    line = json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "Ik kijk even"},
        {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "ls"}}]}})
    assert coding.parse_event(line) == [
        {"kind": "text", "text": "Ik kijk even"},
        {"kind": "tool_call", "id": "toolu_1", "name": "Bash", "arguments": '{"command": "ls"}'}]


def test_parse_tool_result_list_and_truncate():
    from app import coding
    line = json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": [{"type": "text", "text": "x" * 7000}]}]}})
    [item] = coding.parse_event(line)
    assert item["id"] == "toolu_1" and item["content"].endswith("[... truncated ...]") and len(item["content"]) < 6100


def test_parse_result():
    from app import coding
    line = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Klaar",
                       "total_cost_usd": 0.42, "usage": {"input_tokens": 10, "output_tokens": 3}})
    assert coding.parse_event(line) == [{"kind": "result", "text": "Klaar", "is_error": False,
                                         "cost_usd": 0.42, "usage": {"input_tokens": 10, "output_tokens": 3}}]


def test_parse_garbage():
    from app import coding
    assert coding.parse_event("not json") == [] and coding.parse_event('{"type":"other"}') == []


@pytest.mark.parametrize("line, expected", [
    ('{"type":"system","subtype":"x","message":"hi"}', []),
    ('{"type":"result","message":[1]}', [{"kind": "result", "text": "", "is_error": False, "cost_usd": None, "usage": {}}]),
    ('{"type":"assistant","message":"s"}', []),
    ('{"type":"user","message":5}', []),
    ('{"type":"assistant","message":{"content":[{"type":"text","text":null},{"type":"text","text":"ok"}]}}',
     [{"kind": "text", "text": ""}, {"kind": "text", "text": "ok"}]),
    ('{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"t","content":[{"type":"text","text":null},{"type":"text","text":"a"}]}]}}',
     [{"kind": "tool_result", "id": "t", "content": "a"}]),
    ('{"type":"result","total_cost_usd":"abc","result":null,"usage":"x"}',
     [{"kind": "result", "text": "", "is_error": False, "cost_usd": None, "usage": {}}]),
    ('{"type":"system","subtype":"init","session_id":5}', [{"kind": "session", "session_id": ""}]),
])
def test_parse_malformed_shapes_do_not_raise(line, expected):
    from app import coding
    assert coding.parse_event(line) == expected


# ---------------------------------------------------------------- run a turn (fake claude)

import time  # noqa: E402


def wait_for(fn, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(f"timed out after {timeout}s waiting for a condition")


def _uniq(prefix):
    return f"{prefix}_{os.getpid()}_{time.time_ns() % 10**9}"


@pytest.fixture
def fake_claude(tmp_path):
    from app import config
    wrapper = tmp_path / "claude"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{ROOT}/tests/fake_claude_code.py" "$@"\n')
    wrapper.chmod(0o755)
    old = (config.CODING_CLAUDE_BIN, config.CODING_POLL_S)
    config.CODING_CLAUDE_BIN, config.CODING_POLL_S = str(wrapper), 0.05
    try:
        yield
    finally:
        config.CODING_CLAUDE_BIN, config.CODING_POLL_S = old


def _login(owner_id):
    from app import config
    d = os.path.join(config.DATA_DIR, "workspaces", f"home-u{owner_id}", ".config", "claude")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, ".credentials.json"), "w") as f:
        f.write("{}")


def _make_bot(client, username, login=True, **body):
    from app.db import Bot, session
    h = _register(client, username)
    b = client.post("/api/coding-bots", headers=h, json={"name": "Coder", **body}).json()
    if login:
        with session() as s:
            _login(s.get(Bot, b["id"]).owner_id)
    return b["id"], b["conversation"]["id"], h


@pytest.fixture
def logged_in_bot(client, fake_claude):
    yield _make_bot(client, _uniq("cr"))


@pytest.fixture
def bot_without_login(client, fake_claude):
    yield _make_bot(client, _uniq("cn"), login=False)


def _say(client, h, conv, text):
    r = client.post(f"/api/conversations/{conv}/messages", headers=h, json={"content": text})
    assert r.status_code == 200, r.text


def _messages(conv):
    from app.db import Message, session, select
    with session() as s:
        return s.exec(select(Message).where(Message.conversation_id == conv).order_by(Message.id)).all()


def _assistant_texts(conv):
    return [m.content for m in _messages(conv) if m.role == "assistant" and m.content]


def _last_run(bid):
    from app.db import CodingRun, session, select
    with session() as s:
        return s.exec(select(CodingRun).where(CodingRun.bot_id == bid).order_by(CodingRun.id.desc())).first()


def _finished_run(bid):
    run = _last_run(bid)
    return run if run and run.status != "running" else None


def _usage_rows(bid):
    from app.db import LlmUsage, session, select
    with session() as s:
        return s.exec(select(LlmUsage).where(LlmUsage.bot_id == bid).order_by(LlmUsage.id)).all()


def test_run_posts_steps_and_reply(client, logged_in_bot):
    bid, conv, h = logged_in_bot
    _say(client, h, conv, "maak een test")
    wait_for(lambda: _finished_run(bid))
    texts = _assistant_texts(conv)
    assert texts[-1] == "echo:maak een test|resume:|system:"
    assert texts.count(texts[-1]) == 1  # the result text is not posted twice
    calls = [json.loads(m.tool_calls)[0]["function"]["name"] for m in _messages(conv) if m.tool_calls]
    assert calls == ["Bash"]
    assert any(m.role == "tool" and m.tool_call_id == "toolu_1" and m.content == "ok" for m in _messages(conv))
    run = _last_run(bid)
    assert run.status == "done" and run.session_id == "sess-1" and run.ended_at
    assert _usage_rows(bid)[-1].notes.endswith("claude_code")  # log_call prefixes its own note


def test_second_message_resumes_session(client, logged_in_bot):
    bid, conv, h = logged_in_bot
    _say(client, h, conv, "een")
    wait_for(lambda: _finished_run(bid))
    first = _last_run(bid).id
    _say(client, h, conv, "twee")
    wait_for(lambda: (r := _last_run(bid)) and r.id != first and r.status != "running")
    assert _assistant_texts(conv)[-1] == "echo:twee|resume:sess-1|system:"


def test_prompt_with_shell_characters_arrives_literally(client, logged_in_bot):
    bid, conv, h = logged_in_bot
    nasty = 'a "b" $(touch /tmp/pwned-coding-test) `id` \n c'
    _say(client, h, conv, nasty)
    wait_for(lambda: _finished_run(bid))
    assert _assistant_texts(conv)[-1].startswith("echo:" + nasty.strip())
    assert not os.path.exists("/tmp/pwned-coding-test")


def test_instructions_reach_the_process(client, fake_claude):
    bid, conv, h = _make_bot(client, _uniq("ci"), instructions="be brief")
    _say(client, h, conv, "hoi")
    wait_for(lambda: _finished_run(bid))
    assert _assistant_texts(conv)[-1] == "echo:hoi|resume:|system:be brief"


def test_partial_line_is_not_parsed():
    from app import coding
    assert coding._complete(b'{"a":1}\n{"b"') == (b'{"a":1}\n', 8)
    assert coding._complete(b'{"b"') == (b"", 0)


def test_not_logged_in_posts_hint(client, bot_without_login):
    bid, conv, h = bot_without_login
    _say(client, h, conv, "hoi")
    wait_for(lambda: any("niet ingelogd" in t for t in _assistant_texts(conv)))
    assert _last_run(bid) is None


def test_process_dying_fails_the_run_with_stderr(client, logged_in_bot):
    bid, conv, h = logged_in_bot
    _say(client, h, conv, "die now")
    run = wait_for(lambda: _finished_run(bid))
    assert run.status == "failed"
    last = _assistant_texts(conv)[-1]
    assert "De run stopte zonder resultaat." in last and "boom" in last


def test_message_during_run_is_held_then_runs_next(client, logged_in_bot):
    from app import agent
    bid, conv, h = logged_in_bot
    _say(client, h, conv, "sleep please")
    wait_for(lambda: (r := _last_run(bid)) and r.pid)
    _say(client, h, conv, "tweede")
    assert agent._held.get((conv, bid))
    first = _last_run(bid)
    os.kill(first.pid, 15)  # the fake takes 30 s to answer a "sleep" prompt: end it, the held message then runs
    wait_for(lambda: (r := _last_run(bid)) and r.id != first.id and r.status != "running", timeout=20)
    assert _assistant_texts(conv)[-1] == "echo:tweede|resume:sess-1|system:"


def test_lines_split_on_newline_only():
    from app import coding
    data = '{"a":"x y\u0085z\x0bw"}\n{"b":1}\n'.encode()
    assert coding._lines(data) == ['{"a":"x y\u0085z\x0bw"}', '{"b":1}']


def test_unicode_line_separators_arrive_intact(client, logged_in_bot):
    bid, conv, h = logged_in_bot
    _say(client, h, conv, "a b\u0085c")
    run = wait_for(lambda: _finished_run(bid))
    assert run.status == "done"
    assert _assistant_texts(conv)[-1] == "echo:a b\u0085c|resume:|system:"


def test_bad_workdir_posts_start_error(client, fake_claude):
    from app.db import Bot, session
    bid, conv, h = _make_bot(client, _uniq("cw"))
    with session() as s:
        b = s.get(Bot, bid)
        b.workdir = "../etc"
        s.add(b)
        s.commit()
    _say(client, h, conv, "hoi")
    wait_for(lambda: any("De run kon niet starten" in t for t in _assistant_texts(conv)))
    assert _last_run(bid) is None


# ---------------------------------------------------------------- stop, queue, restart

def _pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _stop(client, h, conv):
    client.post(f"/api/conversations/{conv}/stop", headers=h)


def test_queued_message_shows_in_state(client, logged_in_bot):
    bid, conv, h = logged_in_bot
    try:
        _say(client, h, conv, "sleep lang")
        wait_for(lambda: (r := _last_run(bid)) and r.pid)
        _say(client, h, conv, "daarna")
        st = client.get(f"/api/conversations/{conv}/state", headers=h).json()
        assert len(st["queued"]) == 1
    finally:
        _stop(client, h, conv)


def test_stop_kills_process(client, logged_in_bot):
    bid, conv, h = logged_in_bot
    try:
        _say(client, h, conv, "sleep lang")
        run = wait_for(lambda: (r := _last_run(bid)) and r.pid and r)
        _stop(client, h, conv)
        wait_for(lambda: _last_run(bid).status == "stopped")
        wait_for(lambda: not _pid_alive(run.pid))
        assert _assistant_texts(conv)[-1] == "Gestopt."
    finally:
        _stop(client, h, conv)


def test_cancel_without_stop_leaves_run_running_and_resume_all_picks_it_up(client, logged_in_bot):
    from app import agent, coding
    from app.db import CodingRun, session, select
    with session() as s:  # other tests may have left rows behind: only this run may be running
        for r in s.exec(select(CodingRun).where(CodingRun.status == "running")).all():
            r.status = "failed"
            s.add(r)
        s.commit()
    bid, conv, h = logged_in_bot
    try:
        _say(client, h, conv, "sleep lang")
        wait_for(lambda: (r := _last_run(bid)) and r.pid)
        agent._runs[(conv, bid)].task.cancel()  # simulates the app shutting down
        wait_for(lambda: (conv, bid) not in agent._runs)
        run = _last_run(bid)
        assert run.status == "running" and _pid_alive(run.pid)
        assert not [t for t in _assistant_texts(conv) if t == "Gestopt."]

        async def go():  # resume_all needs the running loop of the app
            return coding.resume_all(), (conv, bid) in agent._runs

        n, started = client.portal.call(go)
        assert n == 1 and started
    finally:
        _stop(client, h, conv)
        wait_for(lambda: (conv, bid) not in agent._runs)


def test_follow_gives_up_when_the_tail_keeps_failing(client, logged_in_bot, monkeypatch):
    from app import coding, sandbox
    bid, conv, h = logged_in_bot
    real = sandbox.sb_exec

    async def flaky(key, argv, *a, **kw):
        if argv[:2] == ["sh", "-c"] and "tail -c" in argv[2]:
            return 1, b""
        return await real(key, argv, *a, **kw)

    monkeypatch.setattr(sandbox, "sb_exec", flaky)
    _say(client, h, conv, "die now")
    run = wait_for(lambda: _finished_run(bid), timeout=20)
    assert run.status == "failed"
    assert "De run stopte zonder resultaat." in _assistant_texts(conv)[-1]


def test_stop_before_pid_is_stored_leaves_no_process(client, logged_in_bot, monkeypatch):
    import asyncio
    from app import coding, config, sandbox
    from app.db import Bot, session
    bid, conv, h = logged_in_bot
    real = sandbox.sb_spawn
    spawned = []

    async def slow_spawn(*a, **kw):
        await real(*a, **kw)
        spawned.append(True)
        await asyncio.sleep(2)  # the pid is not stored yet while the process runs

    monkeypatch.setattr(sandbox, "sb_spawn", slow_spawn)
    try:
        _say(client, h, conv, "sleep lang")
        wait_for(lambda: spawned)
        assert _last_run(bid).pid == 0
        _stop(client, h, conv)
        run = wait_for(lambda: (r := _last_run(bid)).status == "stopped" and r)
        with session() as s:
            owner = s.get(Bot, bid).owner_id
        ws = os.path.join(config.DATA_DIR, "workspaces", f"home-u{owner}")
        pid = int(open(os.path.join(ws, run.base + ".pid")).read())
        wait_for(lambda: not _pid_alive(pid))
        assert os.path.exists(os.path.join(ws, run.base + ".stop"))
    finally:
        _stop(client, h, conv)


def test_run_script_does_not_start_claude_after_stop_marker(client, fake_claude):
    import subprocess
    from app import coding, config
    ws = os.path.join(config.DATA_DIR, "stopmarker-ws")
    os.makedirs(os.path.join(ws, ".coding"), exist_ok=True)
    open(os.path.join(ws, ".coding", "run-x.stop"), "w").close()
    subprocess.run(["sh", "-c", coding.RUN_SCRIPT, "sh", ".coding/run-x", "", "opus", "", config.CODING_CLAUDE_BIN],
                   cwd=ws, check=True, timeout=10)
    assert not os.path.exists(os.path.join(ws, ".coding", "run-x.pid"))


def test_login_status(client, bot_without_login):
    from app.db import Bot, session
    bid, _, h = bot_without_login
    assert client.get(f"/api/coding-bots/{bid}/login", headers=h).json() == {"logged_in": False}
    with session() as s:
        _login(s.get(Bot, bid).owner_id)
    assert client.get(f"/api/coding-bots/{bid}/login", headers=h).json() == {"logged_in": True}


def test_login_routes_are_owner_only(client, logged_in_bot):
    bid, _, _ = logged_in_bot
    other = _register(client, _uniq("lo"))
    assert client.get(f"/api/coding-bots/{bid}/login", headers=other).status_code == 404
    assert client.post(f"/api/coding-bots/{bid}/login", headers=other).status_code == 404


def test_open_login_spawns_terminal(client, bot_without_login, monkeypatch):
    from app import coding
    bid, _, h = bot_without_login
    calls = []

    async def fake_spawn(key, argv, env=None):
        calls.append((key, argv, env))

    async def fake_env(key, bot_id, **kw):
        return {"DISPLAY": f":{100 + bot_id}"}

    monkeypatch.setattr(coding.sandbox, "sb_spawn", fake_spawn)
    monkeypatch.setattr(coding.screen, "_env", fake_env)
    r = client.post(f"/api/coding-bots/{bid}/login", headers=h)
    assert r.json() == {"screen": f"/api/bots/{bid}/screen/vnc"}
    key, argv, env = calls[0]
    assert key.startswith("home-u") and "xfce4-terminal" in argv[2] and env["DISPLAY"] == f":{100 + bid}"


def test_me_reports_coding_bots_on(client):
    assert client.get("/api/me", headers=_register(client, "coding_me_on")).json()["coding_bots"] is True


def test_me_reports_coding_bots_off(client_off):
    assert client_off.get("/api/me", headers=_register(client_off, "coding_me_off")).json()["coding_bots"] is False


# ---------------------------------------------------------------- final review fixes

def test_model_with_leading_dash_is_rejected(client):
    h = _register(client, _uniq("cdash"))
    assert client.post("/api/coding-bots", headers=h, json={"name": "x", "model": "-p"}).status_code == 400
    bid = client.post("/api/coding-bots", headers=h, json={"name": "ok"}).json()["id"]
    assert client.patch(f"/api/coding-bots/{bid}", headers=h, json={"model": "--resume"}).status_code == 400
    assert client.patch(f"/api/coding-bots/{bid}", headers=h, json={"model": "claude-opus-4.1"}).status_code == 200


def test_instructions_are_capped(client):
    from app import coding
    h = _register(client, _uniq("ccap"))
    too_long = "x" * (coding.INSTRUCTIONS_MAX + 1)
    assert client.post("/api/coding-bots", headers=h, json={"name": "x", "instructions": too_long}).status_code == 400
    bid = client.post("/api/coding-bots", headers=h, json={"name": "ok", "instructions": "x" * coding.INSTRUCTIONS_MAX}).json()["id"]
    assert client.patch(f"/api/coding-bots/{bid}", headers=h, json={"instructions": too_long}).status_code == 400


def test_flag_off_does_not_start_existing_coding_bot(client, logged_in_bot):
    from app import config
    from app.db import CodingRun, session, select
    bid, conv, h = logged_in_bot
    config.CODING_BOTS = False  # the client fixture restores it
    _say(client, h, conv, "hallo")
    wait_for(lambda: "Coding bots staan uit op deze server." in _assistant_texts(conv))
    with session() as s:
        assert not s.exec(select(CodingRun).where(CodingRun.bot_id == bid)).all()


def test_stop_drops_queued_messages(client, logged_in_bot):
    from app import agent
    bid, conv, h = logged_in_bot
    try:
        _say(client, h, conv, "sleep lang")
        wait_for(lambda: (r := _last_run(bid)) and r.pid)
        _say(client, h, conv, "daarna")
        _stop(client, h, conv)
        wait_for(lambda: _last_run(bid).status == "stopped")
        wait_for(lambda: (conv, bid) not in agent._runs)
        _say(client, h, conv, "nieuw")
        run = wait_for(lambda: (r := _last_run(bid)) and r.status == "done" and r)
        last = _assistant_texts(conv)[-1]
        assert last.startswith("echo:nieuw|") and "daarna" not in last
    finally:
        _stop(client, h, conv)


def test_delete_coding_bot_kills_running_claude(client, logged_in_bot):
    from app import agent, coding
    from app.db import Bot, CodingRun, session, select
    bid, conv, h = logged_in_bot
    _say(client, h, conv, "sleep lang")
    run = wait_for(lambda: (r := _last_run(bid)) and r.pid and r)
    assert client.delete(f"/api/bots/{bid}", headers=h).status_code == 200
    wait_for(lambda: not _pid_alive(run.pid))
    with session() as s:
        assert s.get(Bot, bid) is None
        assert s.get(CodingRun, run.id) is None  # its runs go with it, so a new bot that gets this id starts clean
    wait_for(lambda: (conv, bid) not in agent._runs)


def test_resume_all_ignores_runs_of_deleted_bots(client):
    from app import coding
    from app.db import CodingRun, session
    from app.db import select
    with session() as s:  # other tests may have left rows behind: only this run may be running
        for old in s.exec(select(CodingRun).where(CodingRun.status == "running")).all():
            old.status = "failed"
            s.add(old)
        s.commit()
        r = CodingRun(bot_id=999999, conversation_id=999999, requester_id=1, after_message_id=0, base=".coding/run-gone")
        s.add(r)
        s.commit()
        s.refresh(r)
        rid = r.id

    async def go():
        return coding.resume_all()

    client.portal.call(go)
    with session() as s:
        assert s.get(CodingRun, rid).status == "stopped"


def _sh(script, *args):
    import subprocess
    return subprocess.run(["sh", "-c", script, "sh", *map(str, args)], timeout=10).returncode


def test_pid_of_unrelated_process_counts_as_dead_and_is_not_killed(tmp_path):
    import subprocess
    from app import coding
    base = str(tmp_path / "run-1")  # no .exit file
    mine = os.getpid()  # alive, but not a claude process
    assert _sh(coding.DEAD_CHECK, base, mine, "claude") == 0
    assert _sh(coding.KILL_SCRIPT, mine, "claude") != 0
    assert _pid_alive(mine)
    # a process whose command line names the binary is alive and is killed
    p = subprocess.Popen(["sleep", "30"])
    try:
        assert _sh(coding.DEAD_CHECK, base, p.pid, "sleep") == 1
        assert _sh(coding.KILL_SCRIPT, p.pid, "sleep") == 0
        p.wait(timeout=10)
    finally:
        p.kill()
    assert _sh(coding.DEAD_CHECK, base, p.pid, "sleep") == 0
    assert _sh(coding.DEAD_CHECK, base, 0, "sleep") == 0


# ---------------------------------------------------------------- TeamBots tools over MCP

@pytest.fixture
def mcp_url():
    from app import config
    old = config.CODING_MCP_URL
    config.CODING_MCP_URL = "http://app.test:18080"
    try:
        yield config.CODING_MCP_URL
    finally:
        config.CODING_MCP_URL = old


def _open_run(bid, conv, status="running"):
    from app.db import Bot, CodingRun, session
    with session() as s:
        bot = s.get(Bot, bid)
        run = CodingRun(bot_id=bid, conversation_id=conv, requester_id=bot.owner_id, after_message_id=0,
                        status=status)
        s.add(run)
        s.commit()
        s.refresh(run)
        return run.id


def _rpc(client, run_id, method, params=None, rid=1, token=None):
    from app import coding_mcp
    tok = token if token is not None else coding_mcp.token(run_id)
    return client.post(coding_mcp.PATH, headers={"Authorization": f"Bearer {tok}"},
                       json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})


def _call(client, run_id, name, args):
    r = _rpc(client, run_id, "tools/call", {"name": name, "arguments": args})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_run_gets_teambots_mcp_config(client, fake_claude, mcp_url):
    from app import coding_mcp, config
    bid, conv, h = _make_bot(client, _uniq("cm"))
    _say(client, h, conv, "hoi")
    text = wait_for(lambda: next((t for t in _assistant_texts(conv) if t.startswith("echo:hoi")), None))
    assert text == f"echo:hoi|resume:|system:|mcp:{mcp_url}/api/coding/mcp"
    run = wait_for(lambda: _finished_run(bid))
    with open(os.path.join(config.DATA_DIR, "workspaces", f"home-u{run.requester_id}", run.base + ".mcp.json")) as f:
        server = json.load(f)["mcpServers"]["teambots"]
    assert server["type"] == "http"
    assert server["headers"]["Authorization"] == f"Bearer {coding_mcp.token(run.id)}"


def test_no_mcp_config_without_url(client, logged_in_bot):
    bid, conv, h = logged_in_bot
    _say(client, h, conv, "hoi")
    wait_for(lambda: _finished_run(bid))
    assert "|mcp:" not in _assistant_texts(conv)[-1]


def test_mcp_token_only_works_for_a_running_run(client, logged_in_bot):
    from app import coding_mcp
    bid, conv, _ = logged_in_bot
    run_id = _open_run(bid, conv)
    assert _rpc(client, run_id, "ping").json()["result"] == {}
    assert _rpc(client, run_id, "ping", token="").status_code == 401
    assert _rpc(client, run_id, "ping", token=f"{run_id}.nope").status_code == 401
    other = _open_run(bid, conv)
    assert _rpc(client, run_id, "ping", token=coding_mcp.token(other)[:-1] + "x").status_code == 401
    done = _open_run(bid, conv, status="done")
    assert _rpc(client, done, "ping").status_code == 401


def test_mcp_initialize_and_list_tools(client, logged_in_bot):
    bid, conv, _ = logged_in_bot
    run_id = _open_run(bid, conv)
    init = _rpc(client, run_id, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert init["serverInfo"]["name"] == "teambots" and "tools" in init["capabilities"]
    from app import coding_mcp
    r = client.post(coding_mcp.PATH, headers={"Authorization": f"Bearer {coding_mcp.token(run_id)}"},
                    json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert r.status_code == 202
    names = {t["name"] for t in _rpc(client, run_id, "tools/list").json()["result"]["tools"]}
    for want in ("memory", "skill_manage", "use_skill", "knowledge_write", "knowledge_history", "search_history",
                 "ask_bot", "read_messages", "post_to_channel", "get_overview", "create_routine", "list_routines",
                 "run_routine", "set_secret", "add_mcp_server", "http_request", "git_push", "screen_screenshot",
                 "screen_click"):
        assert want in names, want
    assert not names & {"run_command", "write_file", "read_file"}
    assert _rpc(client, run_id, "nope").json()["error"]["code"] == -32601


def test_mcp_knowledge_tools_write_and_read(client, logged_in_bot):
    bid, conv, _ = logged_in_bot
    run_id = _open_run(bid, conv)
    res = _call(client, run_id, "knowledge_write", {"path": "notes/plan.md", "content": "stap 1"})
    assert not res["isError"] and "created" in res["content"][0]["text"]
    text = _call(client, run_id, "knowledge_read", {"path": "notes/plan.md"})["content"][0]["text"]
    assert "stap 1" in text and "hash:" in text
    assert _call(client, run_id, "run_command", {"command": "id"})["isError"]


def test_mcp_risky_tool_waits_for_approval(client, logged_in_bot):
    import threading
    from app.db import Approval, Routine, session, select
    bid, conv, h = logged_in_bot
    run_id = _open_run(bid, conv)
    out = {}

    def call(key, name):
        out[key] = _call(client, run_id, "create_routine", {"name": name, "cron": "0 9 * * 1", "prompt": "rapport"})

    def pending():
        with session() as s:
            return s.exec(select(Approval).where(Approval.conversation_id == conv, Approval.status == "pending")).first()

    t = threading.Thread(target=call, args=("deny", "weg"))
    t.start()
    a = wait_for(pending)
    assert a.tool_name == "create_routine" and a.message_id == 0 and a.tool_call_id.startswith("mcp-")
    listed = client.get(f"/api/conversations/{conv}/approvals", headers=h).json()
    assert [x["id"] for x in listed] == [a.id]
    assert client.post(f"/api/approvals/{a.id}", headers=h, json={"allow": False}).status_code == 200
    t.join(10)
    assert out["deny"]["isError"] and out["deny"]["content"][0]["text"].startswith("denied")

    t = threading.Thread(target=call, args=("allow", "weekrapport"))
    t.start()
    a = wait_for(pending)
    assert client.post(f"/api/approvals/{a.id}", headers=h, json={"allow": True}).status_code == 200
    t.join(10)
    assert not out["allow"]["isError"] and "scheduled" in out["allow"]["content"][0]["text"]
    with session() as s:
        names = [r.name for r in s.exec(select(Routine).where(Routine.bot_id == bid)).all()]
    assert names == ["weekrapport"]
    # the approval was answered by the waiting MCP call: the agent loop did not post a tool message for it
    assert not [m for m in _messages(conv) if m.role == "tool" and m.tool_call_id == a.tool_call_id]


def test_mcp_approval_is_denied_when_the_run_ends(client, logged_in_bot):
    import threading
    from app.db import CodingRun, session
    bid, conv, _ = logged_in_bot
    run_id = _open_run(bid, conv)
    out = {}
    t = threading.Thread(target=lambda: out.update(r=_call(client, run_id, "add_mcp_server", {
        "name": "extra", "url": "http://127.0.0.1:9/mcp"})))
    t.start()
    wait_for(lambda: _approval_rows(conv))
    with session() as s:
        run = s.get(CodingRun, run_id)
        run.status = "done"
        s.add(run)
        s.commit()
    t.join(10)
    assert out["r"]["content"][0]["text"].startswith("denied")
    assert [a.status for a in _approval_rows(conv)] == ["denied"]


def _approval_rows(conv):
    from app.db import Approval, session, select
    with session() as s:
        return s.exec(select(Approval).where(Approval.conversation_id == conv)).all()


def test_mcp_url_host_is_resolved_in_the_app(mcp_url):
    from app import coding_mcp, config
    config.CODING_MCP_URL = "http://localhost:18080"
    assert coding_mcp.base_url() == "http://127.0.0.1:18080"
    config.CODING_MCP_URL = "http://10.1.2.3:18080/"
    assert coding_mcp.base_url() == "http://10.1.2.3:18080"
    config.CODING_MCP_URL = "http://no-such-host.invalid:18080"
    assert coding_mcp.base_url() == "http://no-such-host.invalid:18080"
