import shutil

import pytest

from app import agent
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401

needs_tmux = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux missing")


def _post(c, chat, text):
    r = c.post(f"/api/chats/{chat}/messages", json={"content": text})
    assert r.status_code == 200, r.text
    return r.json()


def _approval(c, chat):
    return wait_for(lambda: next((m for m in messages(c, chat) if m["kind"] == "approval"
                                  and m["meta"]["status"] == "pending"), None))


def test_bot_only_replies_on_mention(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "gewoon praten")
    _post(a, chat, "@dev hoi")
    reply = wait_for(lambda: bot_texts(a, chat))
    assert reply[0].startswith("ECHO[gpt-4o]:") and "hoi" in reply[0]
    assert len(bot_texts(a, chat)) == 1


def test_bot_message_does_not_trigger_bots(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, "Dev")
    _post(a, chat, "@dev hoi")  # the mock echoes this, so the bot's own reply names @dev again
    reply = wait_for(lambda: bot_texts(a, chat))
    assert "@dev" in reply[0]
    import time
    time.sleep(0.5)
    assert len(bot_texts(a, chat)) == 1
    assert len(a.get(f"/api/chats/{chat}/turns").json()) == 1


def test_mentions_unknown_deleted_and_multiple(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, "Dev")
    make_bot(a, pid, "Ops")
    gone = make_bot(a, pid, "Oud")
    a.delete(f"/api/bots/{gone['id']}")
    _post(a, chat, "@dev en @ops en @oud en @niemand, mail@dev.nl")
    wait_for(lambda: len(bot_texts(a, chat)) >= 2)
    # The echoing mock bots name each other, so they start each other until the chain limit; never @oud.
    wait_for(lambda: all(t["status"] in ("done", "error", "stopped") for t in a.get(f"/api/chats/{chat}/turns").json()))
    authors = {m["author"]["name"] for m in messages(a, chat) if m["author"]["type"] == "bot"}
    assert authors == {"Dev", "Ops"}


def test_parse_mentions_ignores_emails():
    class B:
        def __init__(self, h): self.handle, self.deleted_at, self.disabled_at = h, None, None
    bots = [B("dev"), B("ops")]
    assert [b.handle for b in agent.parse_mentions("@dev @dev @Ops, a@dev.nl @devx", bots)] == ["dev", "ops"]


@needs_tmux
def test_run_command_needs_approval_from_requester_only(login, agent_env):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("run_command", command="echo hallo"))
    card = _approval(a, chat)
    assert card["meta"]["tool"] == "run_command" and card["meta"]["args"]["command"] == "echo hallo"
    assert b.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_once"}).status_code == 403
    assert a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_once"}).status_code == 200
    reply = wait_for(lambda: bot_texts(a, chat))
    assert reply[0].startswith("RESULT:") and "hallo" in reply[0]
    steps = [m for m in messages(b, chat) if m["kind"] == "step"]
    assert steps and "hallo" in steps[0]["meta"]["output"]


def test_approval_card_gives_the_approver_a_badge(login, agent_env):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("run_command", command="echo hallo"))
    card = _approval(a, chat)

    def unread(c):
        return {ch["id"]: ch["unread"] for ch in c.get(f"/api/projects/{pid}").json()["chats"]}[chat]
    assert unread(a) == 1 and unread(b) == 0  # only who has to decide
    a.post(f"/api/chats/{chat}/read")
    assert unread(a) == 0
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "deny"})


@needs_tmux
def test_allow_always_scoped_to_bot_and_chat(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    other_chat = a.post(f"/api/projects/{pid}/chats", json={"name": "twee"}).json()["id"]
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("run_command", command="echo een"))
    card = _approval(a, chat)
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_always"})
    wait_for(lambda: bot_texts(a, chat))
    _post(a, chat, "@dev " + tool("run_command", command="echo twee"))
    wait_for(lambda: len(bot_texts(a, chat)) == 2)
    assert len([m for m in messages(a, chat) if m["kind"] == "approval"]) == 1
    _post(a, other_chat, "@dev " + tool("run_command", command="echo drie"))
    assert _approval(a, other_chat)


@needs_tmux
def test_deny_returns_refusal_to_model(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("run_command", command="echo nee"))
    card = _approval(a, chat)
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "deny"})
    reply = wait_for(lambda: bot_texts(a, chat))
    assert "Geweigerd" in reply[0]


