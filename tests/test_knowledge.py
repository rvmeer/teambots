"""Knowledge base sync (app/knowledge.py): restore at the start, back up after changes, one branch per project."""
import asyncio
import os
import shutil
import subprocess

import pytest
from sqlmodel import Session

from app import config, db, knowledge
from tests.helpers import agent_env, bot_texts, make_bot, setup_project, wait_for  # noqa: F401

HEADER = "X-Tb-Test: geheim-token-123"


@pytest.fixture
def remote(tmp_path, monkeypatch):
    """A bare repo as TB_KNOWLEDGE_REPO. Scheduled syncs wait an hour (tests call sync themselves), unless a
    test sets DEBOUNCE_SECONDS to 0."""
    path = str(tmp_path / "remote.git")
    subprocess.run(["git", "init", "-q", "--bare", path], check=True)
    monkeypatch.setattr(config, "KNOWLEDGE_REPO", "ictnv/Center of Innovation/teambots-knowledge")
    seen = []

    async def fake_remote(user_id):
        seen.append(user_id)
        return path, HEADER
    monkeypatch.setattr(knowledge, "_remote", fake_remote)
    monkeypatch.setattr(knowledge, "DEBOUNCE_SECONDS", 3600.0)
    knowledge._restored.clear()
    knowledge._pending.clear()
    fake_remote.path, fake_remote.seen = path, seen
    return fake_remote


def _kb(pid):
    return os.path.join(config.DATA_DIR, "workspaces", f"p{pid}", "knowledge")


def _git(where, *args):
    return subprocess.run(["git", "-C", where, *args], capture_output=True, text=True).stdout.strip()


