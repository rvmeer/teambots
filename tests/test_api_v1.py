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
        trigger = db.Message(chat_id=chat, author_user_id=ralf.id,
                             content="@dev Drie Key Vault-secrets zetten\nen meer")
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
    assert q["api_url"] == f"/api/v1/projects/{pid}/actions/q-{qid}" and (q["status"], q["outcome"]) == ("open", None)
    assert (q["from"], q["from_type"], q["bot"]) == ("Dev", "bot", "Dev")
    t = actions[f"turn-{tid}"]
    assert t["title"] == "@dev Drie Key Vault-secrets zetten" and t["waiting_on"] == "Dev"
    assert t["waiting_on_type"] == "bot" and (t["from"], t["from_type"]) == ("Ralf van Meer", "person")
    assert t["summary"] == "denkt na"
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
    assert koen.get(f"/api/v1/projects/{pid}/actions/q-{qid}").json()["outcome"] == "answered"
    assert f"q-{qid}" not in {a["id"] for a in koen.get(f"/api/v1/projects/{pid}/status").json()["open_actions"]}
    with Session(db.get_engine()) as s:
        appr = s.get(db.Approval, aid)
        appr.status = "allow_once"
        s.add(appr)
        s.commit()
    assert ralf.get(f"/api/v1/projects/{pid}/approvals/apr-{aid}").json()["outcome"] == "allow_once"
    assert ralf.get("/api/v1/me/approvals").json()["approvals"] == []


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
    assert koen.get(f"/api/v1/projects/{pid}/actions/q-{qid}").json()["outcome"] == "expired"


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
    assert first["title"] == first["summary"] == "@koen kijk je hiernaar?" and ISO.match(first["since"])
    assert first["url"] == f"/projects/{other['id']}/notifications/{first['id']}"
    bot_n = mine[1]
    assert bot_n["bot"] == "Dev" and (bot_n["from"], bot_n["from_type"]) == ("Dev", "bot")
    assert bot_n["waiting_on"] == "Koen van Wijk"

    (n,) = ralf.get("/api/v1/me/notifications").json()["notifications"]
    assert n["type"] == "approval" and n["title"] == "Dev wil scm_push uitvoeren" and n["tool"] == "scm_push"
    (a,) = ralf.get("/api/v1/me/approvals").json()["approvals"]
    assert a["id"] == f"apr-{aid}" and a["project"] == "Teambots" and a["bot"] == "Dev"
    assert koen.get("/api/v1/me/approvals").json()["approvals"] == []  # only who addressed the bot decides

    koen.post(f"/api/chats/{chat}/read")
    unread = koen.get("/api/v1/me/notifications").json()["notifications"]
    assert [n["project"] for n in unread] == ["Ander"]
    every = koen.get("/api/v1/me/notifications?include_read=true").json()["notifications"]
    assert {(n["status"], n["outcome"]) for n in every} == {("open", None), ("closed", "read")}

    # someone else's notification does not exist for you
    assert koen.get(f"/api/v1/projects/{pid}/notifications/{n['id']}").status_code == 404
    assert ralf.get(f"/api/v1/projects/{pid}/notifications/{n['id']}").json()["type"] == "approval"
    projects = koen.get("/api/v1/projects").json()["projects"]
    assert [p["project"] for p in projects] == ["Ander", "Teambots"]  # by name, like /api/projects
    assert projects[1] == {"id": f"p-{pid}", "project": "Teambots", "project_id": pid, "since": projects[1]["since"],
                           "url": f"/projects/{pid}", "api_url": f"/api/v1/projects/{pid}/status"}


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


def test_the_routes_are_in_the_main_app_behind_the_login(client):
    for url in ("/api/v1/projects", "/api/v1/projects/1/status", "/api/v1/me/notifications", "/api/v1/me/approvals",
                "/api/v1/projects/1/actions/q-1", "/api/v1/projects/1/approvals/apr-1",
                "/api/v1/projects/1/notifications/n-1"):
        r = client.get(url)
        assert r.status_code == 401 and r.json() == {"detail": "Niet ingelogd"}, url  # same as the rest of the app
    r = client.get("/projects/1/actions/q-1", follow_redirects=False)  # the web page: through the login
    assert r.status_code == 302 and r.headers["location"].startswith("/auth/login?next=")
    client.cookies.set("tb_session", "verzonnen")
    assert client.get("/api/v1/me/approvals").status_code == 401


