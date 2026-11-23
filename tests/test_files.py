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
