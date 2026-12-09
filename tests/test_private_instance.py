import asyncio
import io
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from app import auth, coding, config, db, idle, private_instance, social_login
from app.api import projects
from app.sandbox.local import LocalSandbox
from app.secrets import encrypt


@pytest.fixture
def private_client(monkeypatch):
    monkeypatch.setenv("TEAMBOTS_PROFILE", "private")
    monkeypatch.setenv("TB_PRIVATE_OWNER", "owner@example.com")
    monkeypatch.delenv("TB_PRIVATE_MAX_PROJECTS", raising=False)
    app = FastAPI()
    app.state.auth_limiter = auth.RateLimiter(100)
    app.include_router(auth.router)
    app.include_router(projects.router)
    app.include_router(private_instance.router)
    with TestClient(app) as client:
        assert client.post("/auth/dev-login", json={"email": "owner@example.com", "name": "Owner"}).status_code == 200
        yield client


def _project(client, name="Private project"):
    response = client.post("/api/projects", json={"name": name})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _user(session, email="owner@example.com", oid="owner"):
    user = db.User(oid=oid, tid="google", email=email, name=email)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def test_project_cap_is_instance_wide_and_archived_does_not_count(private_client):
    ids = [_project(private_client, str(n)) for n in range(5)]
    assert private_client.post("/api/projects", json={"name": "sixth"}).status_code == 409
    with Session(db.get_engine()) as session:
        first = session.get(db.Project, ids[0])
        first.archived_at = db.now()
        session.add(first)
        session.commit()
    assert private_client.post("/auth/dev-login", json={"email": "friend@example.com"}).status_code == 200
    _project(private_client, "new owner, same instance")
    assert private_client.post("/api/projects", json={"name": "still full"}).status_code == 409


def test_project_cap_override_and_organisation_default(private_client, monkeypatch):
    monkeypatch.setenv("TB_PRIVATE_MAX_PROJECTS", "1")
    _project(private_client)
    assert private_client.post("/api/projects", json={"name": "second"}).status_code == 409
    monkeypatch.delenv("TEAMBOTS_PROFILE")
    for n in range(6):
        _project(private_client, str(n))


def test_project_creation_is_serialized_across_workers(private_client, monkeypatch):
    monkeypatch.setenv("TB_PRIVATE_MAX_PROJECTS", "1")
    with private_instance.instance_lock(".private-instance.lock"):
        assert private_client.post("/api/projects", json={"name": "racing"}).status_code == 409
    _project(private_client)


def test_project_list_exposes_last_activity_for_gateway(private_client):
    pid = _project(private_client)
    with Session(db.get_engine()) as session:
        project = session.get(db.Project, pid)
        project.last_used_at = db.now()
        session.add(project)
        session.commit()
        expected = db.iso_z(project.last_used_at)
    assert private_client.get("/api/projects").json()[0]["last_used_at"] == expected


def test_private_factory_exposes_owner_controls_but_no_organization_admin(monkeypatch):
    monkeypatch.setenv("TEAMBOTS_PROFILE", "private")
    monkeypatch.setenv("TB_PRIVATE_OWNER", "owner@example.com")
    from app.main import create_app
    with TestClient(create_app()) as c:
        c.post("/auth/dev-login", json={"email": "owner@example.com"})
        assert c.get("/api/config").json()["profile"] == "private"
        assert c.get("/api/me").json()["is_instance_owner"] is True
        assert c.get("/api/private-instance").status_code == 200
        assert c.get("/api/admin/projects").status_code == 404


def test_private_coding_slot_is_global_fair_and_released(private_client):
    project = db.Project(name="big", owner_id=1, memory_gb=8, max_parallel_coding=6)
    assert coding.coding_limit(project) == 1
    assert coding.try_slot(1, 10, 6)
    assert not coding.try_slot(2, 20, 6)
    coding.release_slot(1, 10)
    assert not coding.try_slot(3, 30, 6)
    assert coding.try_slot(2, 20, 6)
    coding.release_slot(2, 20)
    assert coding.try_slot(3, 30, 6)
    coding.reset_slots()
    assert coding.try_slot(4, 40, 6)


