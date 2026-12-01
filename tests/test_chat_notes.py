"""Chat settings: bots read the name, intent and notes, rename the chat and append notes."""
import pytest
from sqlmodel import Session

from app import chat_notes, db, tools
from tests import mock_llm
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401


def test_members_set_intent_and_notes_and_see_the_info(login):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    st = b.get(f"/api/chats/{chat}/settings").json()
    assert st["intent"] == "" and st["notes"] == "" and st["notes_updated_at"] is None
    assert st["created_at"] and st["last_message_at"] is None and st["messages"] == 0
    b.post(f"/api/chats/{chat}/messages", json={"content": "hallo"})
    r = b.patch(f"/api/chats/{chat}", json={"intent": "  Een kostenoverzicht van Azure, wekelijks.  ",
                                             "notes": "- start"})
    assert r.status_code == 200, r.text and r.json()["name"] == "algemeen"
    st = a.get(f"/api/chats/{chat}/settings").json()
    assert st["intent"] == "Een kostenoverzicht van Azure, wekelijks." and st["notes"] == "- start"
    assert st["notes_updated_by"] == "b" and st["notes_updated_at"]
    assert st["last_message_by"] == "b" and st["messages"] == 1
    # Only the name: intent and notes stay.
    assert a.patch(f"/api/chats/{chat}", json={"name": "kosten"}).json()["name"] == "kosten"
    assert a.get(f"/api/chats/{chat}/settings").json()["intent"].startswith("Een kostenoverzicht")


def test_limits_outsiders_and_archived(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    assert a.patch(f"/api/chats/{chat}", json={"intent": "x" * (chat_notes.INTENT_MAX + 1)}).status_code == 400
    assert a.patch(f"/api/chats/{chat}", json={"name": " "}).status_code == 400
    c = login("c@ict.nl")
    assert c.get(f"/api/chats/{chat}/settings").status_code == 404
    assert c.patch(f"/api/chats/{chat}", json={"notes": "x"}).status_code == 404
    other = a.post(f"/api/projects/{pid}/chats", json={"name": "oud"}).json()["id"]
    assert a.post(f"/api/chats/{other}/archive").status_code == 200
    assert a.patch(f"/api/chats/{other}", json={"notes": "x"}).status_code == 409


def test_append_keeps_lines_and_drops_the_oldest_when_full():
    chat = db.Chat(project_id=1, name="x")

    class S:
        def add(self, _): pass
    chat_notes.append_notes(S(), chat, "PR 1 gemerged")
    chat_notes.append_notes(S(), chat, "- besluit: Resultaat")
    assert chat.notes == "- PR 1 gemerged\n- besluit: Resultaat"
    chat.notes = "\n".join(f"- regel {i}" for i in range(3000))
    chat_notes.append_notes(S(), chat, "nieuw")
    assert len(chat.notes) <= chat_notes.NOTES_MAX and chat.notes.endswith("- nieuw")
    assert chat.notes.startswith("- regel ")


def test_prompt_has_intent_and_newest_notes():
    chat = db.Chat(project_id=1, name="x", intent="Kosten bijhouden",
                   notes="\n".join(f"- regel {i}" for i in range(500)))
    p = chat_notes.prompt(chat)
    assert p.startswith("## This chat") and "Kosten bijhouden" in p and "you do not change it" in p
    assert "- regel 499" in p and "- regel 0\n" not in p and "older notes left out" in p
    assert "Name: x." in p and "chat_rename" in p
    assert "no intent or notes yet" in chat_notes.prompt(db.Chat(project_id=1, name="x"))


def test_bot_gets_intent_and_appends_a_note_without_approval(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    a.patch(f"/api/chats/{chat}", json={"intent": "Herleidbaarheid bouwen"})
    assert tools.approval_policy("chat_notes_append", {}) == "never"
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool("chat_notes_append",
                                                                           text="PR 97815 gemerged")})
    assert "notitie toegevoegd" in wait_for(lambda: bot_texts(a, chat))[0]
    assert not [m for m in messages(a, chat) if m["kind"] == "approval"]
    st = a.get(f"/api/chats/{chat}/settings").json()
    assert st["notes"] == "- PR 97815 gemerged" and st["notes_updated_by"] == "Dev"
    system = mock_llm.SEEN["requests"][-1]["messages"][0]["content"]
    assert "## This chat" in system and "Herleidbaarheid bouwen" in system
    names = {t["function"]["name"] for t in mock_llm.SEEN["requests"][-1]["tools"]}
    assert {"chat_notes_append", "chat_notes_set"} <= names and "chat_intent_set" not in names


def test_replacing_notes_asks_for_approval(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, auto_approve=True)  # even a bot that auto-approves asks for this one
    a.patch(f"/api/chats/{chat}", json={"notes": "- oud"})
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool("chat_notes_set", text="samenvatting")})
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"), None))
    assert card["meta"]["tool"] == "chat_notes_set"
    assert a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_once"}).status_code == 200
    assert "notities vervangen" in wait_for(lambda: bot_texts(a, chat))[0]
    assert a.get(f"/api/chats/{chat}/settings").json()["notes"] == "samenvatting"
    with Session(db.get_engine()) as s:
        assert s.get(db.Chat, chat).notes_updated_by_bot is not None


def test_bot_renames_the_chat_without_approval(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    assert tools.approval_policy("chat_rename", {}) == "never"
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool("chat_rename", name="  Kosten   Azure ")})
    assert "Kosten Azure" in wait_for(lambda: bot_texts(a, chat))[0]
    assert not [m for m in messages(a, chat) if m["kind"] == "approval"]
    assert a.get(f"/api/chats/{chat}/settings").json()["name"] == "Kosten Azure"
    system = mock_llm.SEEN["requests"][-1]["messages"][0]["content"]
    assert "Name: algemeen." in system
    with Session(db.get_engine()) as s:
        assert "Name: Kosten Azure." in chat_notes.prompt(s.get(db.Chat, chat))


@pytest.mark.parametrize(("name", "archived", "error"), [
    (" \n ", False, "naam is leeg"),
    ("x" * (chat_notes.NAME_MAX + 1), False, "het maximum is 100"),
    ("Nieuwe naam", True, "gearchiveerd"),
])
def test_rename_rejects_invalid_names_and_archived_chats(name, archived, error):
    chat = db.Chat(project_id=1, name="oud", archived_at=db.now() if archived else None)
    with Session(db.get_engine()) as s:
        with pytest.raises(ValueError, match=error):
            chat_notes.rename(s, chat, name)
    assert chat.name == "oud"
