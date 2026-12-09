import os

from app import config
from tests.helpers import setup_project


def _kb(pid):
    return os.path.join(config.DATA_DIR, "workspaces", f"p{pid}", "knowledge")


def test_knowledge_files_write_list_read_delete(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    url = f"/api/projects/{pid}/knowledge"
    assert a.get(url).json() == []
    assert a.put(f"{url}/file?path=memory/notes.md", json={"text": "# Notities"}).status_code == 200
    assert b.put(f"{url}/file?path=users/ralf.md", json={"text": "Architect"}).status_code == 200
    assert [f["path"] for f in a.get(url).json()] == ["memory/notes.md", "users/ralf.md"]
    assert a.get(f"{url}/file?path=memory/notes.md").json()["text"] == "# Notities"
    assert os.path.isdir(os.path.join(_kb(pid), ".git"))
    assert a.delete(f"{url}/file?path=memory/notes.md").status_code == 200
    assert a.get(f"{url}/file?path=memory/notes.md").status_code == 404


def test_knowledge_rejects_paths_outside_memory_and_users(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    url = f"/api/projects/{pid}/knowledge/file"
    for bad in ("skills/x/SKILL.md", "memory/../AGENTS.md", "../x.md", "memory/a.py", "/etc/passwd"):
        assert a.put(f"{url}?path={bad}", json={"text": "x"}).status_code == 400, bad
    assert a.put(f"{url}?path=memory/a.md", json={"text": "x", "base_mtime": 1.0}).status_code == 200
    assert a.put(f"{url}?path=memory/a.md", json={"text": "y", "base_mtime": 1.0}).status_code == 409
