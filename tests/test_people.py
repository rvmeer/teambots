import sqlite3

from sqlalchemy import inspect

from app import db
from tests import mock_llm
from tests.helpers import agent_env, bot_texts, make_bot, wait_for  # noqa: F401


def _project(login, *people):
    """people: (email, name); the first is the owner, the others join through an invite."""
    clients = [login(e, n) for e, n in people]
    p = clients[0].post("/api/projects", json={"name": "P"}).json()
    code = clients[0].post(f"/api/projects/{p['id']}/invites").json()["code"]
    for c in clients[1:]:
        c.post(f"/api/invites/{code}/accept")
    return clients, p["id"], p["chats"][0]["id"]


def _members(c, pid):
    return {m["email"]: m for m in c.get(f"/api/projects/{pid}/members").json()}


def test_members_get_a_handle_from_their_first_name(login):
    (a, b, c), pid, _ = _project(login, ("ralf@ict.nl", "Ralf van Meer"), ("koen@ict.nl", "Koen van Wijk"),
                                 ("r2@ict.nl", "Ralf de Vries"))
    m = _members(a, pid)
    assert m["ralf@ict.nl"]["handle"] == "ralf" and m["koen@ict.nl"]["handle"] == "koen"
    assert m["r2@ict.nl"]["handle"] == "ralf-de-vries"  # first name taken: full name
    assert m["ralf@ict.nl"]["description"] == ""


def test_handle_avoids_bots_and_bots_avoid_people(login):
    (a,), pid, _ = _project(login, ("ralf@ict.nl", "Ralf van Meer"))
    make_bot(a, pid, "Koen")
    code = a.post(f"/api/projects/{pid}/invites").json()["code"]
    login("koen@ict.nl", "Koen van Wijk").post(f"/api/invites/{code}/accept")
    assert _members(a, pid)["koen@ict.nl"]["handle"] == "koen-van-wijk"
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Ralf", "model": "gpt-4o"})
    assert r.status_code == 409 and "@ralf" in r.json()["detail"]


def test_who_may_edit_a_role(login):
    (owner, koen, lisa), pid, _ = _project(login, ("ralf@ict.nl", "Ralf"), ("koen@ict.nl", "Koen"),
                                           ("lisa@ict.nl", "Lisa"))
    ids = {e: m["user_id"] for e, m in _members(owner, pid).items()}
    url = f"/api/projects/{pid}/members/{{}}"
    assert koen.patch(url.format(ids["koen@ict.nl"]), json={"description": "Architect"}).status_code == 200
    assert owner.patch(url.format(ids["lisa@ict.nl"]), json={"description": "Tester"}).status_code == 200
    assert koen.patch(url.format(ids["lisa@ict.nl"]), json={"description": "x"}).status_code == 403
    assert koen.patch(url.format(ids["koen@ict.nl"]), json={"description": "x" * 2001}).status_code == 400
    m = _members(lisa, pid)
    assert m["koen@ict.nl"]["description"] == "Architect" and m["lisa@ict.nl"]["description"] == "Tester"
    assert login("x@ict.nl").patch(url.format(ids["koen@ict.nl"]), json={"description": "x"}).status_code == 404


def test_bots_know_the_team_and_who_asks(login, agent_env):
    (owner, koen), pid, chat = _project(login, ("ralf@ict.nl", "Ralf van Meer"), ("koen@ict.nl", "Koen van Wijk"))
    ids = {e: m["user_id"] for e, m in _members(owner, pid).items()}
    owner.patch(f"/api/projects/{pid}/members/{ids['koen@ict.nl']}", json={"description": "Productowner, wil korte samenvattingen"})
    make_bot(owner, pid)
    koen.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})
    wait_for(lambda: bot_texts(koen, chat))
    system = mock_llm.SEEN["requests"][-1]["messages"][0]["content"]
    assert "Ralf van Meer (@ralf)" in system and "Koen van Wijk (@koen): Productowner, wil korte samenvattingen" in system
    assert "addressed by Koen van Wijk (@koen)" in system


def test_mentioning_a_person_starts_no_bot(login, agent_env):
    (owner, koen), pid, chat = _project(login, ("ralf@ict.nl", "Ralf"), ("koen@ict.nl", "Koen"))
    make_bot(owner, pid)
    owner.post(f"/api/chats/{chat}/messages", json={"content": "@koen kijk jij even?"})
    import time
    time.sleep(0.5)
    assert owner.get(f"/api/chats/{chat}/turns").json() == []


