"""A chat's result (app/deliverables.py): set by a person or a bot, shown with the chat, in every bot prompt."""
import pytest
from sqlmodel import Session

from app import db, deliverables
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401


def _chat(c, pid, chat):
    return next(x for x in c.get(f"/api/projects/{pid}/chats").json() if x["id"] == chat)


def test_person_sets_changes_and_clears_the_result(login):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    assert _chat(a, pid, chat)["deliverable"] is None
    r = b.put(f"/api/chats/{chat}/deliverable", json={"title": "Kostenoverzicht", "path": "/workspace/reports/kosten.md",
                                                      "brief": "per bot, laatste 4 weken"})
    assert r.status_code == 200, r.text
    assert r.json()["path"] == "reports/kosten.md" and r.json()["repo"] == ""
    got = _chat(a, pid, chat)["deliverable"]
    assert got["title"] == "Kostenoverzicht" and got["brief"] == "per bot, laatste 4 weken"
    r = a.put(f"/api/chats/{chat}/deliverable", json={"title": "Spec", "path": "repos/teambots/docs/specs/x.md"})
    assert r.json()["repo"] == "teambots"
    notices = [m["content"] for m in messages(a, chat) if m["kind"] == "notice"]
    assert "voegde een resultaat toe" in notices[0] and "wijzigde een resultaat" in notices[1]
    assert a.delete(f"/api/chats/{chat}/deliverable").status_code == 200
    assert _chat(a, pid, chat)["deliverable"] is None
    assert a.delete(f"/api/chats/{chat}/deliverable").status_code == 404


@pytest.mark.parametrize("path", ["/etc/passwd", "../x.md", "reports/../../x", "", "map/"])
def test_path_stays_in_workspace(login, path):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    r = a.put(f"/api/chats/{chat}/deliverable", json={"title": "X", "path": path})
    assert r.status_code == 400


def test_others_cannot_set_it(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    outsider = login("x@ict.nl")
    assert outsider.put(f"/api/chats/{chat}/deliverable", json={"title": "X", "path": "x.md"}).status_code in (403, 404)


def test_archived_chat_refuses(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    with Session(db.get_engine()) as s:
        c = s.get(db.Chat, chat)
        c.archived_at = db.now()
        s.add(c)
        s.commit()
    assert a.put(f"/api/chats/{chat}/deliverable", json={"title": "X", "path": "x.md"}).status_code == 409


def test_bot_proposes_the_result_and_the_prompt_carries_it(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, auto_approve=True)
    from app import tools
    assert tools.approval_policy("deliverable_set", {}) == "default"  # a card, unless the bot auto-approves
    with Session(db.get_engine()) as s:
        assert "has no results yet" in deliverables.prompt(s, chat)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "deliverable_set", title="Architectuur", path="diagrams/azure.drawio", brief="productie in rg-teambots")})
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert "diagrams/azure.drawio" in reply
    d = _chat(a, pid, chat)["deliverable"]
    assert d["title"] == "Architectuur"
    assert any("Dev namens" in m["content"] for m in messages(a, chat) if m["kind"] == "notice")
    with Session(db.get_engine()) as s:
        p = deliverables.prompt(s, chat)
        assert "/workspace/diagrams/azure.drawio" in p and "productie in rg-teambots" in p


def _turn_done(a, chat):
    turns = a.get(f"/api/chats/{chat}/turns").json()
    return turns and all(t["status"] in ("done", "error", "stopped") for t in turns)


def test_pin_shows_which_bot_updated_the_file(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, auto_approve=True)
    a.put(f"/api/chats/{chat}/deliverable", json={"title": "Kosten", "path": "reports/kosten.md"})
    d = _chat(a, pid, chat)["deliverable"]
    assert d["missing"] and d["changed"] is None
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "write_file", path="reports/kosten.md", content="# Kosten\n")})
    wait_for(lambda: _turn_done(a, chat))
    d = wait_for(lambda: _chat(a, pid, chat)["deliverable"]["changed"] and _chat(a, pid, chat)["deliverable"])
    assert not d["missing"] and d["changed"]["bot"] == "Dev" and d["changed"]["user"]
    first = d["changed"]["at"]
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool("read_file", path="reports/kosten.md")})
    wait_for(lambda: len(a.get(f"/api/chats/{chat}/turns").json()) == 2 and _turn_done(a, chat))
    assert _chat(a, pid, chat)["deliverable"]["changed"]["at"] == first  # reading is no change


def test_existing_file_is_nobodys_change_until_a_person_saves_it(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    r = a.put(f"/api/projects/{pid}/doc", params={"path": "docs/x.md"},
              json={"text": "een", "base_version": None, "force": True})
    assert r.status_code == 200, r.text
    a.put(f"/api/chats/{chat}/deliverable", json={"title": "Doc", "path": "docs/x.md"})
    d = _chat(a, pid, chat)["deliverable"]
    assert not d["missing"] and d["changed"] is None
    a.put(f"/api/projects/{pid}/doc", params={"path": "docs/x.md"},
          json={"text": "twee", "base_version": None, "force": True})
    c = _chat(a, pid, chat)["deliverable"]["changed"]
    assert c["user"] and c["bot"] is None


def test_repo_files_are_not_followed(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    a.put(f"/api/chats/{chat}/deliverable", json={"title": "Spec", "path": "repos/teambots/docs/x.md"})
    d = _chat(a, pid, chat)["deliverable"]
    assert d["repo"] == "teambots" and not d["missing"] and d["changed"] is None