def test_private_coding_slot_thread_race_and_process_lock(private_client):
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda n: coding.try_slot(n, n, 6), range(1, 9)))
    assert sum(results) == 1
    # Another worker has independent module globals, but shares the same filesystem lock.
    code = (
        "import fcntl, os, sys\n"
        "fd = os.open(sys.argv[1], os.O_RDWR)\n"
        "try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "except BlockingIOError: sys.exit(7)\n"
    )
    result = subprocess.run([os.sys.executable, "-c", code,
                             str(Path(config.DATA_DIR) / ".private-coding.lock")], check=False)
    assert result.returncode == 7
    coding.reset_slots()
    result = subprocess.run([os.sys.executable, "-c", code,
                             str(Path(config.DATA_DIR) / ".private-coding.lock")], check=False)
    assert result.returncode == 0


def test_private_coding_reserves_surviving_turn_across_app_restart(private_client, monkeypatch):
    from app import agent
    pid = _project(private_client)
    with Session(db.get_engine()) as session:
        user = session.exec(select(db.User)).one()
        chat = session.exec(select(db.Chat)).one()
        bot = db.Bot(project_id=pid, name="Coder", handle="coder", kind="coding")
        session.add(bot)
        session.commit()
        turn = db.Turn(bot_id=bot.id, chat_id=chat.id, requested_by=user.id, status="queued",
                       resumes=1, bridge_key="existing-run")
        session.add(turn)
        session.commit()
        tid = turn.id
    lock = Path(config.DATA_DIR) / ".private-coding.lock"
    # App died: the OS released flock, but the coding process still runs remotely.
    lock.write_text(f"{pid} {tid}")
    assert not coding.try_slot(pid + 1, tid + 1, 6)
    assert coding.try_slot(pid, tid, 6)
    monkeypatch.setattr(agent, "shutting_down", lambda: True)
    coding.release_slot(pid, tid)
    assert lock.read_text() == f"{pid} {tid}"
    assert not coding.try_slot(pid + 1, tid + 1, 6)
    monkeypatch.setattr(agent, "shutting_down", lambda: False)
    assert coding.try_slot(pid, tid, 6)
    coding.release_slot(pid, tid)
    assert coding.try_slot(pid + 1, tid + 1, 6)


def test_normal_coding_slots_remain_per_project(monkeypatch):
    monkeypatch.delenv("TEAMBOTS_PROFILE", raising=False)
    assert coding.coding_limit(db.Project(name="big", owner_id=1, max_parallel_coding=3)) == 3
    assert coding.try_slot(1, 1, 2)
    assert coding.try_slot(1, 2, 2)
    assert not coding.try_slot(1, 3, 2)
    assert coding.try_slot(2, 4, 2)


def test_private_copilot_runner_cannot_bypass_global_slot(private_client, monkeypatch):
    pid = _project(private_client)
    monkeypatch.setattr(coding, "POLL_SECONDS", 0.001)
    runner = AsyncMock(return_value="done")
    monkeypatch.setattr(coding, "_run", runner)

    async def scenario(session, project):
        assert coding.try_slot(999, 1, 6)
        context = SimpleNamespace(project=project, turn=SimpleNamespace(id=2))
        cancel = asyncio.Event()
        task = asyncio.create_task(coding.run(session, context, cancel))
        await asyncio.sleep(0.01)
        runner.assert_not_awaited()
        coding.release_slot(999, 1)
        assert await asyncio.wait_for(task, 1) == "done"
        assert coding.busy(pid) == 0
        # A normal Claude run already acquired its slot in agent.py; no deadlock.
        assert coding.try_slot(pid, 3, 1)
        context.turn.id = 3
        assert await coding.run(session, context, cancel) == "done"
        coding.release_slot(pid, 3)

    with Session(db.get_engine()) as session:
        asyncio.run(scenario(session, session.get(db.Project, pid)))


def test_private_admission_requires_owner_invite_not_wildcard_or_admin(private_client, monkeypatch):
    monkeypatch.setenv("TB_LOGIN_ALLOW", "*")
    pid = _project(private_client)
    invite = private_client.post(f"/api/projects/{pid}/invites").json()
    with Session(db.get_engine()) as session:
        stranger = _user(session, "stranger@example.com", "stranger")
        for email, sub in [("admin@ict.nl", "admin"), (stranger.email, stranger.oid)]:
            assert not social_login.admitted(session, "google", sub, email, "/")
        assert social_login.admitted(session, "google", "new", "OWNER@example.com", "/")
        assert social_login.admitted(session, "google", "new", "friend@example.com",
                                     f"/?invite={invite['code']}")
        membership = db.Membership(project_id=pid, user_id=stranger.id, role="member")
        session.add(membership)
        session.commit()
        assert social_login.admitted(session, "google", stranger.oid, stranger.email, "/")
        membership.removed_at = db.now()
        session.add(membership)
        session.commit()
        assert not social_login.admitted(session, "google", stranger.oid, stranger.email, "/")
    private_client.delete(f"/api/projects/{pid}/invites/{invite['id']}")
    with Session(db.get_engine()) as session:
        assert not social_login.admitted(session, "google", "new", "friend@example.com",
                                         f"/?invite={invite['code']}")
    monkeypatch.delenv("TB_PRIVATE_OWNER")
    with Session(db.get_engine()) as session:
        assert not social_login.admitted(session, "google", "new", "owner@example.com", "/")


