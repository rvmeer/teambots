"""Bots read other chats of their own project: list_chats and read_chat."""
from sqlmodel import Session

from app import chat_tools, db
from tests.helpers import agent_env, bot_texts, make_bot, setup_project, tool, wait_for  # noqa: F401


def _post(c, chat, text):
    assert c.post(f"/api/chats/{chat}/messages", json={"content": text}).status_code == 200


def test_bot_reads_another_chat_of_its_project(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    other = a.post(f"/api/projects/{pid}/chats", json={"name": "ontwerp"}).json()["id"]
    _post(a, other, "besluit: we nemen optie B")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("read_chat", chat="ontwerp"))
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert "besluit: we nemen optie B" in reply and f"Chat #{other} ontwerp" in reply


def test_list_and_read_stay_inside_the_project(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    (b,), pid2, chat2 = setup_project(login, "b@ict.nl")
    _post(b, chat2, "geheim van een ander project")
    gone = a.post(f"/api/projects/{pid}/chats", json={"name": "weg"}).json()["id"]
    _post(a, chat, "hallo")
    with Session(db.get_engine()) as s:
        c = s.get(db.Chat, gone)
        c.deleted_at = db.now()
        s.add(c)
        s.commit()
        listing = chat_tools.list_chats(s, pid)
        assert f"#{chat} " in listing and "weg" not in listing and f"#{chat2} " not in listing
        for ref in (str(chat2), "weg", str(gone)):
            try:
                chat_tools.read_chat(s, pid, {"chat": ref})
                raise AssertionError(ref)
            except ValueError as e:
                assert "niet gevonden" in str(e)


def test_read_chat_pages_back_and_skips_steps(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    for i in range(5):
        _post(a, chat, f"bericht {i}")
    with Session(db.get_engine()) as s:
        s.add(db.Message(chat_id=chat, kind="step", content="ls -la"))
        s.commit()
        first = chat_tools.read_chat(s, pid, {"chat": str(chat), "limit": 2})
        assert "bericht 3" in first and "bericht 4" in first and "bericht 2" not in first and "ls -la" not in first
        oldest = int(first.split("before_id=")[1].split(")")[0])
        older = chat_tools.read_chat(s, pid, {"chat": f"#{chat}", "limit": 10, "before_id": oldest})
        assert "bericht 0" in older and "bericht 2" in older and "bericht 3" not in older
