from tests.helpers import setup_project


def _write(c, pid, path, text, base=None, force=False):
    return c.put(f"/api/projects/{pid}/doc", params={"path": path},
                 json={"text": text, "base_version": base, "force": force})


def test_create_read_list_save(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    r = _write(a, pid, "docs/plan.md", "# Plan\n")
    assert r.status_code == 200, r.text
    v1 = r.json()["version"]
    d = b.get(f"/api/projects/{pid}/doc", params={"path": "/workspace/docs/plan.md"}).json()
    assert d == {"path": "docs/plan.md", "text": "# Plan\n", "version": v1, "readonly": False}
    assert [f["path"] for f in b.get(f"/api/projects/{pid}/docs").json()] == ["docs/plan.md"]
    r = _write(b, pid, "docs/plan.md", "# Plan\n\nmeer\n", base=v1)
    assert r.status_code == 200 and r.json()["version"] != v1


def test_conflict_and_force(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    v1 = _write(a, pid, "n.md", "een").json()["version"]
    _write(a, pid, "n.md", "twee", base=v1)
    r = _write(a, pid, "n.md", "drie", base=v1)
    assert r.status_code == 409 and r.json()["detail"]["text"] == "twee"
    assert _write(a, pid, "n.md", "nieuw").status_code == 409  # creating over an existing file
    assert _write(a, pid, "n.md", "drie", base=v1, force=True).status_code == 200
    assert a.get(f"/api/projects/{pid}/doc", params={"path": "n.md"}).json()["text"] == "drie"


def test_only_md_inside_workspace(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    for bad in ("x.txt", "../x.md", "/etc/x.md", ".git/x.md", "a/.git/HEAD.md"):
        assert _write(a, pid, bad, "x").status_code == 400, bad
        assert a.get(f"/api/projects/{pid}/doc", params={"path": bad}).status_code in (400, 404), bad
    assert a.get(f"/api/projects/{pid}/doc", params={"path": "nope.md"}).status_code == 404


def test_repo_files_readonly(login):
    from app.sandbox import get_sandbox
    import asyncio
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    asyncio.run(get_sandbox().write_file(pid, "repos/r/README.md", b"# R\n"))
    asyncio.run(get_sandbox().write_file(pid, "repos/r/node_modules/x/README.md", b"x"))
    docs = a.get(f"/api/projects/{pid}/docs").json()
    assert docs == [{"path": "repos/r/README.md", "size": 4, "readonly": True}]
    d = a.get(f"/api/projects/{pid}/doc", params={"path": "repos/r/README.md"}).json()
    assert d["readonly"] is True
    assert _write(a, pid, "repos/r/README.md", "x", base=d["version"]).status_code == 403


def test_non_member_404(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _write(a, pid, "n.md", "x")
    c = login("c@ict.nl")
    assert c.get(f"/api/projects/{pid}/docs").status_code == 404
    assert c.get(f"/api/projects/{pid}/doc", params={"path": "n.md"}).status_code == 404
    assert _write(c, pid, "n.md", "y", force=True).status_code == 404