def test_private_only_instance_owner_can_invite_even_other_project_owners(private_client):
    pid = _project(private_client)
    invite = private_client.post(f"/api/projects/{pid}/invites").json()
    private_client.post("/auth/dev-login", json={"email": "friend@example.com"})
    assert private_client.post(f"/api/invites/{invite['code']}/accept").status_code == 200
    with Session(db.get_engine()) as session:
        friend = session.exec(select(db.User).where(db.User.email == "friend@example.com")).one()
        membership = session.exec(select(db.Membership).where(db.Membership.user_id == friend.id)).one()
        membership.role = "owner"
        session.add(membership)
        session.commit()
    assert private_client.post(f"/api/projects/{pid}/invites").status_code == 403


@pytest.mark.parametrize("method,path,body", [
    ("get", "/api/private-instance", None),
    ("get", "/api/private-instance/export", None),
    ("delete", "/api/private-instance", {"confirmation": "DELETE PRIVATE INSTANCE"}),
])
def test_management_denies_normal_instances_nonowners_and_anonymous(private_client, monkeypatch, method, path, body):
    kwargs = {"json": body} if body else {}
    monkeypatch.delenv("TEAMBOTS_PROFILE")
    assert private_client.request(method, path, **kwargs).status_code == 404
    monkeypatch.setenv("TEAMBOTS_PROFILE", "private")
    private_client.post("/auth/dev-login", json={"email": "admin@ict.nl"})
    assert private_client.request(method, path, **kwargs).status_code == 403
    private_client.cookies.clear()
    assert private_client.request(method, path, **kwargs).status_code == 401


def test_export_contains_data_and_ciphertext_not_configuration_or_symlinks(private_client, monkeypatch):
    pid = _project(private_client)
    workspace = Path(config.DATA_DIR) / "workspaces" / f"p{pid}"
    workspace.mkdir(parents=True)
    (workspace / "hello.txt").write_text("private work")
    (workspace / ".secrets").mkdir()
    (workspace / ".secrets" / "ai.env").write_text("AI_KEY=plaintext-key")
    (workspace / ".env").write_text("DEPLOYMENT_KEY=secret")
    (workspace / "sub").mkdir()
    (workspace / "sub" / ".env.production").write_text("hidden")
    outside = Path(config.DATA_DIR) / "operator-config"
    outside.write_text("operator secret")
    (workspace / "outside").symlink_to(outside)
    (workspace / "loop").symlink_to(workspace, target_is_directory=True)
    (workspace / "hardlink").hardlink_to(outside)
    (workspace / ".git").mkdir()
    (workspace / ".git" / "config").write_text("token-in-url")
    ciphertext = encrypt('{"AI_KEY": "plaintext-key"}')
    with Session(db.get_engine()) as session:
        session.add(db.ProjectSecret(project_id=pid, name="ai", values_enc=ciphertext))
        session.commit()
    monkeypatch.setenv("TB_SECRET_TEAMBOTS_SECRET_KEY", "not-to-be-exported")
    response = private_client.get("/api/private-instance/export")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read(f"workspaces/p{pid}/hello.txt") == b"private work"
        assert len(archive.namelist()) == 3
        snapshot = json.loads(archive.read("database.json"))
        assert snapshot["projectsecret"][0]["values_enc"] == ciphertext
        all_data = b"".join(archive.read(name) for name in archive.namelist())
        for secret in (b"plaintext-key", b"operator secret", b"DEPLOYMENT_KEY", b"not-to-be-exported", b"token-in-url"):
            assert secret not in all_data


