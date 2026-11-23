import asyncio

import pytest

from app.sandbox import docker as dsb
from tests.helpers import setup_project


@pytest.fixture
def claude_models(monkeypatch):
    monkeypatch.setenv("TB_MODELS", "gpt-4o,claude-opus-5-5,claude-sonnet-5-5")


def test_coding_bot_needs_a_claude_model(login, claude_models):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Coder", "model": "claude-opus-5-5", "kind": "coding"})
    assert r.status_code == 200 and (r.json()["kind"], r.json()["engine"]) == ("coding", "claude-code")
    bad = a.post(f"/api/projects/{pid}/bots", json={"name": "C2", "model": "gpt-4o", "kind": "coding"})
    assert bad.status_code == 400 and "Claude" in bad.json()["detail"]
    assert a.post(f"/api/projects/{pid}/bots", json={"name": "C3", "model": "gpt-4o", "kind": "x"}).status_code == 422
    chat = a.post(f"/api/projects/{pid}/bots", json={"name": "Dev", "model": "gpt-4o"}).json()
    assert (chat["kind"], chat["engine"]) == ("chat", "")
    coder = r.json()["id"]
    assert a.patch(f"/api/bots/{coder}", json={"model": "gpt-4o"}).status_code == 400


def test_only_admins_set_project_memory(login, monkeypatch):
    from app.sandbox.local import LocalSandbox
    calls = []

    async def fake(self, project_id, gb):
        calls.append((project_id, gb))
    monkeypatch.setattr(LocalSandbox, "set_memory", fake)
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    admin = login("admin@ict.nl")
    assert a.patch(f"/api/admin/projects/{pid}", json={"memory_gb": 4}).status_code == 403
    assert admin.patch(f"/api/admin/projects/{pid}", json={"memory_gb": 3}).status_code == 400
    r = admin.patch(f"/api/admin/projects/{pid}", json={"memory_gb": 4})
    assert r.status_code == 200 and calls == [(pid, 4)]
    assert [p["memory_gb"] for p in admin.get("/api/admin/projects").json() if p["id"] == pid] == [4]


def test_docker_sandbox_applies_memory(monkeypatch):
    seen = []

    async def fake_docker(argv, stdin, timeout):
        seen.append(argv)
        return dsb.ExecResult("", 1 if argv[0] == "inspect" else 0)
    monkeypatch.setattr(dsb, "docker", fake_docker)
    monkeypatch.setattr(dsb, "_memory_gb", {})
    sb = dsb.DockerDirectSandbox()
    asyncio.run(sb.set_memory(7, 8))  # no container yet: remembered for creation
    assert not any(a[0] == "update" for a in seen)
    args = sb._run_args(7)
    assert args[args.index("--memory") + 1] == "8g" and args[args.index("--memory-swap") + 1] == "8g"

    async def running(argv, stdin, timeout):
        seen.append(argv)
        return dsb.ExecResult("true", 0)
    monkeypatch.setattr(dsb, "docker", running)
    asyncio.run(sb.set_memory(7, 4))
    assert ["update", "--memory", "4g", "--memory-swap", "4g", "tb-p7"] in seen
