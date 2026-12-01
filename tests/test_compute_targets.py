"""Compute targets: where a project computer runs (app/sandbox/targets.py)."""
import asyncio
import json

import pytest

from app import config
from app.sandbox import targets as tg
from tests.helpers import setup_project

TARGETS = {"azure-sbx": {"label": "Azure sandbox-VM", "provider": "azure", "url": "https://10.60.1.5:8443/",
                         "token": "t" * 40, "bridge_url": "http://10.60.0.4:8091"},
           "hetzner-1": {"label": "Hetzner (EU)", "provider": "hetzner", "url": "https://10.99.0.2:8443",
                         "token": "u" * 40},
           "Bad Name": {"url": "https://x"}, "local": {"url": "https://x"}, "no-url": {}}


@pytest.fixture
def with_targets(monkeypatch):
    monkeypatch.setattr(config, "SANDBOX_BACKEND", "docker")
    monkeypatch.setenv("TB_SECRET_TEAMBOTS_COMPUTE_TARGETS", json.dumps(TARGETS))
    tg.targets.cache_clear()
    yield tg.targets()
    tg.targets.cache_clear()


def test_targets_from_secret(with_targets):
    assert list(with_targets) == ["local", "azure-sbx", "hetzner-1"]  # invalid names, local and no url skipped
    assert with_targets["azure-sbx"].url == "https://10.60.1.5:8443"
    assert all("token" not in c and "url" not in c for c in tg.choices())
    assert tg.bridge_url("azure-sbx", "http://172.30.0.1:8091") == "http://10.60.0.4:8091"
    assert tg.bridge_url("hetzner-1", "http://172.30.0.1:8091") == "http://172.30.0.1:8091"
    assert tg.bridge_url("local", "http://172.30.0.1:8091") == "http://172.30.0.1:8091"


def test_no_secret_means_only_local(monkeypatch):
    monkeypatch.setattr(config, "SANDBOX_BACKEND", "docker")
    monkeypatch.setattr(config, "KEYVAULT_URL", "")
    monkeypatch.delenv("TB_SECRET_TEAMBOTS_COMPUTE_TARGETS", raising=False)
    tg.targets.cache_clear()
    try:
        assert list(tg.targets()) == ["local"]
    finally:
        tg.targets.cache_clear()


class Fake:
    def __init__(self, name, calls):
        self.name, self.calls = name, calls

    async def ensure(self, project_id):
        self.calls.append((self.name, "ensure", project_id))

    async def read_file(self, project_id, path, shared=False):
        self.calls.append((self.name, "read", project_id, path))
        return b"x"


def test_router_sends_each_project_to_its_target(with_targets, monkeypatch):
    calls = []
    router = tg.TargetRouter(Fake("local", calls), make=lambda t: Fake(t.name, calls))
    monkeypatch.setattr(tg, "_target_from_db", lambda pid: {1: "local", 2: "hetzner-1"}.get(pid, "local"))
    asyncio.run(router.ensure(1))
    asyncio.run(router.ensure(2))
    assert asyncio.run(router.read_file(2, "a.txt")) == b"x"
    router.assign(1, "azure-sbx")
    asyncio.run(router.ensure(1))
    assert calls == [("local", "ensure", 1), ("hetzner-1", "ensure", 2), ("hetzner-1", "read", 2, "a.txt"),
                     ("azure-sbx", "ensure", 1)]
    assert not hasattr(router, "workspace")  # only what the backends offer
    router.assign(3, "gone")
    with pytest.raises(RuntimeError):
        asyncio.run(router.ensure(3))


def test_router_builds_real_remote_backends(with_targets):
    from app.sandbox.docker import DockerSandbox
    router = tg.TargetRouter(DockerSandbox("/tmp/x.sock"))
    b = router.backend("azure-sbx")
    assert isinstance(b, DockerSandbox) and b.url == "https://10.60.1.5:8443" and b.token == "t" * 40
    assert router.backend("azure-sbx") is b


def test_only_admins_move_a_project(login, monkeypatch):
    """The app keeps its local sandbox here; only the list of targets is faked."""
    from app.sandbox.local import LocalSandbox
    found = tg._parse(json.dumps(TARGETS))
    monkeypatch.setattr(tg, "targets", lambda: {"local": tg.Target("local", "Standaard")} | found)
    stopped = []

    async def stop(self, project_id):
        stopped.append(project_id)

    async def set_memory(self, project_id, gb):
        pass
    monkeypatch.setattr(LocalSandbox, "stop", stop)
    monkeypatch.setattr(LocalSandbox, "set_memory", set_memory)
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    admin = login("admin@ict.nl")
    assert a.get("/api/admin/compute-targets").status_code == 403
    assert [t["name"] for t in admin.get("/api/admin/compute-targets").json()] == ["local", "azure-sbx", "hetzner-1"]
    assert a.patch(f"/api/admin/projects/{pid}", json={"compute_target": "hetzner-1"}).status_code == 403
    assert admin.patch(f"/api/admin/projects/{pid}", json={"compute_target": "nope"}).status_code == 400
    r = admin.patch(f"/api/admin/projects/{pid}", json={"compute_target": "hetzner-1"})
    assert r.status_code == 200 and r.json()["compute_target"] == "hetzner-1" and stopped == [pid]
    assert [p["compute_target"] for p in admin.get("/api/admin/projects").json() if p["id"] == pid] == ["hetzner-1"]
    # the same target again: nothing stops
    assert admin.patch(f"/api/admin/projects/{pid}", json={"compute_target": "hetzner-1"}).status_code == 200
    assert stopped == [pid]
