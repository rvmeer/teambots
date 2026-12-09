"""Turns survive a restart of the app: queued and running turns are resumed by the next app process, coding runs
take over a claude that kept running, and a turn interrupted too often is given up with a message."""
import json
import os
import shutil

from sqlmodel import Session

from app import agent, db
from tests import mock_llm
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, wait_for  # noqa: F401
from tests.test_coding import _coder, claude_models, fake_claude  # noqa: F401


def _restart(login):
    """A new TestClient runs the app's startup again, as a new app process would."""
    return login("restart@ict.nl")


def _running_turn(c, chat, bot_id, text, **kw):
    uid = c.get("/api/me").json()["id"]
    with Session(db.get_engine()) as s:
        m = db.Message(chat_id=chat, author_user_id=uid, kind="text", content=text)
        s.add(m)
        s.commit()
        t = db.Turn(bot_id=bot_id, chat_id=chat, requested_by=uid, status="running", trigger_message_id=m.id,
                    progress={"started": db.now().isoformat(), "steps": 1}, **kw)
        s.add(t)
        s.commit()
        return t.id


def test_running_chat_turn_continues_after_a_restart(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    tid = _running_turn(a, chat, bot["id"], "@dev hoi")
    with Session(db.get_engine()) as s:
        s.add(db.Message(chat_id=chat, author_bot_id=bot["id"], turn_id=tid, kind="step", content="run_command: ls",
                         meta={"tool": "run_command", "args": {}, "output": "a.txt"}))
        s.commit()
    _restart(login)
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert "hoi" in reply
    system = mock_llm.SEEN["requests"][-1]["messages"][0]["content"]
    assert "interrupted by a restart" in system and "run_command: ls → a.txt" in system
    # The reply is posted just before the turn is marked done (agent._finish), so wait for the status too.
    wait_for(lambda: next(t for t in a.get(f"/api/chats/{chat}/turns").json() if t["id"] == tid)["status"] == "done")


def test_queued_turn_waits_for_the_next_process_when_shutting_down(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    agent.begin_shutdown()
    try:
        a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hallo"})
        import time
        time.sleep(0.3)
        assert [t["status"] for t in a.get(f"/api/chats/{chat}/turns").json()] == ["queued"]
    finally:
        agent.accept_turns()
    _restart(login)
    assert "hallo" in wait_for(lambda: bot_texts(a, chat))[0]


def test_turn_interrupted_too_often_is_given_up(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    tid = _running_turn(a, chat, bot["id"], "@dev hoi", resumes=agent.MAX_RESUMES)
    _restart(login)
    err = wait_for(lambda: [m for m in messages(a, chat) if m["kind"] == "error"])
    assert "herstart" in err[0]["content"]
    assert next(t for t in a.get(f"/api/chats/{chat}/turns").json() if t["id"] == tid)["status"] == "error"


def test_coding_turn_takes_over_claude_after_a_restart(login, fake_claude):
    from app import bridge
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    coder = _coder(a, pid)
    tid = _running_turn(a, chat, coder["id"], "@coder bouw iets", bridge_key="k-old")
    d = f"/tmp/tb-cc/{tid}"
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    events = [{"type": "assistant", "session_id": "s-old", "message": {"content": [
                  {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}},
              {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x"}]}},
              {"type": "result", "session_id": "s-old", "result": "HERVAT"}]
    for name, data in (("pid", "999999"), ("run.sh", "true"), ("exit", "0"),
                       ("out.jsonl", "".join(json.dumps(e) + "\n" for e in events))):
        with open(f"{d}/{name}", "w") as f:
            f.write(data)
    _restart(login)
    assert wait_for(lambda: bot_texts(a, chat))[0] == "HERVAT"  # read from the old output, claude not started again
    steps = [m for m in messages(a, chat) if m["kind"] == "step"]
    assert steps and steps[0]["meta"]["output"] == "x" and steps[0]["meta"]["tool_use_id"] == "t1"
    assert wait_for(lambda: "k-old" not in bridge._turns and not os.path.exists(d))  # cleaned up at the end