@needs_tmux
def test_auto_approve_skips_card(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, auto_approve=True)
    _post(a, chat, "@dev " + tool("run_command", command="echo auto"))
    reply = wait_for(lambda: bot_texts(a, chat))
    assert "auto" in reply[0]
    assert not [m for m in messages(a, chat) if m["kind"] == "approval"]


@needs_tmux
def test_without_approvals_every_action_runs_without_a_card(login, agent_env, monkeypatch):
    from app import config, db, tools
    monkeypatch.setattr(config, "APPROVALS", False)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("run_command", command="echo vrij"))
    assert "vrij" in wait_for(lambda: bot_texts(a, chat))[0]
    assert not [m for m in messages(a, chat) if m["kind"] == "approval"]
    bot = db.Bot(id=1, project_id=pid, name="x", handle="x")
    for name, args in [("scm_push", {"repo": "r", "branch": "main"}), ("scm_api", {"method": "DELETE", "path": "x"})]:
        assert not tools.needs_approval(None, bot, chat, name, args, 1)


def test_read_file_needs_no_approval(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("list_files", path="."))
    assert wait_for(lambda: bot_texts(a, chat))[0].startswith("RESULT:")


def test_chat_bot_reports_progress(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("list_files", path="."))
    wait_for(lambda: bot_texts(a, chat))
    turn = wait_for(lambda: next((t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "done"), None))
    p = turn["progress"]
    assert p["steps"] == 1 and p["started"] and p["since"] and p["activity"] == "denkt na…"


