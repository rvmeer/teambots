"""The workspace browser: folders, files and the coding worktrees, read-only and inside /workspace only."""
import os
import subprocess

from app.sandbox.local import LocalSandbox
from tests.helpers import setup_project


def _ws(pid):
    ws = LocalSandbox().workspace(pid)
    os.makedirs(ws, exist_ok=True)
    return ws


def _write(ws, rel, data=b"x"):
    path = os.path.join(ws, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _git(*args, cwd):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)


def _repo_with_worktree(ws, chat_id, repo="app", branch=None):
    src = os.path.join(ws, "repos", repo)
    if not os.path.exists(src):
        os.makedirs(src)
        _git("init", "-q", "-b", "main", cwd=src)
        _write(src, "README.md", b"hallo")
        _git("add", ".", cwd=src)
        _git("commit", "-q", "-m", "eerste commit", cwd=src)
    branch = branch or f"bot/code/chat-{chat_id}"
    _git("worktree", "add", "-q", "-b", branch, os.path.join(ws, "work", f"chat-{chat_id}", repo), "main", cwd=src)


def test_tree_lists_folders_first_and_hides_git(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    ws = _ws(pid)
    _write(ws, "proj/b.txt", b"abc")
    _write(ws, "proj/A/x.txt")
    _write(ws, "proj/.git/HEAD")
    _write(ws, "proj/node_modules/m.js")
    r = a.get(f"/api/projects/{pid}/tree", params={"path": "proj"}).json()
    assert r["path"] == "proj"
    assert [(e["name"], e["is_dir"]) for e in r["entries"]] == [("A", True), ("b.txt", False)]
    b = r["entries"][1]
    assert b["path"] == "proj/b.txt" and b["size"] == 3 and b["mtime"] > 0
    names = [e["name"] for e in a.get(f"/api/projects/{pid}/tree", params={"path": "proj", "hidden": 1}).json()["entries"]]
    assert ".git" in names and "node_modules" in names
    assert "proj" in [e["name"] for e in a.get(f"/api/projects/{pid}/tree").json()["entries"]]
    assert a.get(f"/api/projects/{pid}/tree", params={"path": "/workspace/proj"}).json()["path"] == "proj"


def test_tree_refuses_paths_outside_workspace(login, tmp_path):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    ws = _ws(pid)
    secret = tmp_path / "geheim"
    secret.mkdir()
    (secret / "key.txt").write_text("sleutel")
    os.symlink(str(secret), os.path.join(ws, "uit"))
    os.symlink(str(secret / "key.txt"), os.path.join(ws, "key.txt"))
    for path in ("..", "../..", "/etc", "a/../../x", "uit"):
        assert a.get(f"/api/projects/{pid}/tree", params={"path": path}).status_code == 400, path
    for path in ("key.txt", "uit/key.txt", "../geheim/key.txt", "/etc/passwd"):
        r = a.get(f"/api/projects/{pid}/tree/file", params={"path": path})
        assert r.status_code == 400 and "sleutel" not in r.text, path
    root = {e["name"]: e for e in a.get(f"/api/projects/{pid}/tree").json()["entries"]}
    assert root["uit"]["outside"] and root["key.txt"]["outside"]


def test_tree_missing_404_and_members_only(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _ws(pid)
    assert a.get(f"/api/projects/{pid}/tree", params={"path": "bestaat-niet"}).status_code == 404
    assert a.get(f"/api/projects/{pid}/tree/file", params={"path": "bestaat-niet"}).status_code == 404
    c = login("c@ict.nl")
    assert c.get(f"/api/projects/{pid}/tree").status_code == 404
    assert c.get(f"/api/projects/{pid}/tree/file", params={"path": "x"}).status_code == 404
    assert c.get(f"/api/projects/{pid}/worktrees").status_code == 404


def test_file_text_image_binary_and_size(login, monkeypatch):
    from app.api import tree
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    ws = _ws(pid)
    _write(ws, "d/page.html", b"<script>alert(1)</script>")
    _write(ws, "d/foto.png", b"\x89PNG\r\n\x1a\n")
    _write(ws, "d/blob.bin", b"\x00\x01\x02")
    _write(ws, "d/groot.txt", b"y" * 200)
    r = a.get(f"/api/projects/{pid}/tree/file", params={"path": "d/page.html"})
    assert r.status_code == 200 and r.text == "<script>alert(1)</script>"
    assert r.headers["content-type"].startswith("text/plain") and r.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in r.headers["content-security-policy"]
    r = a.get(f"/api/projects/{pid}/tree/file", params={"path": "d/foto.png"})
    assert r.headers["content-type"] == "image/png" and r.headers["content-disposition"].startswith("inline")
    r = a.get(f"/api/projects/{pid}/tree/file", params={"path": "d/blob.bin"})
    assert r.headers["content-type"] == "application/octet-stream" and r.headers["content-disposition"].startswith("attachment")
    r = a.get(f"/api/projects/{pid}/tree/file", params={"path": "d/page.html", "download": 1})
    assert r.headers["content-disposition"].startswith("attachment")
    assert a.get(f"/api/projects/{pid}/tree/file", params={"path": "d"}).status_code == 400
    monkeypatch.setattr(tree, "MAX_VIEW_BYTES", 100)
    assert a.get(f"/api/projects/{pid}/tree/file", params={"path": "d/groot.txt"}).status_code == 413
    assert a.get(f"/api/projects/{pid}/tree/file", params={"path": "d/groot.txt", "download": 1}).status_code == 200


def test_worktrees_with_branch_commit_and_active_chat(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    other = a.post(f"/api/projects/{pid}/chats", json={"name": "ander"}).json()["id"]
    ws = _ws(pid)
    _repo_with_worktree(ws, chat)
    _repo_with_worktree(ws, other, branch="feature/x")
    _write(ws, "work/chat-99/geen-repo/x.txt")
    os.makedirs(os.path.join(ws, "work", "rommel"))
    wts = a.get(f"/api/projects/{pid}/worktrees", params={"chat_id": chat}).json()
    by_chat = {w["chat_id"]: w for w in wts}
    assert set(by_chat) == {chat, other}
    mine = by_chat[chat]
    assert mine["active"] and mine["repo"] == "app" and mine["path"] == f"work/chat-{chat}/app"
    assert mine["branch"] == f"bot/code/chat-{chat}" and mine["commit"]["subject"] == "eerste commit"
    assert not mine["dirty"]
    assert by_chat[other]["branch"] == "feature/x" and by_chat[other]["chat_name"] == "ander"
    assert not by_chat[other]["active"]
    _write(ws, f"work/chat-{chat}/app/README.md", b"anders")
    wts = a.get(f"/api/projects/{pid}/worktrees").json()
    assert [w["dirty"] for w in wts if w["chat_id"] == chat] == [True] and not any(w["active"] for w in wts)
    files = a.get(f"/api/projects/{pid}/tree", params={"path": f"work/chat-{chat}/app"}).json()["entries"]
    assert [e["name"] for e in files] == ["README.md"]  # .git (a file in a worktree) stays hidden


def test_worktrees_empty_workspace(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert a.get(f"/api/projects/{pid}/worktrees").json() == []


def test_source_editor_version_conflict_and_result_observation(login):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    ws = _ws(pid)
    _write(ws, "reports/chart.html", b"<h1>oud</h1>")
    rid = a.post(f"/api/chats/{chat}/deliverables",
                 json={"title": "Grafiek", "path": "reports/chart.html"}).json()["id"]
    url = f"/api/projects/{pid}/tree/file?path=reports/chart.html"
    original = a.get(url)
    version = original.headers["x-content-version"]
    r = b.put(url, json={"text": "<h1>nieuw</h1>", "base_version": version})
    assert r.status_code == 200, r.text
    assert a.get(url).text == "<h1>nieuw</h1>"
    result = next(r for r in a.get(f"/api/chats/{chat}/deliverables").json() if r["id"] == rid)
    assert result["changed"]["user"] == "b"
    assert a.put(url, json={"text": "niet overschrijven", "base_version": version}).status_code == 409
    assert a.get(url).text == "<h1>nieuw</h1>"
    assert login("c@ict.nl").put(url, json={"text": "x", "base_version": version}).status_code == 404
    _write(ws, "reports/table.csv", b"a;b\n1;2")
    url = f"/api/projects/{pid}/tree/file?path=reports/table.csv"
    version = a.get(url).headers["x-content-version"]
    assert a.put(url, json={"text": "a;b\n2;3", "base_version": version}).status_code == 200


def test_source_editor_refuses_repo_symlinks_nontext_and_other_files(login, monkeypatch):
    from app.api import tree
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    ws = _ws(pid)
    for path in ("repos/app/a.html", "reports/a.html", "reports/a.md", "reports/.git/a.html"):
        _write(ws, path, b"old")
    os.symlink(os.path.join(ws, "repos/app/a.html"), os.path.join(ws, "reports/link.html"))
    os.symlink(os.path.join(ws, "reports/a.md"), os.path.join(ws, "reports/not-html.html"))
    for path, code in [("repos/app/a.html", 403), ("reports/link.html", 403),
                       ("reports/a.md", 400), ("reports/not-html.html", 400), ("reports/.git/a.html", 400),
                       ("../a.html", 400), ("reports/missing.html", 404)]:
        r = a.put(f"/api/projects/{pid}/tree/file", params={"path": path},
                  json={"text": "new", "base_version": "wrong"})
        assert r.status_code == code, (path, r.text)
    url = f"/api/projects/{pid}/tree/file?path=reports/a.html"
    assert a.put(url, json={"text": "binary\0", "base_version": "x"}).status_code == 415
    monkeypatch.setattr(tree, "MAX_VIEW_BYTES", 2)
    assert a.put(url, json={"text": "new", "base_version": "x"}).status_code == 413
