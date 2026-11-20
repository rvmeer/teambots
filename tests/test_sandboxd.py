import asyncio
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import db, idle
from app.sandbox import ExecResult
from app.sandbox import docker as docker_backend


@pytest.fixture
def fake_docker(monkeypatch):
    calls = []
    state = {"exists": False}

    async def fake(args, stdin=None, timeout=60):
        calls.append(args)
        if args[:1] == ["inspect"]:
            return ExecResult("true\n" if state["exists"] else "", 0 if state["exists"] else 1)
        if args[:1] == ["run"]:
            state["exists"] = True
        return ExecResult("", 0)
    monkeypatch.setattr(docker_backend, "docker", fake)
    monkeypatch.setenv("TB_SANDBOX_IMAGE", "acr.example/teambots-sandbox:abc")
    monkeypatch.setenv("TB_SANDBOX_NETWORK", "tb-sandbox")
    docker_backend._running.clear()
    return calls


@pytest.fixture
def sandboxd(fake_docker):
    from app.sandboxd import create_app
    with TestClient(create_app()) as c:
        yield c


def test_ensure_args_contain_limits_and_network(sandboxd, fake_docker):
    assert sandboxd.post("/ensure", json={"project_id": 7}).status_code == 200
    run = next(a for a in fake_docker if a[0] == "run")
    joined = " ".join(run)
    for part in ["--name tb-p7", "--memory 2g", "--cpus 2", "--pids-limit 512", "--cap-drop ALL",
                 "--security-opt no-new-privileges", "--network tb-sandbox", "-v tb-p7:/workspace",
                 "--label teambots=1"]:
        assert part in joined, part
    assert run[-3:] == ["acr.example/teambots-sandbox:abc", "sleep", "infinity"]


def test_container_name_derived_from_int_id(sandboxd, fake_docker):
    assert sandboxd.post("/ensure", json={"project_id": "1; rm -rf /"}).status_code == 422
    assert sandboxd.post("/ensure", json={"project_id": 0}).status_code == 422
    assert sandboxd.post("/ensure", json={"project_id": -3}).status_code == 422
    assert not [a for a in fake_docker if a[0] == "run"]


def test_image_not_overridable_by_client(sandboxd, fake_docker):
    r = sandboxd.post("/ensure", json={"project_id": 1, "image": "evil:latest"})
    assert r.status_code == 422
    assert not any("evil:latest" in " ".join(a) for a in fake_docker)


def test_exec_runs_inside_project_container(sandboxd, fake_docker):
    r = sandboxd.post("/run", json={"project_id": 3, "argv": ["echo", "hi"], "stdin_b64": "", "env": {"A": "b"},
                                    "timeout": 5})
    assert r.status_code == 200
    ex = [a for a in fake_docker if a[0] == "exec"][-1]
    assert ex[:2] == ["exec", "-i"] and "tb-p3" in ex and ex[-2:] == ["echo", "hi"] and "A=b" in ex


def test_health(sandboxd):
    assert sandboxd.get("/health").json() == {"ok": True}


def test_idle_projects_are_stopped():
    stopped = []

    class FakeSandbox:
        async def stop(self, project_id):
            stopped.append(project_id)

    with db.Session(db.get_engine()) as s:
        u = db.User(oid="o", tid="t", email="a@ict.nl")
        s.add(u); s.commit(); s.refresh(u)
        old = db.Project(name="oud", owner_id=u.id, last_used_at=db.now() - timedelta(minutes=121))
        fresh = db.Project(name="vers", owner_id=u.id, last_used_at=db.now() - timedelta(minutes=5))
        never = db.Project(name="nooit", owner_id=u.id)
        s.add(old); s.add(fresh); s.add(never); s.commit(); s.refresh(old)
        old_id = old.id
    idle._stopped.clear()
    asyncio.run(idle.stop_idle_projects(FakeSandbox()))
    assert stopped == [old_id]
    asyncio.run(idle.stop_idle_projects(FakeSandbox()))
    assert stopped == [old_id]  # not stopped again while still idle