def test_same_bot_two_chats_run_in_parallel(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    chat2 = a.post(f"/api/projects/{pid}/chats", json={"name": "twee"}).json()["id"]
    make_bot(a, pid)
    _post(a, chat, "@dev SLOW 3 eerste")
    wait_for(lambda: [t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "running"])
    _post(a, chat2, "@dev tweede")
    r2 = wait_for(lambda: bot_texts(a, chat2), timeout=2)  # does not wait for the slow turn in the other chat
    assert "tweede" in r2[0] and "eerste" not in r2[0]
    assert [t["status"] for t in a.get(f"/api/chats/{chat}/turns").json()] == ["running"]
    r1 = wait_for(lambda: bot_texts(a, chat), timeout=15)
    assert "eerste" in r1[0] and "tweede" not in r1[0]


def test_same_bot_same_chat_is_queued(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev SLOW 1.5 eerste")
    wait_for(lambda: [t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "running"])
    _post(a, chat, "@dev tweede")
    assert sorted(t["status"] for t in a.get(f"/api/chats/{chat}/turns").json()) == ["queued", "running"]
    texts = wait_for(lambda: len(bot_texts(a, chat)) == 2 and bot_texts(a, chat), timeout=15)
    assert "eerste" in texts[0] and "tweede" in texts[1]


def test_stop_turn(login, agent_env):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev SLOW 3 lang")
    turn = wait_for(lambda: [t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "running"])[0]
    assert b.post(f"/api/turns/{turn['id']}/stop").status_code == 200
    wait_for(lambda: a.get(f"/api/chats/{chat}/turns").json()[0]["status"] == "stopped")
    import time
    time.sleep(3.5)
    assert bot_texts(a, chat) == []


def test_history_and_agents_md_in_prompt(login, agent_env):
    from tests import mock_llm
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    a.patch(f"/api/projects/{pid}", json={"agents_md": "PROJECTREGEL-42"})
    make_bot(a, pid, instructions="BOTREGEL-7")
    _post(b, chat, "eerdere opmerking van b")
    _post(a, chat, "@dev wat zei b?")
    wait_for(lambda: bot_texts(a, chat))
    body = mock_llm.SEEN["requests"][-1]
    system = body["messages"][0]["content"]
    assert "PROJECTREGEL-42" in system and "BOTREGEL-7" in system
    assert any("eerdere opmerking van b" in (m.get("content") or "") for m in body["messages"][1:])


def test_archive_stops_running_and_queued_turns(login, agent_env):
    from sqlmodel import Session, select
    from app import db
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    adm = login("admin@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("run_command", command="echo wacht"))
    _approval(a, chat)  # the first turn now waits for approval
    _post(a, chat, "@dev tweede")  # queued behind it
    assert adm.post(f"/api/admin/projects/{pid}/archive").status_code == 200

    def statuses():
        with Session(db.get_engine()) as s:
            return [t.status for t in s.exec(select(db.Turn).order_by(db.Turn.id)).all()]
    try:
        wait_for(lambda: statuses() == ["stopped", "stopped"], timeout=5)
    except AssertionError:
        raise AssertionError(statuses())
    with Session(db.get_engine()) as s:
        assert not [m for m in s.exec(select(db.Message).where(db.Message.kind == "text")).all() if m.author_bot_id]


@needs_tmux
def test_anthropic_bot_keeps_thinking_between_tool_steps(login, agent_env, monkeypatch):
    from tests import mock_llm
    monkeypatch.setenv("TB_MODELS", "gpt-4o,claude-opus-5-5")
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, model="claude-opus-5-5", auto_approve=True)
    _post(a, chat, "@dev " + tool("run_command", command="echo hallo"))
    reply = wait_for(lambda: bot_texts(a, chat), timeout=20)
    assert reply[0].startswith("RESULT:") and "hallo" in reply[0]
    assistant = mock_llm.SEEN["requests"][-1]["messages"][1]
    assert assistant["content"][0]["signature"] == "sig-mock"


@pytest.mark.parametrize("model", ["gpt-4o", "claude-opus-5-5"])
def test_bot_views_an_image(login, agent_env, monkeypatch, model):
    from tests import mock_llm
    monkeypatch.setenv("TB_MODELS", "gpt-4o,claude-opus-5-5")
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    a.post(f"/api/projects/{pid}/files", files={"file": ("foto.png", b"\x89PNG1234", "image/png")})
    make_bot(a, pid, model=model)
    _post(a, chat, "@dev " + tool("view_image", path="/workspace/uploads/foto.png"))
    reply = wait_for(lambda: bot_texts(a, chat))
    assert reply[0] == "IMAGE: image/png 8"  # the mock describes the image part it received
    steps = [m for m in messages(a, chat) if m["kind"] == "step"]
    assert steps[0]["meta"]["tool"] == "view_image" and "base64" not in steps[0]["meta"]["output"]
    assert "approval" not in [m["kind"] for m in messages(a, chat)]


def test_view_image_refuses_other_files(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    a.post(f"/api/projects/{pid}/files", files={"file": ("a.txt", b"hoi", "text/plain")})
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("view_image", path="uploads/a.txt"))
    reply = wait_for(lambda: bot_texts(a, chat))
    assert reply[0].startswith("RESULT: fout:")



def test_deleting_chat_stops_its_turns(login, agent_env):
    from sqlmodel import Session
    from app import db
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev SLOW 3 lang")
    turn = wait_for(lambda: [t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "running"])[0]
    assert a.post(f"/api/chats/{chat}/archive").status_code == 200
    assert a.delete(f"/api/chats/{chat}").status_code == 200

    def status():
        with Session(db.get_engine()) as s:
            return s.get(db.Turn, turn["id"]).status
    wait_for(lambda: status() == "stopped")


def test_archiving_chat_stops_its_turns(login, agent_env):
    from sqlmodel import Session
    from app import db
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev SLOW 3 lang")
    turn = wait_for(lambda: [t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "running"])[0]
    assert a.post(f"/api/chats/{chat}/archive").status_code == 200

    def status():
        with Session(db.get_engine()) as s:
            return s.get(db.Turn, turn["id"]).status
    wait_for(lambda: status() == "stopped")


@needs_tmux
def test_open_approval_card_expires_when_the_turn_ends(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("run_command", command="echo later"))
    card = _approval(a, chat)
    turn = next(t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "running")
    assert a.post(f"/api/turns/{turn['id']}/stop").status_code == 200
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"
                                  and m["meta"]["status"] == "expired"), None))
    assert a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_once"}).status_code != 200


def test_startup_expires_orphaned_approval_cards(login, agent_env):
    from app import agent, db
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    with db.Session(db.get_engine()) as s:
        turn = db.Turn(bot_id=bot["id"], chat_id=chat, requested_by=1, status="running")
        s.add(turn)
        s.commit()
        appr = db.Approval(turn_id=turn.id, tool="scm_push", args={})
        s.add(appr)
        s.commit()
        msg = db.Message(project_id=pid, chat_id=chat, author_bot_id=bot["id"], turn_id=turn.id, kind="approval",
                         content="dev wil scm_push uitvoeren", meta={"approval_id": appr.id, "status": "pending"})
        s.add(msg)
        s.commit()
        appr.message_id = msg.id
        s.add(appr)
        s.commit()
    agent.abandon_unfinished_turns()
    card = next(m for m in messages(a, chat) if m["kind"] == "approval")
    assert card["meta"]["status"] == "expired"
