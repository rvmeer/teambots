"""SSH keys for the project computer (app/ssh_keys.py, sandboxd /ssh_keys, idle with SSH sessions)."""
import asyncio
import base64
import os
import struct
from datetime import timedelta

import pytest

from app import db, idle
from app import ssh_keys as sk
from app.sandbox import ExecResult
from app.sandbox.base import SSH_KEY_LINE
from tests.helpers import setup_project
from tests.test_sandboxd import fake_docker, sandboxd  # noqa: F401


def pubkey(kind="ssh-ed25519", comment="koen@laptop", body=None):
    name = kind.encode()
    blob = struct.pack(">I", len(name)) + name + struct.pack(">I", 32) + (body or os.urandom(32))
    return f"{kind} {base64.b64encode(blob).decode()} {comment}".strip()


@pytest.fixture
def written(monkeypatch):
    """What the app sends to the project computer (LocalSandbox stores nothing)."""
    calls = []
    from app.sandbox.local import LocalSandbox

    async def fake(self, project_id, keys):
        calls.append((project_id, list(keys)))
        return {"host_key": "ssh-ed25519 AAAAhost teambots"}
    monkeypatch.setattr(LocalSandbox, "set_ssh_keys", fake)
    return calls


def test_parse_accepts_public_keys_and_refuses_the_rest():
    key, comment, fp = sk.parse(pubkey())
    assert key.startswith("ssh-ed25519 ") and comment == "koen@laptop" and fp.startswith("SHA256:")
    assert "=" not in fp and len(fp) == 7 + 43
    for bad in ["", "hallo", 'command="rm -rf /" ' + pubkey(), "from=\"*\" " + pubkey(),
                "-----BEGIN OPENSSH PRIVATE KEY-----\nabc", "ssh-dss AAAAB3NzaC1kc3M= x",
                "ssh-ed25519 !!!notbase64", pubkey().replace("ssh-ed25519 ", "ecdsa-sha2-nistp256 ", 1)]:
        with pytest.raises(ValueError):
            sk.parse(bad)


def test_written_lines_have_no_options():
    line = sk.parse(pubkey())[0] + " tb-koen-k1"
    assert SSH_KEY_LINE.match(line)
    assert not SSH_KEY_LINE.match('command="x" ' + line)
    assert not SSH_KEY_LINE.match(line + "\nssh-ed25519 AAAA tb-x")
    assert not SSH_KEY_LINE.match(line + " extra")


def test_member_adds_key_everyone_sees_it_and_it_reaches_the_computer(login, written):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    r = b.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": pubkey(comment="b@laptop")})
    assert r.status_code == 200, r.text
    assert r.json()["label"] == "b@laptop" and r.json()["mine"]
    pid_sent, lines = written[-1]
    assert pid_sent == pid and len(lines) == 1 and all(SSH_KEY_LINE.match(x) for x in lines)
    listing = a.get(f"/api/projects/{pid}/ssh-keys").json()
    assert [k["owner"] for k in listing["keys"]] == ["b"] and not listing["keys"][0]["mine"]
    assert listing["host_key"].startswith("ssh-ed25519") and listing["host"] == f"tb-p{pid}"
    assert "AAAA" not in str(listing["keys"])  # the list shows fingerprints, not the keys


def test_duplicate_limit_and_outsider(login, written):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    key = pubkey()
    assert a.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": key}).status_code == 200
    assert a.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": key}).status_code == 409
    for _ in range(sk.MAX_PER_MEMBER - 1):
        assert a.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": pubkey()}).status_code == 200
    assert a.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": pubkey()}).status_code == 400
    outsider = login("x@ict.nl")
    assert outsider.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": pubkey()}).status_code == 404
    assert outsider.get(f"/api/projects/{pid}/ssh-keys").status_code == 404


def test_only_own_keys_or_owner_deletes(login, written):
    (a, b, c), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl", "c@ict.nl")
    kid = b.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": pubkey()}).json()["id"]
    assert c.delete(f"/api/projects/{pid}/ssh-keys/{kid}").status_code == 403
    assert a.delete(f"/api/projects/{pid}/ssh-keys/{kid}").status_code == 200  # owner
    assert written[-1] == (pid, [])
    kid = b.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": pubkey()}).json()["id"]
    assert b.delete(f"/api/projects/{pid}/ssh-keys/{kid}").status_code == 200


def test_removed_member_loses_access(login, written):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    a.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": pubkey()})
    b.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": pubkey()})
    assert len(written[-1][1]) == 2
    b_id = next(m["user_id"] for m in a.get(f"/api/projects/{pid}/members").json() if m["email"] == "b@ict.nl")
    assert a.delete(f"/api/projects/{pid}/members/{b_id}").status_code == 200
    assert len(written[-1][1]) == 1 and "tb-a-" in written[-1][1][0]
    assert len(a.get(f"/api/projects/{pid}/ssh-keys").json()["keys"]) == 1


