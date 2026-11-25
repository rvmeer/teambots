"""The read-only JSON API for assistants (app/api/v1.py)."""
import re
from datetime import timedelta

from sqlmodel import Session

from app import agent, db
from tests.helpers import agent_env, make_bot, wait_for  # noqa: F401

ISO = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


def _project(login):
    ralf, koen = login("ralf@ict.nl", "Ralf van Meer"), login("koen@ict.nl", "Koen van Wijk")
    p = ralf.post("/api/projects", json={"name": "Teambots"}).json()
    code = ralf.post(f"/api/projects/{p['id']}/invites").json()["code"]
    koen.post(f"/api/invites/{code}/accept")
    return ralf, koen, p["id"], p["chats"][0]["id"]


def _user(session, email):
    from sqlmodel import select
    return session.exec(select(db.User).where(db.User.email == email)).one()


def _seed(pid, chat, bot_id):
    """A bot asked Koen something, a bot turn is running, and an approval waits for Ralf."""
    with Session(db.get_engine()) as s:
        ralf, koen = _user(s, "ralf@ict.nl"), _user(s, "koen@ict.nl")
        ask = db.Message(chat_id=chat, author_bot_id=bot_id, content="@koen welke branch moet ik gebruiken?")
        trigger = db.Message(chat_id=chat, author_user_id=ralf.id, content="@dev Drie Key Vault-secrets zetten\nen meer")
        card = db.Message(chat_id=chat, author_bot_id=bot_id, kind="approval", content="Dev wil scm_push uitvoeren")
        s.add_all([ask, trigger, card])
        s.commit()
        q = db.Question(chat_id=chat, bot_id=bot_id, user_id=koen.id, requester_id=ralf.id, message_id=ask.id)
        turn = db.Turn(bot_id=bot_id, chat_id=chat, requested_by=ralf.id, status="running",
                       trigger_message_id=trigger.id, progress={"activity": "denkt na"})
        s.add_all([q, turn])
        s.commit()
        appr = db.Approval(turn_id=turn.id, message_id=card.id, tool="scm_push",
                           args={"branch": "feature/approval-badge"})
        s.add(appr)
        s.add(db.Mention(user_id=ralf.id, chat_id=chat, message_id=card.id))
        s.add(db.Mention(user_id=koen.id, chat_id=chat, message_id=ask.id))
        s.commit()
        return q.id, turn.id, appr.id


def test_status_lists_open_actions_and_approvals_with_stable_ids(login):
    ralf, koen, pid, chat = _project(login)
    bot = make_bot(ralf, pid, "Dev")
    qid, tid, aid = _seed(pid, chat, bot["id"])

    body = koen.get(f"/api/v1/projects/{pid}/status").json()
    assert body["project"] == "Teambots" and body["project_id"] == pid
    actions = {a["id"]: a for a in body["open_actions"]}
    assert set(actions) == {f"q-{qid}", f"turn-{tid}"}
    q = actions[f"q-{qid}"]
    assert q["title"] == "@koen welke branch moet ik gebruiken?"
    assert (q["waiting_on"], q["waiting_on_type"], q["waiting_on_handle"]) == ("Koen van Wijk", "person", "koen")
    assert q["channel"] == "Algemeen" or q["channel"]  # the project's first chat
    assert ISO.match(q["since"]) and q["url"] == f"/projects/{pid}/actions/q-{qid}"
    assert q["api_url"] == f"/api/v1/projects/{pid}/actions/q-{qid}" and q["status"] == "open"
    t = actions[f"turn-{tid}"]
    assert t["title"] == "@dev Drie Key Vault-secrets zetten" and t["waiting_on"] == "Dev"
    assert t["waiting_on_type"] == "bot" and t["requested_by"] == "Ralf van Meer"
    (a,) = body["pending_approvals"]
    assert a["id"] == f"apr-{aid}" and a["waiting_on"] == "Ralf van Meer" and a["tool"] == "scm_push"
    assert a["summary"] == "feature/approval-badge" and a["url"] == f"/projects/{pid}/approvals/apr-{aid}"