def test_old_database_gets_the_new_membership_columns(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE membership (id INTEGER PRIMARY KEY, project_id INTEGER, user_id INTEGER, "
                "role VARCHAR, removed_at DATETIME)")
    con.execute("INSERT INTO membership (project_id, user_id, role) VALUES (1, 1, 'owner')")
    con.commit()
    con.close()
    old = db._engine
    try:
        db.configure(f"sqlite:///{path}")
        db.init_db()
        cols = {c["name"] for c in inspect(db.get_engine()).get_columns("membership")}
        assert {"handle", "description"} <= cols
        with db.Session(db.get_engine()) as s:
            m = s.get(db.Membership, 1)
            assert (m.handle, m.description) == ("", "")
    finally:
        db._engine = old


def _turns(c, chat):
    return sorted(c.get(f"/api/chats/{chat}/turns").json(), key=lambda t: t["id"])


def test_answer_to_a_bots_question_goes_back_to_that_bot(login, agent_env):
    (ralf, koen), pid, chat = _project(login, ("ralf@ict.nl", "Ralf"), ("koen@ict.nl", "Koen"))
    make_bot(ralf, pid)
    ralf_id, koen_id = ralf.get("/api/me").json()["id"], koen.get("/api/me").json()["id"]
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@dev vraag @koen welke branch we gebruiken"})
    wait_for(lambda: len(bot_texts(ralf, chat)) == 1)  # the mock echoes, so the bot's reply asks @koen
    koen.post(f"/api/chats/{chat}/messages", json={"content": "main"})
    wait_for(lambda: len(bot_texts(ralf, chat)) == 2)
    turns = _turns(ralf, chat)
    assert len(turns) == 2
    assert turns[0]["requested_by"] == ralf_id and turns[0]["task_by"] is None
    # Koen answered, so Koen acts now (approvals, DevOps token); the task is still Ralf's.
    assert turns[1]["requested_by"] == koen_id and turns[1]["task_by"] == ralf_id
    system = mock_llm.SEEN["requests"][-1]["messages"][0]["content"]
    assert "You were addressed by Ralf (@ralf)" in system
    assert "Koen (@koen) answered your question" in system and "task Ralf (@ralf) gave you" in system
    assert "DevOps and git run on their account" in system
    koen.post(f"/api/chats/{chat}/messages", json={"content": "en nog iets"})  # the question is answered now
    import time
    time.sleep(0.5)
    assert len(_turns(ralf, chat)) == 2


def test_naming_the_bot_closes_its_open_question(login, agent_env):
    (ralf, koen), pid, chat = _project(login, ("ralf@ict.nl", "Ralf"), ("koen@ict.nl", "Koen"))
    make_bot(ralf, pid)
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@dev vraag @koen iets"})
    wait_for(lambda: len(bot_texts(ralf, chat)) == 1)  # an open question from Ralf's task to Koen
    koen.post(f"/api/chats/{chat}/messages", json={"content": "@dev zeg hallo"})  # Koen's own task
    wait_for(lambda: len(bot_texts(ralf, chat)) == 2)
    koen.post(f"/api/chats/{chat}/messages", json={"content": "dank je"})  # no @: the old question is closed
    import time
    time.sleep(0.5)
    turns = _turns(ralf, chat)
    assert len(turns) == 2 and all(t["task_by"] is None for t in turns)


def test_only_the_asked_person_reopens_the_bot(login, agent_env):
    (ralf, koen, lisa), pid, chat = _project(login, ("ralf@ict.nl", "Ralf"), ("koen@ict.nl", "Koen"),
                                             ("lisa@ict.nl", "Lisa"))
    make_bot(ralf, pid)
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@dev vraag @koen iets"})
    wait_for(lambda: len(bot_texts(ralf, chat)) == 1)
    lisa.post(f"/api/chats/{chat}/messages", json={"content": "ik weet het ook niet"})
    import time
    time.sleep(0.5)
    assert len(_turns(ralf, chat)) == 1


def test_bots_are_told_they_can_ask_people(login, agent_env):
    (ralf,), pid, chat = _project(login, ("ralf@ict.nl", "Ralf"))
    make_bot(ralf, pid)
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})
    wait_for(lambda: bot_texts(ralf, chat))
    system = mock_llm.SEEN["requests"][-1]["messages"][0]["content"]
    assert "comes back to you" in system


def test_an_answer_goes_only_to_the_bot_that_asked_last(login, agent_env):
    import time
    (ralf,), pid, chat = _project(login, ("ralf@ict.nl", "Ralf"))
    make_bot(ralf, pid)
    make_bot(ralf, pid, name="Ops")
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@dev vraag @ralf iets"})
    wait_for(lambda: len(bot_texts(ralf, chat)) == 1)
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@ops vraag @ralf ook iets"})
    wait_for(lambda: len(bot_texts(ralf, chat)) == 2)
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "antwoord"})
    wait_for(lambda: len(_turns(ralf, chat)) == 3)
    time.sleep(0.5)
    turns = _turns(ralf, chat)
    assert len(turns) == 3 and turns[2]["bot_id"] == turns[1]["bot_id"]  # only ops, which asked last
    wait_for(lambda: len(bot_texts(ralf, chat)) == 3)
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "en verder"})  # dev's older question is closed
    time.sleep(0.5)
    assert len(_turns(ralf, chat)) == 3


def test_a_message_to_a_person_is_no_answer_to_a_bot(login, agent_env):
    import time
    (ralf, koen), pid, chat = _project(login, ("ralf@ict.nl", "Ralf"), ("koen@ict.nl", "Koen"))
    make_bot(ralf, pid)
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@dev vraag @ralf iets"})
    wait_for(lambda: len(bot_texts(ralf, chat)) == 1)
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@koen wat vind jij van de architectuur?"})
    time.sleep(0.5)
    assert len(_turns(ralf, chat)) == 1  # addressed to Koen, the bot does not start
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "antwoord"})  # the question is still open
    wait_for(lambda: len(_turns(ralf, chat)) == 2)
