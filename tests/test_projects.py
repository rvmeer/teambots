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
    assert a.delete(f"/api/projects/{pid}/members/{ids['a@ict.nl']}").status_code == 409  # the last owner stays
    assert a.delete(f"/api/projects/{pid}/members/{ids['b@ict.nl']}").status_code == 200
    assert b.get(f"/api/projects/{pid}").status_code == 404


def _two_members(login):
    a, b = login("a@ict.nl"), login("b@ict.nl")
    pid = _new_project(a)
    b.post(f"/api/invites/{_invite(a, pid)['code']}/accept")
    ids = {m["email"]: m["user_id"] for m in a.get(f"/api/projects/{pid}/members").json()}
    return a, b, pid, ids


def _owner(c, pid, uid, owner, admin=False):
    return c.put(f"/api/{'admin/' if admin else ''}projects/{pid}/members/{uid}/owner", json={"owner": owner})


def test_two_owners_both_manage(login):
    a, b, pid, ids = _two_members(login)
    r = _owner(a, pid, ids["b@ict.nl"], True)
    assert r.status_code == 200 and r.json()["role"] == "owner"
    assert a.get(f"/api/projects/{pid}").json()["role"] == "owner"  # a stays owner too
    assert b.get(f"/api/projects/{pid}").json()["role"] == "owner"
    assert [p["role"] for p in b.get("/api/projects").json()] == ["owner"]
    assert b.post(f"/api/projects/{pid}/invites").status_code == 200
    assert b.patch(f"/api/projects/{pid}", json={"max_parallel_coding": 2}).status_code == 200
    roles = {m["email"]: m["role"] for m in b.get(f"/api/projects/{pid}/members").json()}
    assert roles == {"a@ict.nl": "owner", "b@ict.nl": "owner"}


def test_owner_demotes_and_removes_another_owner(login):
    a, b, pid, ids = _two_members(login)
    _owner(a, pid, ids["b@ict.nl"], True)
    assert _owner(b, pid, ids["a@ict.nl"], False).status_code == 200
    assert a.get(f"/api/projects/{pid}").json()["role"] == "member"
    _owner(b, pid, ids["a@ict.nl"], True)
    assert b.delete(f"/api/projects/{pid}/members/{ids['a@ict.nl']}").status_code == 200
    assert a.get(f"/api/projects/{pid}").status_code == 404



def test_removed_owner_comes_back_as_member(login):
    a, b, pid, ids = _two_members(login)
    _owner(a, pid, ids["b@ict.nl"], True)
    assert a.delete(f"/api/projects/{pid}/members/{ids['b@ict.nl']}").status_code == 200
    b.post(f"/api/invites/{_invite(a, pid)['code']}/accept")
    assert b.get(f"/api/projects/{pid}").json()["role"] == "member"

def test_last_owner_cannot_be_demoted_removed_or_leave(login):
    a, b, pid, ids = _two_members(login)
    assert _owner(a, pid, ids["a@ict.nl"], False).status_code == 409
    assert a.delete(f"/api/projects/{pid}/members/{ids['a@ict.nl']}").status_code == 409
    _owner(a, pid, ids["b@ict.nl"], True)
    assert a.delete(f"/api/projects/{pid}/members/{ids['a@ict.nl']}").status_code == 200  # leaves; b stays owner
    assert b.delete(f"/api/projects/{pid}/members/{ids['b@ict.nl']}").status_code == 409


def test_only_members_become_owner(login):
    a, b, pid, ids = _two_members(login)
    c = login("c@ict.nl")
    cid = c.get("/api/me").json()["id"]
    assert _owner(a, pid, cid, True).status_code == 400
    a.delete(f"/api/projects/{pid}/members/{ids['b@ict.nl']}")
    assert _owner(a, pid, ids["b@ict.nl"], True).status_code == 400  # removed members neither
    assert a.post(f"/api/projects/{pid}/transfer", json={"user_id": ids["b@ict.nl"]}).status_code in (404, 405)


def test_member_manages_nothing(login):
    a, b, pid, ids = _two_members(login)
    assert _owner(b, pid, ids["b@ict.nl"], True).status_code == 403
    assert _owner(b, pid, ids["a@ict.nl"], False).status_code == 403
    assert b.delete(f"/api/projects/{pid}/members/{ids['a@ict.nl']}").status_code == 403
    assert b.post(f"/api/projects/{pid}/invites").status_code == 403
    assert b.patch(f"/api/projects/{pid}", json={"max_parallel_coding": 2}).status_code == 403


def test_admin_sets_owners_without_being_member(login):
    a, b, pid, ids = _two_members(login)
    adm = login("admin@ict.nl")
    assert a.get(f"/api/admin/projects/{pid}/members").status_code == 403
    assert _owner(a, pid, ids["b@ict.nl"], True, admin=True).status_code == 403
    members = adm.get(f"/api/admin/projects/{pid}/members").json()
    assert [(m["email"], m["role"]) for m in members] == [("a@ict.nl", "owner"), ("b@ict.nl", "member")]
    assert _owner(adm, pid, ids["b@ict.nl"], True, admin=True).status_code == 200
    assert _owner(adm, pid, ids["a@ict.nl"], False, admin=True).status_code == 200
    assert _owner(adm, pid, ids["b@ict.nl"], False, admin=True).status_code == 409  # the same rules
    admin_id = adm.get("/api/me").json()["id"]
    assert _owner(adm, pid, admin_id, True, admin=True).status_code == 400  # an admin does not add members
    assert adm.get("/api/admin/projects").json()[0]["owners"] == ["b@ict.nl"]
    assert adm.get(f"/api/projects/{pid}").status_code == 404  # still no access to the content


def test_admin_list_has_no_content_fields(login):
    a, adm = login("a@ict.nl"), login("admin@ict.nl")
    pid = _new_project(a)
    assert a.get("/api/admin/projects").status_code == 403
    rows = adm.get("/api/admin/projects").json()
    assert rows == [{"id": pid, "name": "P1", "owners": ["a@ict.nl"], "member_count": 1, "archived": False, "memory_gb": 2,
                    "voice_beta": False, "devcontainer": {"enabled": False, "repo": "", "image": "",
                                                          "status": "", "error": ""},
                    "compute_target": "local"}]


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
