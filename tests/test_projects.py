from app.api import admin as admin_api


def _new_project(c, name="P1"):
    r = c.post("/api/projects", json={"name": name, "description": "d"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _invite(c, pid):
    r = c.post(f"/api/projects/{pid}/invites")
    assert r.status_code == 200, r.text
    return r.json()


def test_create_project_makes_owner_and_general_chat(login):
    c = login("a@ict.nl")
    pid = _new_project(c)
    p = c.get(f"/api/projects/{pid}").json()
    assert p["role"] == "owner" and p["name"] == "P1"
    assert [x["id"] for x in c.get("/api/projects").json()] == [pid]
    members = c.get(f"/api/projects/{pid}/members").json()
    assert [(m["email"], m["role"]) for m in members] == [("a@ict.nl", "owner")]
    assert p["chats"][0]["name"] == "algemeen"


def test_non_member_gets_404(login):
    a, b = login("a@ict.nl"), login("b@ict.nl")
    pid = _new_project(a)
    assert b.get(f"/api/projects/{pid}").status_code == 404
    assert b.get(f"/api/projects/{pid}/members").status_code == 404
    assert b.get("/api/projects").json() == []


def test_member_can_edit_agents_md(login):
    a, b = login("a@ict.nl"), login("b@ict.nl")
    pid = _new_project(a)
    b.post(f"/api/invites/{_invite(a, pid)['code']}/accept")
    assert b.patch(f"/api/projects/{pid}", json={"agents_md": "# Regels"}).status_code == 200
    assert a.get(f"/api/projects/{pid}").json()["agents_md"] == "# Regels"


def test_invite_flow_and_revoke(login):
    a, b, c = login("a@ict.nl"), login("b@ict.nl"), login("c@ict.nl")
    pid = _new_project(a)
    inv = _invite(a, pid)
    assert inv["url"].endswith(f"/?invite={inv['code']}")
    assert b.post(f"/api/invites/{inv['code']}/accept").json()["project_id"] == pid
    assert b.get(f"/api/projects/{pid}").json()["role"] == "member"
    assert b.post(f"/api/projects/{pid}/invites").status_code == 403
    assert a.delete(f"/api/projects/{pid}/invites/{inv['id']}").status_code == 200
    assert c.post(f"/api/invites/{inv['code']}/accept").status_code == 404
    assert a.get(f"/api/projects/{pid}/invites").json() == []


def test_owner_can_remove_member_member_cannot(login):
    a, b = login("a@ict.nl"), login("b@ict.nl")
    pid = _new_project(a)
    b.post(f"/api/invites/{_invite(a, pid)['code']}/accept")
    ids = {m["email"]: m["user_id"] for m in a.get(f"/api/projects/{pid}/members").json()}
    assert b.delete(f"/api/projects/{pid}/members/{ids['a@ict.nl']}").status_code == 403
    assert a.delete(f"/api/projects/{pid}/members/{ids['a@ict.nl']}").status_code == 400
    assert a.delete(f"/api/projects/{pid}/members/{ids['b@ict.nl']}").status_code == 200
    assert b.get(f"/api/projects/{pid}").status_code == 404


def test_transfer_ownership(login):
    a, b = login("a@ict.nl"), login("b@ict.nl")
    pid = _new_project(a)
    b.post(f"/api/invites/{_invite(a, pid)['code']}/accept")
    bid = b.get("/api/me").json()["id"]
    assert a.post(f"/api/projects/{pid}/transfer", json={"user_id": bid}).status_code == 200
    assert b.get(f"/api/projects/{pid}").json()["role"] == "owner"
    assert a.get(f"/api/projects/{pid}").json()["role"] == "member"


def test_admin_list_has_no_content_fields(login):
    a, adm = login("a@ict.nl"), login("admin@ict.nl")
    pid = _new_project(a)
    assert a.get("/api/admin/projects").status_code == 403
    rows = adm.get("/api/admin/projects").json()
    assert rows == [{"id": pid, "name": "P1", "owner_email": "a@ict.nl", "member_count": 1, "archived": False, "memory_gb": 2}]


def test_archived_project_404_for_members_and_events_and_invites(login, monkeypatch):
    stopped = []
    monkeypatch.setattr(admin_api, "on_archive", [stopped.append])
    a, b, adm = login("a@ict.nl"), login("b@ict.nl"), login("admin@ict.nl")
    pid = _new_project(a)
    inv = _invite(a, pid)
    assert adm.post(f"/api/admin/projects/{pid}/archive").status_code == 200
    assert stopped == [pid]
    assert a.get(f"/api/projects/{pid}").status_code == 404
    assert a.get(f"/api/projects/{pid}/events").status_code == 404
    assert b.post(f"/api/invites/{inv['code']}/accept").status_code == 404
    assert a.get("/api/projects").json() == []
    assert adm.get("/api/admin/projects").json()[0]["archived"] is True


def test_restore_makes_project_visible(login, monkeypatch):
    monkeypatch.setattr(admin_api, "on_archive", [])
    a, adm = login("a@ict.nl"), login("admin@ict.nl")
    pid = _new_project(a)
    adm.post(f"/api/admin/projects/{pid}/archive")
    assert adm.post(f"/api/admin/projects/{pid}/restore").status_code == 200
    assert a.get(f"/api/projects/{pid}").status_code == 200


def test_admin_without_membership_cannot_read_project(login):
    a, adm = login("a@ict.nl"), login("admin@ict.nl")
    pid = _new_project(a)
    assert adm.get(f"/api/projects/{pid}").status_code == 404


def test_open_event_streams_do_not_use_up_database_connections(login):
    """Every open browser tab keeps an event stream; that may not hold a database connection."""
    import threading
    a = login("a@ict.nl")
    pid = _new_project(a)
    stop, ready = threading.Event(), []

    def listen():
        with a.stream("GET", f"/api/projects/{pid}/events") as r:
            next(r.iter_lines())
            ready.append(1)
            stop.wait(20)
    threads = [threading.Thread(target=listen, daemon=True) for _ in range(20)]
    for t in threads:
        t.start()
    import time
    end = time.monotonic() + 15
    while len(ready) < 20 and time.monotonic() < end:
        time.sleep(0.05)
    started = time.monotonic()
    assert a.get("/api/me").status_code == 200
    assert time.monotonic() - started < 5
    stop.set()


def test_idle_event_stream_sends_heartbeats(login, monkeypatch):
    """Azure drops an idle TCP connection after about four minutes without telling the browser: keep it busy."""
    from app import events
    monkeypatch.setattr(events, "HEARTBEAT_SECONDS", 0.2)
    a = login("a@ict.nl")
    pid = _new_project(a)
    with a.stream("GET", f"/api/projects/{pid}/events") as r:
        lines = r.iter_lines()
        assert next(lines) == ": connected"
        assert next(l for l in lines if l) == ": ping"
