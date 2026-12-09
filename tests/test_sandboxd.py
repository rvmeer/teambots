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
    docker_backend._personal_running.clear()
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
    for part in ["--name tb-p7", "--memory 2g", "--cpus 2", "--pids-limit 1024", "--cap-drop ALL",
                 "--security-opt no-new-privileges", "--network tb-sandbox", "-v tb-p7:/workspace",
                 "--label teambots=1", "--init"]:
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


def test_personal_computer_has_its_own_container_and_login(sandboxd, fake_docker):
    """Personal bots (besluit 031): the owner's own container, same workspace, Copilot login in a volume per person."""
    r = sandboxd.post("/run_personal", json={"project_id": 3, "user_id": 9, "argv": ["copilot", "-v"],
                                             "stdin_b64": "", "env": {}, "timeout": 5})
    assert r.status_code == 200
    run = " ".join(next(a for a in fake_docker if a[0] == "run"))
    for part in ["--name tb-p3-u9", "-v tb-p3:/workspace", "-v tb-u9-copilot:/home/bot/.copilot",
                 "-v tb-u9-claude:/home/bot/.claude-personal",
                 "--label tb-personal-of=tb-p3", "--cap-drop ALL", "--network tb-sandbox"]:
        assert part in run, part
    assert "tb-p3-ssh" not in run  # no SSH into someone's personal computer
    ex = [a for a in fake_docker if a[0] == "exec"][-1]
    assert "tb-p3-u9" in ex and "tb-p3" not in ex[:-2]
    assert sandboxd.post("/run_personal", json={"project_id": 3, "user_id": 0, "argv": ["x"]}).status_code == 422
    fake_docker.clear()
    sandboxd.post("/stop", json={"project_id": 3})  # stopping the project also stops its personal computers
    assert any(a[:1] == ["ps"] and "label=tb-personal-of=tb-p3" in a for a in fake_docker)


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


def test_git_runs_in_one_off_worker_container(sandboxd, fake_docker, monkeypatch):
    import base64
    seen_stdin = []
    from app.sandbox import docker as docker_backend
    real = docker_backend.docker

    async def spy(args, stdin=None, timeout=60):
        if args[:1] == ["run"] and "--rm" in args:
            seen_stdin.append(stdin)
        return await real(args, stdin, timeout)
    monkeypatch.setattr(docker_backend, "docker", spy)
    header = "Authorization: Bearer secret-token"
    r = sandboxd.post("/git", json={"project_id": 4, "op": "clone", "repo": "teambots",
                                    "url": "https://dev.azure.com/ictnv/P/_git/teambots", "branch": "",
                                    "auth_header_b64": base64.b64encode(header.encode()).decode()})
    assert r.status_code == 200, r.text
    run = [a for a in fake_docker if a[0] == "run" and "--rm" in a][-1]
    joined = " ".join(run)
    for part in ["--rm", "-i", "--cap-drop ALL", "--security-opt no-new-privileges", "--user 1000:1000",
                 "--network tb-sandbox", "-v tb-p4:/workspace", "acr.example/teambots-sandbox:abc"]:
        assert part in joined, part
    assert "secret-token" not in joined
    assert seen_stdin == [(header + "\n").encode()]


def test_git_rejects_foreign_url_and_bad_names(sandboxd):
    base = {"project_id": 4, "op": "push", "repo": "teambots", "url": "https://dev.azure.com/ictnv/P/_git/t",
            "branch": "main", "auth_header_b64": ""}
    for bad in [{"url": "https://evil.example/x"}, {"url": "http://dev.azure.com/x"}, {"repo": "../x"},
                {"url": "https://github.com.evil.example/x"}, {"url": "http://github.com/k/r.git"},
                {"branch": "-f"}, {"op": "rm"}]:
        assert sandboxd.post("/git", json={**base, **bad}).status_code in (400, 422), bad


def test_concurrent_ensure_creates_container_once(fake_docker, monkeypatch):
    from app.sandbox import docker as docker_backend
    real = docker_backend.docker

    async def slow(args, stdin=None, timeout=60):
        if args[:1] == ["run"]:
            await asyncio.sleep(0.2)
        return await real(args, stdin, timeout)
    monkeypatch.setattr(docker_backend, "docker", slow)
    sb = docker_backend.DockerDirectSandbox()

    async def both():
        await asyncio.gather(sb.ensure(9), sb.ensure(9))
    asyncio.run(both())
    assert len([a for a in fake_docker if a[0] == "run"]) == 1


def test_stopped_container_with_an_old_image_is_recreated(monkeypatch):
    """After a release, a project computer gets the new image at its next start; /workspace is a volume."""
    calls = []

    async def fake(args, stdin=None, timeout=60):
        calls.append(args)
        if args[:1] == ["inspect"]:
            return ExecResult("false acr.example/teambots-sandbox:old\n", 0)
        return ExecResult("", 0)
    monkeypatch.setattr(docker_backend, "docker", fake)
    monkeypatch.setenv("TB_SANDBOX_IMAGE", "acr.example/teambots-sandbox:new")
    docker_backend._running.clear()
    asyncio.run(docker_backend.DockerDirectSandbox().ensure(3))
    assert ["rm", "tb-p3"] in calls and any(c[0] == "run" for c in calls)
    assert not any(c[:1] == ["start"] for c in calls)


