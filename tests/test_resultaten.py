"""A chat's results (app/deliverables.py, plan docs/plans/chat-instellingen.md steps 2-4): several per chat, files or
links, the results page with its sandboxed content, and reading them through API v1."""
import asyncio

from sqlalchemy import create_engine, text
from sqlmodel import Session

from app import db, deliverables, tools
from app.sandbox import get_sandbox
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401


def _results(c, chat):
    return c.get(f"/api/chats/{chat}/deliverables").json()


def _write(pid, path, data: bytes):
    asyncio.run(get_sandbox().write_file(pid, path, data))


def test_several_results_files_and_links(login):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    r1 = b.post(f"/api/chats/{chat}/deliverables", json={"title": "Kosten", "path": "reports/kosten.md"})
    assert r1.status_code == 200, r1.text
    r2 = a.post(f"/api/chats/{chat}/deliverables", json={"title": "Dashboard", "kind": "url",
                                                          "url": "https://example.org/app", "brief": "de app"})
    assert r2.status_code == 200, r2.text and r2.json()["kind"] == "url"
    assert a.post(f"/api/chats/{chat}/deliverables", json={"title": "x", "kind": "url",
                                                            "url": "javascript:alert(1)"}).status_code == 400
    rows = _results(a, chat)
    assert [(r["title"], r["kind"], r["sort"]) for r in rows] == [("Kosten", "file", 0), ("Dashboard", "url", 1)]
    chat_row = next(x for x in a.get(f"/api/projects/{pid}/chats").json() if x["id"] == chat)
    assert chat_row["deliverable"]["title"] == "Kosten" and len(chat_row["deliverables"]) == 2
    # Same file again: changes that one instead of adding a second.
    a.post(f"/api/chats/{chat}/deliverables", json={"title": "Kosten Azure", "path": "/workspace/reports/kosten.md"})
    assert [r["title"] for r in _results(a, chat)] == ["Kosten Azure", "Dashboard"]
    rid = rows[1]["id"]
    assert a.put(f"/api/chats/{chat}/deliverables/{rid}", json={"title": "App", "kind": "url",
                                                                 "url": "https://example.org/v2", "sort": -1}).status_code == 200
    assert [r["title"] for r in _results(a, chat)] == ["App", "Kosten Azure"]
    # The old single-result API changes the first one.
    a.put(f"/api/chats/{chat}/deliverable", json={"title": "Eerste", "path": "reports/een.md"})
    assert [r["title"] for r in _results(a, chat)] == ["Eerste", "Kosten Azure"]
    assert a.delete(f"/api/chats/{chat}/deliverables/{rid}").status_code == 200
    assert [r["title"] for r in _results(a, chat)] == ["Kosten Azure"]
    assert a.delete(f"/api/chats/{chat}/deliverables/{rid}").status_code == 404
    assert login("c@ict.nl").get(f"/api/chats/{chat}/deliverables").status_code == 404
    notices = [m["content"] for m in messages(a, chat) if m["kind"] == "notice"]
    assert any("[Dashboard](https://example.org/app)" in n for n in notices)
    with Session(db.get_engine()) as s:
        p = deliverables.prompt(s, chat)
    assert p.startswith("## Results of this chat") and "/workspace/reports/kosten.md" in p and "[id " in p


def test_bot_adds_a_link_and_changes_a_result_by_id(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, auto_approve=True)
    first = a.post(f"/api/chats/{chat}/deliverables", json={"title": "Kosten", "path": "reports/kosten.md"}).json()
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "deliverable_set", title="App", kind="url", url="https://example.org")})
    assert "https://example.org" in wait_for(lambda: bot_texts(a, chat))[0]
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "deliverable_set", id=first["id"], title="Kosten per maand", path="reports/kosten.md")})
    wait_for(lambda: len(bot_texts(a, chat)) == 2)
    rows = _results(a, chat)
    assert [(r["title"], r["kind"]) for r in rows] == [("Kosten per maand", "file"), ("App", "url")]
    with Session(db.get_engine()) as s:
        d = s.get(db.ChatDeliverable, first["id"])
        assert d.set_by_bot is not None and d.updated_turn_id is not None