def test_deletion_requires_confirmation_and_preserves_unmanaged_files_and_tables(private_client):
    pid = _project(private_client)
    workspace = Path(config.DATA_DIR) / "workspaces" / f"p{pid}"
    workspace.mkdir(parents=True)
    (workspace / "work.txt").write_text("delete me")
    outside = Path(config.DATA_DIR) / "operator-config"
    outside.write_text("keep me")
    (workspace / "link").symlink_to(outside)
    with Session(db.get_engine()) as session:
        session.execute(text("CREATE TABLE operator_data (value TEXT)"))
        session.execute(text("INSERT INTO operator_data VALUES ('keep me')"))
        session.commit()
    assert private_client.request("DELETE", "/api/private-instance", json={"confirmation": "yes"}).status_code == 400
    assert (workspace / "work.txt").exists()
    response = private_client.request("DELETE", "/api/private-instance",
                                      json={"confirmation": "DELETE PRIVATE INSTANCE"})
    assert response.status_code == 200, response.text
    assert response.json()["infrastructure_deleted"] is False
    assert outside.read_text() == "keep me"
    assert not list(workspace.iterdir())
    with Session(db.get_engine()) as session:
        for table in private_instance._tables():
            assert session.execute(select(table)).first() is None
        assert session.execute(text("SELECT value FROM operator_data")).scalar() == "keep me"
    assert private_client.get("/api/me").status_code == 410
    assert private_instance.deleted()


def test_delete_rejects_external_database_before_storage_cleanup(private_client):
    _project(private_client)
    with Session(db.get_engine()) as session:
        user = session.exec(select(db.User)).one()
    external = Path(config.DATA_DIR) / "not-the-instance.db"
    db.configure(f"sqlite:///{external}")
    db.init_db()
    with Session(db.get_engine()) as session:
        with pytest.raises(HTTPException) as raised:
            asyncio.run(private_instance.delete_instance(
                private_instance.DeleteIn(confirmation="DELETE PRIVATE INSTANCE"), user, session))
        assert raised.value.status_code == 409
    assert not private_instance.deleted()


@pytest.mark.parametrize("operation", ["export", "delete"])
def test_management_rejects_workspace_root_symlink(private_client, operation):
    pid = _project(private_client)
    outside = Path(config.DATA_DIR) / "operator-directory"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    directory = Path(config.DATA_DIR) / "workspaces"
    directory.mkdir()
    (directory / f"p{pid}").symlink_to(outside, target_is_directory=True)
    response = (private_client.get("/api/private-instance/export") if operation == "export" else
                private_client.request("DELETE", "/api/private-instance",
                                       json={"confirmation": "DELETE PRIVATE INSTANCE"}))
    assert response.status_code == 409
    assert (outside / "keep").read_text() == "keep"


def test_failed_storage_cleanup_keeps_database_for_retry(private_client, monkeypatch):
    pid = _project(private_client)
    sandbox = LocalSandbox()
    monkeypatch.setattr(sandbox, "run", AsyncMock(side_effect=RuntimeError("offline")))
    monkeypatch.setattr(private_instance, "get_sandbox", lambda: sandbox)
    response = private_client.request("DELETE", "/api/private-instance",
                                      json={"confirmation": "DELETE PRIVATE INSTANCE"})
    assert response.status_code == 503
    assert not private_instance.deleted()
    with Session(db.get_engine()) as session:
        assert session.get(db.Project, pid).archived_at is not None
        assert session.exec(select(db.User)).first() is not None


@pytest.mark.parametrize("operation", ["export", "delete"])
def test_management_rejects_live_turns(private_client, operation):
    pid = _project(private_client)
    with Session(db.get_engine()) as session:
        user = session.exec(select(db.User)).one()
        chat = session.exec(select(db.Chat)).one()
        bot = db.Bot(project_id=pid, name="Bot", handle="bot")
        session.add(bot)
        session.commit()
        session.add(db.Turn(bot_id=bot.id, chat_id=chat.id, requested_by=user.id))
        session.commit()
    response = (private_client.get("/api/private-instance/export") if operation == "export" else
                private_client.request("DELETE", "/api/private-instance",
                                       json={"confirmation": "DELETE PRIVATE INSTANCE"}))
    assert response.status_code == 409
    assert not private_instance.deleted()


def test_private_lifetime_uses_existing_idle_stop_without_starting_computers(private_client):
    pid = _project(private_client)
    with Session(db.get_engine()) as session:
        project = session.get(db.Project, pid)
        project.last_used_at = db.now() - timedelta(minutes=config.IDLE_MINUTES + 1)
        session.add(project)
        session.commit()
    sandbox = LocalSandbox()
    sandbox.stop = AsyncMock()
    sandbox.ensure = AsyncMock()
    idle._stopped.clear()
    asyncio.run(idle.stop_idle_projects(sandbox))
    sandbox.stop.assert_awaited_once_with(pid)
    sandbox.ensure.assert_not_awaited()