def _branches(path):
    return sorted(_git(path, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines())


def _remote_file(path, branch, rel):
    return _git(path, "show", f"{branch}:{rel}")


def _write(pid, rel, text):
    p = os.path.join(_kb(pid), rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(text)


def _create_skill(c, pid, name="deploy", body="1. stap een"):
    r = c.post(f"/api/projects/{pid}/skills", json={"name": name, "description": "Zo", "body": body, "bots": []})
    assert r.status_code == 200, r.text


def _user_id(email):
    with Session(db.get_engine()) as s:
        from sqlmodel import select
        return s.exec(select(db.User).where(db.User.email == email)).one().id


def test_creates_the_project_branch_from_what_the_computer_has(login, remote):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _create_skill(a, pid)
    _write(pid, "memory/MEMORY.md", "- feit\n")  # not committed yet: TeamBots commits it
    out = asyncio.run(knowledge.sync(pid, _user_id("a@ict.nl")))
    assert out["pushed"] and not out["restored"]
    with Session(db.get_engine()) as s:
        branch = s.get(db.Project, pid).knowledge_branch
    assert branch == f"project/{pid}-p" and _branches(remote.path) == [branch]
    assert "1. stap een" in _remote_file(remote.path, branch, "skills/deploy/SKILL.md")
    assert _remote_file(remote.path, branch, "memory/MEMORY.md") == "- feit"
    # the skill commit keeps its author; the loose file is committed by TeamBots
    assert _git(remote.path, "log", "--format=%an", branch).splitlines() == ["TeamBots", "a"]
    # nothing to do the second time
    assert not asyncio.run(knowledge.sync(pid, _user_id("a@ict.nl")))["pushed"]


def test_an_empty_computer_gets_everything_back(login, remote):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _create_skill(a, pid)
    uid = _user_id("a@ict.nl")
    asyncio.run(knowledge.sync(pid, uid))
    shutil.rmtree(_kb(pid))  # a new project computer, or a lost disk
    asyncio.run(knowledge.restore(pid, uid))
    assert "1. stap een" in open(os.path.join(_kb(pid), "skills", "deploy", "SKILL.md")).read()
    assert a.get(f"/api/projects/{pid}/skills").json()[0]["name"] == "deploy"
    assert len(_git(_kb(pid), "log", "--format=%h").splitlines()) == 1  # the history came back too


def test_restore_keeps_files_the_new_computer_already_had(login, remote):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _create_skill(a, pid)
    uid = _user_id("a@ict.nl")
    asyncio.run(knowledge.sync(pid, uid))
    shutil.rmtree(_kb(pid))
    _write(pid, "users/b.md", "---\nname: B\n---\n")  # written before the restore
    out = asyncio.run(knowledge.sync(pid, uid))
    assert out["restored"] and out["pushed"]
    branch = f"project/{pid}-p"
    assert "1. stap een" in _remote_file(remote.path, branch, "skills/deploy/SKILL.md")
    assert "name: B" in _remote_file(remote.path, branch, "users/b.md")


def test_a_change_elsewhere_is_merged_not_overwritten(login, remote, tmp_path):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _create_skill(a, pid)
    uid = _user_id("a@ict.nl")
    asyncio.run(knowledge.sync(pid, uid))
    branch = f"project/{pid}-p"
    other = str(tmp_path / "other")
    subprocess.run(["git", "clone", "-q", "-b", branch, remote.path, other], check=True)
    open(os.path.join(other, "AGENTS.md"), "w").write("# Elders\n")
    _git(other, "add", "-A")
    subprocess.run(["git", "-C", other, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "elders"],
                   check=True)
    _git(other, "push", "-q", "origin", branch)
    _write(pid, "memory/MEMORY.md", "- lokaal\n")
    assert asyncio.run(knowledge.sync(pid, uid))["pushed"]
    assert _remote_file(remote.path, branch, "AGENTS.md") == "# Elders"
    assert _remote_file(remote.path, branch, "memory/MEMORY.md") == "- lokaal"
    assert open(os.path.join(_kb(pid), "AGENTS.md")).read() == "# Elders\n"


def test_a_project_only_ever_gets_its_own_branch(login, remote):
    (a,), p1, _ = setup_project(login, "a@ict.nl")
    p2 = a.post("/api/projects", json={"name": "Geheim project"}).json()["id"]
    uid = _user_id("a@ict.nl")
    _create_skill(a, p1, "van-een")
    _create_skill(a, p2, "van-twee")
    asyncio.run(knowledge.sync(p1, uid))
    asyncio.run(knowledge.sync(p2, uid))
    b1, b2 = f"project/{p1}-p", f"project/{p2}-geheim-project"
    assert _branches(remote.path) == sorted([b1, b2])
    assert _git(remote.path, "ls-tree", "-r", "--name-only", b1).splitlines() == ["skills/van-een/SKILL.md"]
    assert _git(remote.path, "ls-tree", "-r", "--name-only", b2).splitlines() == ["skills/van-twee/SKILL.md"]
    assert not os.path.exists(os.path.join(_kb(p2), "skills", "van-een"))
    # a branch of another project is refused before anything runs
    before = _git(remote.path, "rev-parse", b1)
    with Session(db.get_engine()) as s:
        p = s.get(db.Project, p2)
        p.knowledge_branch = b1
        s.add(p)
        s.commit()
    with pytest.raises(knowledge.SyncError):
        asyncio.run(knowledge.sync(p2, uid))
    assert _git(remote.path, "rev-parse", b1) == before
    assert knowledge.own_branch(7, "project/7-x") and not knowledge.own_branch(7, "project/70-x")
    assert not knowledge.own_branch(7, "project/7-x/../8") and not knowledge.own_branch(7, "main")


def test_the_token_never_stays_on_the_project_computer(login, remote):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _create_skill(a, pid)
    asyncio.run(knowledge.sync(pid, _user_id("a@ict.nl")))
    hits = subprocess.run(["grep", "-rl", "geheim-token-123", os.path.dirname(_kb(pid))], capture_output=True,
                          text=True).stdout
    assert hits == ""
    assert _git(_kb(pid), "remote") == ""  # no remote configured: the computer can't push by itself


def test_skill_change_in_the_app_is_backed_up(login, remote, monkeypatch):
    monkeypatch.setattr(knowledge, "DEBOUNCE_SECONDS", 0.0)
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _create_skill(a, pid)
    wait_for(lambda: f"project/{pid}-p" in _branches(remote.path))
    assert remote.seen and set(remote.seen) == {_user_id("a@ict.nl")}  # as the person who changed it


def test_turn_restores_before_and_backs_up_after(login, remote, agent_env, monkeypatch):
    monkeypatch.setattr(knowledge, "DEBOUNCE_SECONDS", 0.0)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _create_skill(a, pid)
    wait_for(lambda: f"project/{pid}-p" in _branches(remote.path))
    knowledge._restored.clear()
    shutil.rmtree(_kb(pid))
    make_bot(a, pid, "Dev")
    assert a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hallo"}).status_code == 200
    wait_for(lambda: bot_texts(a, chat))
    assert os.path.isfile(os.path.join(_kb(pid), "skills", "deploy", "SKILL.md"))  # restored for the turn
    _write(pid, "memory/MEMORY.md", "- na de beurt\n")
    assert a.post(f"/api/chats/{chat}/messages", json={"content": "@dev nog eens"}).status_code == 200
    wait_for(lambda: _remote_file(remote.path, f"project/{pid}-p", "memory/MEMORY.md") == "- na de beurt")


def test_off_without_a_repo(login, monkeypatch):
    monkeypatch.setattr(config, "KNOWLEDGE_REPO", "")
    called = []

    async def boom(user_id):
        called.append(user_id)
        raise AssertionError("no sync without TB_KNOWLEDGE_REPO")
    monkeypatch.setattr(knowledge, "_remote", boom)
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _create_skill(a, pid)
    asyncio.run(knowledge.restore(pid, 1))
    assert not knowledge.enabled() and called == []


def test_a_failed_sync_does_not_break_the_turn(login, agent_env, monkeypatch):
    monkeypatch.setattr(config, "KNOWLEDGE_REPO", "ictnv/x/teambots-knowledge")
    knowledge._restored.clear()

    async def no_access(user_id):
        raise RuntimeError("geen token")
    monkeypatch.setattr(knowledge, "_remote", no_access)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, "Dev")
    assert a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hallo"}).status_code == 200
    assert wait_for(lambda: bot_texts(a, chat))