def test_every_endpoint_gives_items_in_the_same_shape(login):
    from app.api.v1 import ITEM_FIELDS
    ralf, koen, pid, chat = _project(login)
    bot = make_bot(ralf, pid, "Dev")
    qid, tid, aid = _seed(pid, chat, bot["id"])
    lists = [ralf.get(f"/api/v1/projects/{pid}/status").json(), ralf.get("/api/v1/me/notifications").json(),
             ralf.get("/api/v1/me/approvals").json(), koen.get("/api/v1/me/notifications").json()]
    for body in lists + [ralf.get("/api/v1/projects").json()]:
        assert ISO.match(body["generated_at"])
    items = [i for body in lists for key in ("open_actions", "pending_approvals", "notifications", "approvals")
             for i in body.get(key, [])]
    items += [ralf.get(f"/api/v1/projects/{pid}/{kind}/{i}").json()
              for kind, i in (("actions", f"q-{qid}"), ("actions", f"turn-{tid}"), ("approvals", f"apr-{aid}"))]
    assert {i["type"] for i in items} == {"question", "bot_task", "approval", "mention"}
    for i in items:
        assert tuple(i) == ITEM_FIELDS, i
        assert ISO.match(i["since"]) and i["status"] in ("open", "closed")
        assert i["url"].startswith(f"/projects/{pid}/") and i["api_url"] == "/api/v1" + i["url"]
        assert i["url"].endswith("/" + i["id"])
        assert ralf.get(i["url"], follow_redirects=False).status_code in (302, 404)  # 404: someone else's notification
    status = ralf.get(f"/api/v1/projects/{pid}/status").json()
    assert (status["project"], status["project_id"], status["url"]) == ("Teambots", pid, f"/projects/{pid}")
    r = koen.get(f"/projects/{pid}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == f"/?project={pid}"


def test_one_summary_for_tool_calls():
    from app import tools
    assert tools.summary({"description": "lijst", "command": "ls -la"}) == "ls -la"  # command before the first value
    assert tools.summary({"branch": "feature/x", "repo": "teambots"}) == "feature/x"
    assert tools.summary({"items": [1, 2]}) == "[1, 2]" and tools.summary({}) == ""
    assert tools.summary({"command": "x" * 300}) == "x" * 117 + "..."
    assert len(tools.summary({"command": "x" * 300}, 200)) == 200


def test_time_helpers():
    from datetime import datetime, timezone, timedelta
    t = datetime(2026, 11, 25, 13, 0, 0, 123, tzinfo=timezone(timedelta(hours=1)))
    assert db.iso_z(t) == "2026-11-25T12:00:00Z" and db.iso_z(t.replace(tzinfo=None)) == "2026-11-25T13:00:00Z"
    assert db.naive_utc(t) == datetime(2026, 11, 25, 12, 0, 0, 123) and db.iso_z(None) is None


def test_search_finds_empty_chat_titles_before_messages_and_limits_combined_hits(login):
    ralf, koen, pid, chat = _project(login)
    with Session(db.get_engine()) as s:
        title = db.Chat(project_id=pid, name="Releaseplanning")
        s.add(title)
        s.add(db.Message(chat_id=chat, content="De releaseplanning staat klaar"))
        s.commit()
        title_id = title.id

    url = f"/api/v1/projects/{pid}/search"
    response = koen.get(url, params={"q": "  RELEASEPLAN  "})
    assert response.status_code == 200
    title_hit, message_hit = response.json()["hits"]
    assert title_hit == {"chat_id": title_id, "chat": "Releaseplanning", "message_id": None,
                         "time": None, "author": "", "snippet": "Releaseplanning"}
    assert message_hit["chat_id"] == chat and message_hit["message_id"] is not None
    assert "releaseplanning" in message_hit["snippet"]
    assert koen.get(url, params={"q": "releaseplan", "limit": 1}).json()["hits"] == [title_hit]
    assert koen.get(url, params={"q": "releaseplan", "chat_id": title_id}).json()["hits"] == [title_hit]


def test_search_title_matches_respect_project_access_archiving_and_deletion(login):
    ralf, koen, pid, _ = _project(login)
    other = ralf.post("/api/projects", json={"name": "Ander"}).json()["id"]
    with Session(db.get_engine()) as s:
        archived = db.Chat(project_id=pid, name="Planning archief", archived_at=db.now())
        s.add_all([archived, db.Chat(project_id=pid, name="Planning verwijderd", deleted_at=db.now()),
                   db.Chat(project_id=other, name="Planning elders")])
        s.commit()
        archived_id = archived.id

    url = f"/api/v1/projects/{pid}/search"
    assert koen.get(url, params={"q": "planning"}).json()["hits"] == []
    hits = koen.get(url, params={"q": "planning", "include_archived": True}).json()["hits"]
    assert [h["chat_id"] for h in hits] == [archived_id]
    assert koen.get(f"/api/v1/projects/{other}/search", params={"q": "planning"}).status_code == 404
    assert login("outsider@ict.nl").get(url, params={"q": "planning"}).status_code == 404


def test_search_treats_wildcards_in_titles_and_messages_as_literal_text(login):
    ralf, _, pid, chat = _project(login)
    with Session(db.get_engine()) as s:
        title = db.Chat(project_id=pid, name="Release 100%_\\klaar")
        s.add_all([title, db.Chat(project_id=pid, name="Release 100 procent klaar"),
                   db.Message(chat_id=chat, content="100%_\\klaar"),
                   db.Message(chat_id=chat, content="100 procent klaar")])
        s.commit()
        title_id = title.id

    for query in ("%", "_", "\\"):
        hits = ralf.get(f"/api/v1/projects/{pid}/search", params={"q": query}).json()["hits"]
        assert [h["chat_id"] for h in hits] == [title_id, chat]
        assert hits[0]["message_id"] is None and hits[1]["message_id"] is not None


def test_agents_find_the_api_without_being_told(client):
    from app.api import discovery
    from app.api.v1 import ITEM_FIELDS
    spec = client.get("/api/v1/openapi.json")
    assert spec.status_code == 200  # public: it describes the API, not anyone's data
    doc = spec.json()
    assert doc["openapi"].startswith("3.") and doc["security"] == [{"session": []}]
    assert doc["components"]["securitySchemes"]["session"] == {
        "type": "apiKey", "in": "cookie", "name": "tb_session", "description": doc["components"]["securitySchemes"]
        ["session"]["description"]}
    paths = doc["paths"]
    assert set(paths) == {"/api/v1/projects", "/api/v1/projects/{project_id}/status", "/api/v1/me/notifications",
                          "/api/v1/me/approvals", "/api/v1/projects/{project_id}/actions/{action_id}",
                          "/api/v1/projects/{project_id}/approvals/{approval_id}",
                          "/api/v1/projects/{project_id}/notifications/{notification_id}",
                          "/api/v1/projects/{project_id}/chats", "/api/v1/projects/{project_id}/chats/{chat_id}/messages",
                          "/api/v1/projects/{project_id}/chats/{chat_id}/info",
                          "/api/v1/projects/{project_id}/search", "/api/v1/me/open-items",
                          "/api/v1/projects/{project_id}/tasks", "/api/v1/projects/{project_id}/pull-requests"}
    assert all(set(ops) == {"get"} for ops in paths.values())  # read-only
    assert tuple(doc["components"]["schemas"]["Item"]["properties"]) == ITEM_FIELDS
    assert paths["/api/v1/me/approvals"]["get"]["responses"]["401"]

    llms = client.get("/llms.txt")
    assert llms.status_code == 200 and llms.headers["content-type"].startswith("text/markdown")
    assert llms.text.startswith("# TeamBots\n\n> ") and "/api/v1/openapi.json" in llms.text
    robots = client.get("/robots.txt").text
    assert "Allow: /llms.txt" in robots and "Allow: /api/v1/openapi.json" in robots and "Disallow: /" in robots
    cat = client.get("/.well-known/api-catalog")
    assert cat.headers["content-type"].startswith("application/linkset+json")
    (entry,) = cat.json()["linkset"]
    assert entry["anchor"] == "http://testserver/api/v1"
    assert entry["service-desc"][0]["href"] == "http://testserver/api/v1/openapi.json"

    for path in ("/", "/api/v1/projects", "/api/v1/openapi.json"):  # also on a 401, so an agent learns where to look
        assert client.get(path).headers["link"] == discovery.LINK
    assert 'rel="service-desc"' in discovery.LINK and 'rel="api-catalog"' in discovery.LINK
    assert "link" not in client.get("/api/me").headers and "link" not in client.get("/healthz").headers
    head = client.get("/").text
    assert '<link rel="service-desc" href="/api/v1/openapi.json"' in head and 'href="/llms.txt"' in head


def test_swagger_ui_for_the_read_only_api_is_off_by_default(client, monkeypatch):
    from fastapi.testclient import TestClient
    from app import config
    from app.main import create_app
    assert not config.ENABLE_DOCS  # TB_ENABLE_DOCS is not set in the tests: the default
    assert client.get("/api/v1/docs").status_code == 404
    assert client.get("/api/v1/openapi.json").status_code == 200  # agents keep the spec
    assert "/api/v1/docs" not in client.get("/llms.txt").text
    for path in ("/docs", "/redoc", "/openapi.json"):  # never the docs of the whole app
        assert client.get(path).status_code in (404, 405), path

    monkeypatch.setattr(config, "ENABLE_DOCS", True)  # TB_ENABLE_DOCS=1
    with TestClient(create_app()) as on:
        page = on.get("/api/v1/docs")
        assert page.status_code == 200 and "swagger-ui" in page.text and "/api/v1/openapi.json" in page.text
        assert "/api/v1/docs" in on.get("/llms.txt").text
        assert on.get("/docs").status_code in (404, 405)