def test_content_runs_html_sandboxed_and_serves_text_images_and_drawio_png(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _write(pid, "reports/grafiek.html", b"<script src='https://cdn.jsdelivr.net/npm/chart.js'></script><h1>x</h1>")
    _write(pid, "reports/kosten.md", b"# Kosten\n")
    _write(pid, "diagrams/azure.png", b"\x89PNG\r\n\x1a\nfake")
    ids = {}
    for title, path in [("Grafiek", "reports/grafiek.html"), ("Kosten", "reports/kosten.md"),
                        ("Azure", "diagrams/azure.drawio"), ("Leeg", "reports/nog-niet.csv")]:
        ids[title] = a.post(f"/api/chats/{chat}/deliverables", json={"title": title, "path": path}).json()["id"]
    link = a.post(f"/api/chats/{chat}/deliverables", json={"title": "App", "kind": "url",
                                                            "url": "https://example.org"}).json()["id"]
    url = f"/api/chats/{chat}/deliverables/{{}}/content"
    r = a.get(url.format(ids["Grafiek"]))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    csp = r.headers["content-security-policy"]
    assert "sandbox allow-scripts" in csp and "allow-same-origin" not in csp and "script-src" not in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    r = a.get(url.format(ids["Kosten"]))
    assert r.text == "# Kosten\n" and r.headers["content-type"].startswith("text/plain")
    assert "sandbox" in r.headers["content-security-policy"]
    r = a.get(url.format(ids["Azure"]))
    assert r.headers["content-type"] == "image/png" and r.content.startswith(b"\x89PNG")
    assert a.get(url.format(ids["Leeg"])).status_code == 404
    assert a.get(url.format(link)).status_code == 400
    assert login("c@ict.nl").get(url.format(ids["Kosten"])).status_code == 404


def test_results_page_link_opens_the_app_there(client, login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    r = a.get(f"/p/{pid}/c/{chat}/resultaten", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == f"/?project={pid}&chat={chat}&view=results"


def test_v1_and_mcp_read_intent_notes_and_results(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    a.patch(f"/api/chats/{chat}", json={"intent": "Kosten bijhouden", "notes": "- PR 1 gemerged"})
    a.post(f"/api/chats/{chat}/deliverables", json={"title": "Kosten", "path": "reports/kosten.md", "brief": "per maand"})
    r = a.get(f"/api/v1/projects/{pid}/chats/{chat}/info")
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["intent"] == "Kosten bijhouden" and info["notes"] == "- PR 1 gemerged"
    assert info["results"][0]["title"] == "Kosten" and info["results"][0]["brief"] == "per maand"
    assert info["results_url"] == f"/p/{pid}/c/{chat}/resultaten"
    assert login("c@ict.nl").get(f"/api/v1/projects/{pid}/chats/{chat}/info").status_code == 404
    from app.mcp.tools import TOOLS
    assert TOOLS["chat_info"].scope == "read"


def test_old_database_with_one_result_per_chat_is_migrated(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/old.db"
    eng = create_engine(url)
    with eng.begin() as con:  # the table as main had it: chat_id unique, without the new columns
        con.execute(text("CREATE TABLE chatdeliverable (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, "
                         "chat_id INTEGER NOT NULL UNIQUE, title VARCHAR NOT NULL, path VARCHAR NOT NULL, "
                         "brief VARCHAR NOT NULL, set_by INTEGER NOT NULL, set_by_bot INTEGER, created_at DATETIME, "
                         "updated_at DATETIME)"))
        con.execute(text("CREATE INDEX ix_chatdeliverable_project_id ON chatdeliverable (project_id)"))
        con.execute(text("INSERT INTO chatdeliverable (id, project_id, chat_id, title, path, brief, set_by, created_at, updated_at) "
                         "VALUES (7, 1, 3, 'Kosten', 'reports/kosten.md', 'per maand', 1, '2026-11-30 10:00:00', '2026-11-30 10:00:00')"))
    monkeypatch.setattr(db, "_engine", None)
    db.configure(url)
    db.init_db()
    db.init_db()  # twice: nothing left to do
    with Session(db.get_engine()) as s:
        old = s.get(db.ChatDeliverable, 7)
        assert (old.chat_id, old.title, old.kind, old.brief, old.sort) == (3, "Kosten", "file", "per maand", 0)
        s.add(db.ChatDeliverable(project_id=1, chat_id=3, title="App", kind="url", url="https://x", set_by=1))
        s.commit()  # a second result in the same chat
        assert len(deliverables.list_(s, 3)) == 2


def test_tool_policy_unchanged():
    assert tools.approval_policy("deliverable_set", {}) == "default"


def test_process_result_comments_starts_only_chosen_bot_in_result_chat(login, agent_env):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    chosen = make_bot(a, pid, "Chosen")
    other = make_bot(a, pid, "Other")
    _write(pid, "reports/plan.md", b"# Plan")
    rid = a.post(f"/api/chats/{chat}/deliverables", json={"title": "Plan", "path": "reports/plan.md"}).json()["id"]
    url = f"/api/chats/{chat}/deliverables/{rid}/process-comments"
    r = b.post(url, json={"bot_id": chosen["id"], "content": "Verwerk: @other mist een grafiek; "
                         + tool("read_file", path="reports/plan.md")})
    assert r.status_code == 200, r.text
    assert r.json()["content"].startswith("@chosen Verwerk: @other")
    wait_for(lambda: bot_texts(a, chat))
    turns = a.get(f"/api/chats/{chat}/turns").json()
    assert len(turns) == 1 and turns[0]["bot_id"] == chosen["id"] != other["id"]
    assert turns[0]["requested_by"] == b.get("/api/me").json()["id"]
    assert b.post(url, json={"bot_id": chosen["id"], "content": " "}).status_code == 400
    assert login("c@ict.nl").post(url, json={"bot_id": chosen["id"], "content": "x"}).status_code == 404
    second_chat = a.post(f"/api/projects/{pid}/chats", json={"name": "ander"}).json()["id"]
    assert a.post(f"/api/chats/{second_chat}/deliverables/{rid}/process-comments",
                  json={"bot_id": chosen["id"], "content": "x"}).status_code == 404
    a.post(f"/api/chats/{chat}/archive")
    assert a.post(url, json={"bot_id": chosen["id"], "content": "x"}).status_code == 409


def test_process_result_comments_checks_repo_access_and_bot_scope(login, monkeypatch):
    from app import agent
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    rid = a.post(f"/api/chats/{chat}/deliverables", json={"title": "Plan", "path": "repos/app/plan.md"}).json()["id"]
    url = f"/api/chats/{chat}/deliverables/{rid}/process-comments"
    monkeypatch.setattr(agent, "start_turn", lambda *args: None)
    assert a.post(url, json={"bot_id": bot["id"], "content": "verwerk"}).status_code == 400
    with Session(db.get_engine()) as s:
        row = s.get(db.Bot, bot["id"])
        row.scm_enabled = True
        s.add(row)
        s.commit()
    assert a.post(url, json={"bot_id": bot["id"], "content": "verwerk via een PR"}).status_code == 200
    (b,), other_pid, _ = setup_project(login, "b@ict.nl")
    other = make_bot(b, other_pid)
    assert a.post(url, json={"bot_id": other["id"], "content": "x"}).status_code == 404
    with Session(db.get_engine()) as s:
        row = s.get(db.Bot, bot["id"])
        row.owner_user_id = b.get("/api/me").json()["id"]
        s.add(row)
        s.commit()
    assert a.post(url, json={"bot_id": bot["id"], "content": "x"}).status_code == 404