def test_key_not_stored_when_the_computer_refuses(login, monkeypatch):
    from app.sandbox.local import LocalSandbox

    async def fail(self, project_id, keys):
        raise RuntimeError("kon de SSH-sleutels niet schrijven: boem")
    monkeypatch.setattr(LocalSandbox, "set_ssh_keys", fail)
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    r = a.post(f"/api/projects/{pid}/ssh-keys", json={"public_key": pubkey()})
    assert r.status_code == 502 and "boem" in r.text
    assert a.get(f"/api/projects/{pid}/ssh-keys").json()["keys"] == []


# sandboxd side


def test_sandboxd_writes_keys_in_a_one_off_container_without_network(sandboxd, fake_docker, monkeypatch):
    from app.sandbox import docker as docker_backend
    real, stdin_seen, runs = docker_backend.docker, [], []

    async def spy(args, stdin=None, timeout=60):
        if args[:1] == ["run"] and "--rm" in args:
            stdin_seen.append(stdin)
            runs.append(" ".join(args))
            return ExecResult('{"host_key": "ssh-ed25519 AAAAhost teambots", "removed": false}\n', 0)
        return await real(args, stdin, timeout)
    monkeypatch.setattr(docker_backend, "docker", spy)
    line = sk.parse(pubkey())[0] + " tb-a-k1"
    r = sandboxd.post("/ssh_keys", json={"project_id": 5, "keys": [line]})
    assert r.status_code == 200, r.text
    assert r.json()["host_key"].startswith("ssh-ed25519")
    assert stdin_seen == [(line + "\n").encode()]
    for part in ["--network none", "--cap-drop ALL", "--security-opt no-new-privileges", "-v tb-p5-ssh:/etc/tb-ssh",
                 "acr.example/teambots-sandbox:abc"]:
        assert part in runs[0], part
    assert "/workspace" not in runs[0] and line not in runs[0]


def test_sandboxd_refuses_key_lines_with_options(sandboxd, fake_docker):
    line = sk.parse(pubkey())[0] + " tb-a-k1"
    for bad in ['command="id" ' + line, line + "\n" + line, "ssh-ed25519 AAAA", ""]:
        assert sandboxd.post("/ssh_keys", json={"project_id": 5, "keys": [bad]}).status_code == 422, bad
    assert not [a for a in fake_docker if a[:1] == ["run"]]


def test_project_computer_mounts_ssh_volume_read_only(sandboxd, fake_docker):
    assert sandboxd.post("/ensure", json={"project_id": 7}).status_code == 200
    run = " ".join(next(a for a in fake_docker if a[0] == "run"))
    assert "-v tb-p7-ssh:/etc/tb-ssh:ro" in run and "-v tb-p7-vscode:/home/bot/.vscode-server" in run


def test_sshd_starts_only_when_listen_is_set(sandboxd, fake_docker, monkeypatch):
    sandboxd.post("/ensure", json={"project_id": 7})
    assert not [a for a in fake_docker if "tb-sshd" in a]
    from app.sandbox import docker as docker_backend
    docker_backend._running.clear()
    monkeypatch.setenv("TB_SSH_LISTEN", "0.0.0.0")
    fake_docker.clear()
    # stopped container: start + sshd
    async def stopped(args, stdin=None, timeout=60):
        fake_docker.append(args)
        if args[:1] == ["inspect"]:
            return ExecResult("false acr.example/teambots-sandbox:abc true\n", 0)
        return ExecResult("", 0)
    monkeypatch.setattr(docker_backend, "docker", stopped)
    sandboxd.post("/ensure", json={"project_id": 7})
    assert ["exec", "-u", "1000", "tb-p7", "tb-sshd", "start", "0.0.0.0"] in fake_docker


def test_ssh_sessions_endpoint(sandboxd, monkeypatch):
    from app.sandbox import docker as docker_backend

    async def fake(args, stdin=None, timeout=60):
        return ExecResult("2\n", 0) if "sessions" in args else ExecResult("", 1)
    monkeypatch.setattr(docker_backend, "docker", fake)
    assert sandboxd.post("/ssh_sessions", json={"project_id": 3}).json() == {"sessions": 2}


# idle


def test_idle_keeps_computer_with_ssh_session_running():
    stopped = []

    class FakeSandbox:
        sessions = 1

        async def stop(self, project_id):
            stopped.append(project_id)

        async def ssh_sessions(self, project_id):
            return self.sessions

        async def outdated(self, project_id):
            return True

    with db.Session(db.get_engine()) as s:
        u = db.User(oid="o2", tid="t", email="ssh@ict.nl")
        s.add(u); s.commit(); s.refresh(u)
        p = db.Project(name="ssh", owner_id=u.id, last_used_at=db.now() - timedelta(minutes=500))
        s.add(p); s.commit(); s.refresh(p)
        pid = p.id
    idle._stopped.clear()
    sb = FakeSandbox()
    asyncio.run(idle.stop_idle_projects(sb))
    assert pid not in stopped
    with db.Session(db.get_engine()) as s:
        assert db.naive_utc(s.get(db.Project, pid).last_used_at) > db.naive_utc(db.now() - timedelta(minutes=1))
    assert pid not in asyncio.run(idle.refresh_outdated_projects(sb))  # no new image while someone is logged in
    sb.sessions = 0
    assert pid in asyncio.run(idle.refresh_outdated_projects(sb))
