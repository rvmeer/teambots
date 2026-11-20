from app import admins


def test_admin_list_parsing(monkeypatch):
    monkeypatch.setattr(admins, "get_secret", lambda name: " Ralf.van.Meer@ict.nl , b@ict.nl,")
    admins.refresh_admins()
    assert admins.is_admin("ralf.van.meer@ict.nl")
    assert admins.is_admin("B@ict.nl")
    assert not admins.is_admin("c@ict.nl")
    assert not admins.is_admin("")


def test_admin_cache_keeps_last_list_on_error(monkeypatch):
    monkeypatch.setattr(admins, "get_secret", lambda name: "a@ict.nl")
    admins.refresh_admins()

    def boom(name):
        raise RuntimeError("key vault down")
    monkeypatch.setattr(admins, "get_secret", boom)
    admins.refresh_admins()
    assert admins.is_admin("a@ict.nl")


def test_admin_cache_expires_after_5_minutes(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(admins.time, "monotonic", lambda: t[0])
    monkeypatch.setattr(admins, "get_secret", lambda name: "a@ict.nl")
    admins.refresh_admins()
    monkeypatch.setattr(admins, "get_secret", lambda name: "z@ict.nl")
    t[0] += 299
    assert admins.is_admin("a@ict.nl")
    t[0] += 2
    assert admins.is_admin("z@ict.nl") and not admins.is_admin("a@ict.nl")


def test_me_shows_is_admin(login):
    admins.refresh_admins()
    assert login("admin@ict.nl").get("/api/me").json()["is_admin"] is True