def test_stopped_container_without_init_is_recreated(monkeypatch):
    """Without an init as PID 1 zombies pile up until the pids limit is hit and Claude Code crashes."""
    calls = []

    async def fake(args, stdin=None, timeout=60):
        calls.append(args)
        if args[:1] == ["inspect"]:
            return ExecResult("false acr.example/teambots-sandbox:same <nil>\n", 0)
        return ExecResult("", 0)
    monkeypatch.setattr(docker_backend, "docker", fake)
    monkeypatch.setenv("TB_SANDBOX_IMAGE", "acr.example/teambots-sandbox:same")
    docker_backend._running.clear()
    asyncio.run(docker_backend.DockerDirectSandbox().ensure(3))
    assert ["rm", "tb-p3"] in calls and any(c[0] == "run" for c in calls)


def test_stopped_current_container_is_started(monkeypatch):
    calls = []

    async def fake(args, stdin=None, timeout=60):
        calls.append(args)
        if args[:1] == ["inspect"]:
            return ExecResult("false acr.example/teambots-sandbox:same true\n", 0)
        return ExecResult("", 0)
    monkeypatch.setattr(docker_backend, "docker", fake)
    monkeypatch.setenv("TB_SANDBOX_IMAGE", "acr.example/teambots-sandbox:same")
    docker_backend._running.clear()
    asyncio.run(docker_backend.DockerDirectSandbox().ensure(3))
    assert ["start", "tb-p3"] in calls and not any(c[0] in ("rm", "run") for c in calls)


def test_git_worker_runs_with_init(monkeypatch):
    calls = []

    async def fake(args, stdin=None, timeout=60):
        calls.append(args)
        return ExecResult("", 0)
    monkeypatch.setattr(docker_backend, "docker", fake)
    asyncio.run(docker_backend.DockerDirectSandbox()._git_worker(3, ["status"], None))
    assert "--init" in calls[0]


# --- sandboxd on its own host (TB_SANDBOXD_URL / TB_SANDBOXD_TOKEN) ---

TOKEN = "t" * 40


@pytest.fixture
def sandboxd_token(fake_docker, monkeypatch):
    monkeypatch.setenv("TB_SANDBOXD_TOKEN", TOKEN)
    from app.sandboxd import create_app
    with TestClient(create_app()) as c:
        yield c


def test_token_required_when_set(sandboxd_token, fake_docker):
    assert sandboxd_token.get("/health").status_code == 200
    assert sandboxd_token.post("/ensure", json={"project_id": 7}).status_code == 401
    assert sandboxd_token.post("/ensure", json={"project_id": 7},
                               headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert not [a for a in fake_docker if a[0] == "run"]
    r = sandboxd_token.post("/ensure", json={"project_id": 7}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200


def test_listen_config_refuses_unsafe(monkeypatch):
    from app.sandboxd import _listen_config
    monkeypatch.setenv("TB_SANDBOXD_LISTEN", "10.60.1.5:8443")
    monkeypatch.delenv("TB_SANDBOXD_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        _listen_config()  # no token
    monkeypatch.setenv("TB_SANDBOXD_TOKEN", TOKEN)
    with pytest.raises(SystemExit):
        _listen_config()  # no TLS off loopback
    monkeypatch.setenv("TB_SANDBOXD_LISTEN", "0.0.0.0:8443")
    monkeypatch.setenv("TB_SANDBOXD_TLS_CERT", "/c.pem")
    monkeypatch.setenv("TB_SANDBOXD_TLS_KEY", "/k.pem")
    with pytest.raises(SystemExit):
        _listen_config()  # all addresses
    monkeypatch.setenv("TB_SANDBOXD_LISTEN", "10.60.1.5:8443")
    assert _listen_config() == {"host": "10.60.1.5", "port": 8443, "ssl_certfile": "/c.pem", "ssl_keyfile": "/k.pem"}


def test_remote_client_needs_token_and_https():
    from app.sandbox.docker import DockerSandbox
    with pytest.raises(ValueError):
        DockerSandbox(url="https://10.60.1.5:8443")
    with pytest.raises(ValueError):
        DockerSandbox(url="http://10.60.1.5:8443", token=TOKEN)
    DockerSandbox(url="http://127.0.0.1:8443", token=TOKEN)


def test_remote_client_talks_to_sandboxd(fake_docker, monkeypatch):
    """The app's DockerSandbox over HTTP with the token reaches the real sandboxd app."""
    import httpx
    from app.sandbox.docker import DockerSandbox
    from app.sandboxd import create_app
    monkeypatch.setenv("TB_SANDBOXD_TOKEN", TOKEN)
    srv = create_app()
    sb = DockerSandbox(url="http://127.0.0.1:1", token=TOKEN)

    def client(timeout):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=srv), base_url=sb.url, timeout=timeout,
                                 headers={"Authorization": f"Bearer {sb.token}"})
    monkeypatch.setattr(sb, "_client", client)
    asyncio.run(sb.ensure(7))
    assert any(a[0] == "run" for a in fake_docker)
    sb.token = "wrong"
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(sb.stop(7))


def test_app_waits_for_a_restarting_sandboxd(tmp_path):
    """No one on the socket yet (sandboxd restarts on a release): the call is tried again until it is back."""
    import threading
    import time as _time
    import uvicorn
    from fastapi import FastAPI
    from app.sandbox.docker import DockerSandbox
    sock = str(tmp_path / "sandboxd.sock")
    api = FastAPI()

    @api.post("/stop")
    def stop():
        return {"ok": True}
    server = uvicorn.Server(uvicorn.Config(api, uds=sock, log_level="warning"))
    threading.Timer(1.0, server.run).start()  # comes up a second after the call
    start = _time.monotonic()
    asyncio.run(DockerSandbox(sock).stop(4))
    assert _time.monotonic() - start >= 0.9
    server.should_exit = True


def test_token_also_guards_the_vnc_websocket(sandboxd_token):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect) as e:
        with sandboxd_token.websocket_connect("/vnc/7"):
            pass
    assert e.value.code == 1008