def test_ids_stay_the_same_when_the_text_changes_and_items_stay_reachable_when_closed(login):
    ralf, koen, pid, chat = _project(login)
    bot = make_bot(ralf, pid, "Dev")
    qid, tid, aid = _seed(pid, chat, bot["id"])
    with Session(db.get_engine()) as s:
        q = s.get(db.Question, qid)
        msg = s.get(db.Message, q.message_id)
        msg.content = "@koen andere tekst"
        s.add(msg)
        s.commit()
    body = koen.get(f"/api/v1/projects/{pid}/actions/q-{qid}").json()
    assert body["id"] == f"q-{qid}" and body["title"] == "@koen andere tekst"

    koen.post(f"/api/chats/{chat}/messages", json={"content": "feature/x"})  # answers the question
    assert koen.get(f"/api/v1/projects/{pid}/actions/q-{qid}").json()["status"] == "answered"
    assert f"q-{qid}" not in {a["id"] for a in koen.get(f"/api/v1/projects/{pid}/status").json()["open_actions"]}
    with Session(db.get_engine()) as s:
        appr = s.get(db.Approval, aid)
        appr.status = "allow_once"
        s.add(appr)
        s.commit()
    assert ralf.get(f"/api/v1/projects/{pid}/approvals/apr-{aid}").json()["status"] == "allow_once"
    assert ralf.get("/api/v1/me/approvals").json() == {"approvals": []}


def test_old_questions_are_not_open(login):
    ralf, koen, pid, chat = _project(login)
    bot = make_bot(ralf, pid, "Dev")
    qid, _, _ = _seed(pid, chat, bot["id"])
    with Session(db.get_engine()) as s:
        q = s.get(db.Question, qid)
        q.created_at = db.now() - timedelta(hours=agent.QUESTION_HOURS + 1)
        s.add(q)
        s.commit()
    assert f"q-{qid}" not in {a["id"] for a in koen.get(f"/api/v1/projects/{pid}/status").json()["open_actions"]}
    assert koen.get(f"/api/v1/projects/{pid}/actions/q-{qid}").json()["status"] == "expired"


def test_my_notifications_and_approvals_are_per_person_over_all_projects(login):
    ralf, koen, pid, chat = _project(login)
    bot = make_bot(ralf, pid, "Dev")
    qid, tid, aid = _seed(pid, chat, bot["id"])
    other = ralf.post("/api/projects", json={"name": "Ander"}).json()
    ralf.post(f"/api/chats/{other['chats'][0]['id']}/messages", json={"content": "@ralf notitie"})  # own: no mention
    code = ralf.post(f"/api/projects/{other['id']}/invites").json()["code"]
    koen.post(f"/api/invites/{code}/accept")
    ralf.post(f"/api/chats/{other['chats'][0]['id']}/messages", json={"content": "@koen kijk je hiernaar?"})

    mine = koen.get("/api/v1/me/notifications").json()["notifications"]
    assert {(n["project"], n["type"]) for n in mine} == {("Teambots", "mention"), ("Ander", "mention")}
    first = mine[0]  # newest first
    assert first["project"] == "Ander" and first["from"] == "Ralf van Meer" and first["bot"] is None
    assert first["summary"] == "@koen kijk je hiernaar?" and ISO.match(first["since"])
    assert first["url"] == f"/projects/{other['id']}/notifications/{first['id']}"
    bot_n = mine[1]
    assert bot_n["bot"] == "Dev" and bot_n["from"] == "Dev"

    (n,) = ralf.get("/api/v1/me/notifications").json()["notifications"]
    assert n["type"] == "approval" and n["summary"] == "Dev wil scm_push uitvoeren"
    (a,) = ralf.get("/api/v1/me/approvals").json()["approvals"]
    assert a["id"] == f"apr-{aid}" and a["project"] == "Teambots" and a["bot"] == "Dev"
    assert koen.get("/api/v1/me/approvals").json() == {"approvals": []}  # only who addressed the bot decides

    koen.post(f"/api/chats/{chat}/read")
    unread = koen.get("/api/v1/me/notifications").json()["notifications"]
    assert [n["project"] for n in unread] == ["Ander"]
    every = koen.get("/api/v1/me/notifications?include_read=true").json()["notifications"]
    assert {n["status"] for n in every} == {"read", "unread"}

    # someone else's notification does not exist for you
    assert koen.get(f"/api/v1/projects/{pid}/notifications/{n['id']}").status_code == 404
    assert ralf.get(f"/api/v1/projects/{pid}/notifications/{n['id']}").json()["type"] == "approval"
    projects = koen.get("/api/v1/projects").json()["projects"]
    assert [p["name"] for p in projects] == ["Teambots", "Ander"]


