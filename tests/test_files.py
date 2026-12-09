from app.api.files import safe_upload_name
from tests.helpers import agent_env, bot_texts, make_bot, setup_project, tool, wait_for  # noqa: F401


def _upload(c, pid, name, data=b"hallo"):
    return c.post(f"/api/projects/{pid}/files", files={"file": (name, data, "text/plain")})


def test_upload_list_download_delete(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    r = _upload(a, pid, "notities.txt")
    assert r.status_code == 200 and r.json()["name"] == "notities.txt"
    assert [f["name"] for f in b.get(f"/api/projects/{pid}/files").json()] == ["notities.txt"]
    d = b.get(f"/api/projects/{pid}/files/notities.txt")
    assert d.content == b"hallo" and d.headers["content-disposition"].startswith("attachment")
    assert b.delete(f"/api/projects/{pid}/files/notities.txt").status_code == 200
    assert a.get(f"/api/projects/{pid}/files").json() == []


def test_image_opens_inline(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _upload(a, pid, "foto.png", b"\x89PNG")
    d = a.get(f"/api/projects/{pid}/files/foto.png")
    assert d.headers["content-disposition"].startswith("inline") and d.headers["content-type"] == "image/png"


def test_upload_too_large_413(login, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 1)
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert _upload(a, pid, "groot.bin", b"x" * (1024 * 1024 + 1)).status_code == 413
    assert a.get(f"/api/projects/{pid}/files").json() == []


def test_dangerous_names_sanitized(login):
    assert safe_upload_name("../x.txt", set()) == "x.txt"
    assert safe_upload_name("/etc/passwd", set()) == "passwd"
    assert safe_upload_name("", set()) == "bestand"
    assert safe_upload_name("..", set()) == "bestand"
    assert safe_upload_name("a;b$c.txt", set()) == "a_b_c.txt"
    assert safe_upload_name("a.txt", {"a.txt"}) == "a (2).txt"
    assert safe_upload_name("a.txt", {"a.txt", "a (2).txt"}) == "a (3).txt"
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _upload(a, pid, "../../evil.txt")
    _upload(a, pid, "evil.txt", b"tweede")
    assert sorted(f["name"] for f in a.get(f"/api/projects/{pid}/files").json()) == ["evil (2).txt", "evil.txt"]
    assert a.get(f"/api/projects/{pid}/files/evil.txt").content == b"hallo"
    assert a.get(f"/api/projects/{pid}/files/..%2F..%2Fx").status_code in (400, 404)


def test_non_member_404(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    c = login("c@ict.nl")
    assert c.get(f"/api/projects/{pid}/files").status_code == 404
    assert _upload(c, pid, "x.txt").status_code == 404


def test_bot_can_read_upload(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _upload(a, pid, "a.txt", b"inhoud-123")
    make_bot(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool("read_file", path="uploads/a.txt")})
    assert "inhoud-123" in wait_for(lambda: bot_texts(a, chat))[0]


PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20


def test_workspace_image_for_members_only(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    _upload(a, pid, "foto.png", PNG)
    for path in ("uploads/foto.png", "/workspace/uploads/foto.png"):
        r = b.get(f"/api/projects/{pid}/workspace", params={"path": path})
        assert r.status_code == 200 and r.content == PNG
        assert r.headers["content-type"] == "image/png" and r.headers["x-content-type-options"] == "nosniff"
    outsider = login("c@ict.nl")
    assert outsider.get(f"/api/projects/{pid}/workspace", params={"path": "uploads/foto.png"}).status_code == 404


def test_workspace_route_only_serves_images(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _upload(a, pid, "notities.txt")
    _upload(a, pid, "plaatje.svg", b"<svg onload=alert(1)>")
    for path, status in [("uploads/notities.txt", 415), ("uploads/plaatje.svg", 415),
                         ("../etc/passwd.png", 404), ("uploads/weg.png", 404)]:
        assert a.get(f"/api/projects/{pid}/workspace", params={"path": path}).status_code == status, path


DRAWIO = '<mxfile host="drawio"><diagram id="a" name="P1"><mxGraphModel><root/></mxGraphModel></diagram></mxfile>'


def _save(c, pid, path, xml=DRAWIO, png=None, **headers):
    body = {"xml": xml} | ({"png": png} if png else {})
    return c.put(f"/api/projects/{pid}/diagram", params={"path": path}, json=body, headers=headers)


def test_diagram_create_read_save_with_png(login):
    import base64
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    r = _save(a, pid, "/workspace/diagrams/arch.drawio", png=base64.b64encode(PNG).decode(),
              **{"If-None-Match": "*"})
    assert r.status_code == 200, r.text
    assert r.json()["png"] == "/workspace/diagrams/arch.png"
    g = b.get(f"/api/projects/{pid}/diagram", params={"path": "diagrams/arch.drawio"})
    assert g.status_code == 200 and g.text == DRAWIO and g.headers["etag"] == r.json()["etag"]
    assert b.get(f"/api/projects/{pid}/workspace", params={"path": "diagrams/arch.png"}).content == PNG
    new = DRAWIO.replace("P1", "P2")
    r2 = _save(b, pid, "diagrams/arch.drawio", new, **{"If-Match": g.headers["etag"]})
    assert r2.status_code == 200 and r2.json()["png"] is None
    assert a.get(f"/api/projects/{pid}/diagram", params={"path": "diagrams/arch.drawio"}).text == new


def test_diagram_save_conflicts_when_changed_meanwhile(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    etag = _save(a, pid, "d.drawio", **{"If-None-Match": "*"}).json()["etag"]
    assert _save(a, pid, "d.drawio", DRAWIO.replace("P1", "bot"), **{"If-Match": etag}).status_code == 200
    # the editor still holds the old ETag: refused, the bot's change stays
    assert _save(a, pid, "d.drawio", DRAWIO.replace("P1", "mens"), **{"If-Match": etag}).status_code == 409
    assert "bot" in a.get(f"/api/projects/{pid}/diagram", params={"path": "d.drawio"}).text
    # creating over an existing file, or saving without a precondition, is refused too
    assert _save(a, pid, "d.drawio", **{"If-None-Match": "*"}).status_code == 409
    assert _save(a, pid, "d.drawio").status_code == 428
    assert _save(a, pid, "nieuw.drawio", **{"If-Match": etag}).status_code == 409


def test_diagram_validation_and_access(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    new = {"If-None-Match": "*"}
    assert _save(a, pid, "x.png", **new).status_code == 415
    assert _save(a, pid, ".drawio", **new).status_code == 415
    assert _save(a, pid, "../../etc/x.drawio", **new).status_code == 404
    assert _save(a, pid, "x.drawio", "<html><script>alert(1)</script>", **new).status_code == 400
    assert _save(a, pid, "x.drawio", png="bm90IGEgcG5n", **new).status_code == 400
    assert _save(a, pid, "x.drawio", png="!!", **new).status_code == 400
    assert a.get(f"/api/projects/{pid}/diagram", params={"path": "weg.drawio"}).status_code == 404
    assert a.get(f"/api/projects/{pid}/diagram", params={"path": "uploads/a.txt"}).status_code == 415
    _save(a, pid, "x.drawio", **new)
    outsider = login("c@ict.nl")
    assert outsider.get(f"/api/projects/{pid}/diagram", params={"path": "x.drawio"}).status_code == 404
    assert _save(outsider, pid, "x.drawio", **{"If-Match": "*"}).status_code == 404


def test_open_editor_sees_a_newer_version(login):
    """The editor polls with If-None-Match: 304 while nothing changed, the new version once someone saved."""
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    etag = _save(a, pid, "d.drawio", **{"If-None-Match": "*"}).json()["etag"]
    get = lambda c, tag: c.get(f"/api/projects/{pid}/diagram", params={"path": "d.drawio"},
                               headers={"If-None-Match": tag})
    assert get(b, etag).status_code == 304
    new = DRAWIO.replace("P1", "van-a")
    _save(a, pid, "d.drawio", new, **{"If-Match": etag})
    r = get(b, etag)
    assert r.status_code == 200 and r.text == new and r.headers["etag"] != etag


def test_diagram_etag_rewritten_by_caddy_gzip_still_matches(login):
    """Caddy's `encode gzip` turns the ETag "abc" into "abc-gzip"; saving and polling with that must still work."""
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    etag = _save(a, pid, "d.drawio", **{"If-None-Match": "*"}).json()["etag"]
    gz = etag[:-1] + '-gzip"'
    r = a.get(f"/api/projects/{pid}/diagram", params={"path": "d.drawio"}, headers={"If-None-Match": gz})
    assert r.status_code == 304
    assert _save(a, pid, "d.drawio", DRAWIO.replace("P1", "P2"), **{"If-Match": "W/" + gz}).status_code == 200
    # an old version stays a conflict, also with the suffix
    assert _save(a, pid, "d.drawio", DRAWIO.replace("P1", "P3"), **{"If-Match": gz}).status_code == 409