def test_access_and_read_only(login, client):
    ralf, koen, pid, chat = _project(login)
    bot = make_bot(ralf, pid, "Dev")
    qid, _, aid = _seed(pid, chat, bot["id"])
    assert client.get(f"/api/v1/projects/{pid}/status").status_code == 401
    assert client.get("/api/v1/me/notifications").status_code == 401
    outsider = login("x@ict.nl")
    assert outsider.get(f"/api/v1/projects/{pid}/status").status_code == 404
    assert outsider.get(f"/api/v1/projects/{pid}/actions/q-{qid}").status_code == 404
    other = outsider.post("/api/projects", json={"name": "Eigen"}).json()["id"]
    assert outsider.get(f"/api/v1/projects/{other}/actions/q-{qid}").status_code == 404  # wrong project
    assert outsider.get(f"/api/v1/projects/{other}/approvals/apr-{aid}").status_code == 404
    for bad in ("q-x", "zz-1", "1", "turn-"):
        assert koen.get(f"/api/v1/projects/{pid}/actions/{bad}").status_code == 404
    assert koen.post(f"/api/v1/projects/{pid}/status").status_code == 405
    assert koen.delete(f"/api/v1/projects/{pid}/actions/q-{qid}").status_code == 405


def test_archived_and_deleted_chats(login):
    ralf, koen, pid, chat = _project(login)
    bot = make_bot(ralf, pid, "Dev")
    qid, _, aid = _seed(pid, chat, bot["id"])
    ralf.post(f"/api/chats/{chat}/archive")
    body = koen.get(f"/api/v1/projects/{pid}/status").json()
    assert body["open_actions"] == [] and body["pending_approvals"] == []
    assert len(koen.get("/api/v1/me/notifications").json()["notifications"]) == 1  # still worth reading
    ralf.delete(f"/api/chats/{chat}")
    assert koen.get("/api/v1/me/notifications").json()["notifications"] == []
    assert koen.get(f"/api/v1/projects/{pid}/actions/q-{qid}").status_code == 404


def test_web_pages_open_the_chat_and_go_through_the_login(login, client):
    ralf, koen, pid, chat = _project(login)
    bot = make_bot(ralf, pid, "Dev")
    qid, _, aid = _seed(pid, chat, bot["id"])
    r = koen.get(f"/projects/{pid}/actions/q-{qid}", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].startswith(f"/?project={pid}&chat={chat}&message=")
    assert ralf.get(f"/projects/{pid}/approvals/apr-{aid}", follow_redirects=False).status_code == 302
    r = client.get(f"/projects/{pid}/actions/q-{qid}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == f"/auth/login?next=/projects/{pid}/actions/q-{qid}"
    assert login("x@ict.nl").get(f"/projects/{pid}/actions/q-{qid}", follow_redirects=False).status_code == 404


def test_a_real_bot_question_shows_up(login, agent_env):
    ralf, koen, pid, chat = _project(login)
    make_bot(ralf, pid, "Dev")
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@dev vraag het aan @koen"})  # the mock echoes it
    actions = wait_for(lambda: [a for a in koen.get(f"/api/v1/projects/{pid}/status").json()["open_actions"]
                                if a["type"] == "question"])
    assert actions[0]["waiting_on_handle"] == "koen" and actions[0]["bot"] == "Dev"
