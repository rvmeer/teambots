"""Docker backend.

`DockerDirectSandbox` runs inside sandboxd, the only process with the Docker socket: one container
`tb-p<id>` with volume `tb-p<id>` per project. Image, limits, network and runtime come from sandboxd's
own environment, never from a request.

`DockerSandbox` is what the app uses: the same interface, forwarded to sandboxd over its Unix socket, or over
HTTPS with a bearer token when sandboxd runs on another host (TB_SANDBOXD_URL).
"""
import asyncio
import base64
import json
import logging
import os
import re
import tempfile
import time
from collections import defaultdict

import httpx

from .base import GIT_WORKER, SSH_KEY_LINE, ExecResult, FileEntry, SandboxBase, cpus_for_memory

log = logging.getLogger(__name__)

RUNNING_CACHE_SECONDS = 10
_running: dict[int, float] = {}  # project id -> when it was last seen running
_memory_gb: dict[int, int] = {}  # project id -> memory in GB, sent by the app (default 2)
_ensure_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)  # one docker run per project at a time
# Image per project from its devcontainer (app/devcontainer.py), sent by the app; "" is the standard image. A project
# missing here (sandboxd restarted) keeps the devcontainer image its container has until the app sends it again.
_images: dict[int, str] = {}
_registry_tokens: dict[int, str] = {}  # ACR refresh token per project, for docker pull (about 3 hours)
_pull_failed: dict[int, str] = {}  # project id -> devcontainer image that did not pull or start; runs the standard
_personal_running: dict[tuple[int, int], float] = {}  # (project id, user id) -> when last seen running
_personal_locks: dict[tuple[int, int], asyncio.Lock] = defaultdict(asyncio.Lock)


async def docker(args: list[str], stdin: bytes | None = None, timeout: float = 60,
                 env: dict[str, str] | None = None) -> ExecResult:
    proc = await asyncio.create_subprocess_exec(
        "docker", *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, env={**os.environ, **env} if env else None)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        out, _ = await proc.communicate()
        return ExecResult(out.decode("utf-8", "surrogateescape"), -1, True)
    return ExecResult(out.decode("utf-8", "surrogateescape"), proc.returncode)


def _name(project_id: int) -> str:
    project_id = int(project_id)
    if project_id <= 0:
        raise ValueError("ongeldig project")
    return f"tb-p{project_id}"


def _personal_name(project_id: int, user_id: int) -> str:
    """The personal computer of a person in a project (personal bots, besluit 031)."""
    user_id = int(user_id)
    if user_id <= 0:
        raise ValueError("ongeldige gebruiker")
    return f"{_name(project_id)}-u{user_id}"


def _image() -> str:
    return os.environ.get("TB_SANDBOX_IMAGE", "teambots-sandbox:latest")


def _devcontainer_prefix() -> str:
    """`<acr>/tb-devcontainer/`: the only repository sandboxd runs devcontainer images from. Empty: off."""
    return os.environ.get("TB_DEVCONTAINER_PREFIX", "").strip()


def _is_devcontainer(image: str, project_id: int | None = None) -> bool:
    """Whether image is a devcontainer image built by TeamBots, and (with project_id) one of that project."""
    prefix = _devcontainer_prefix()
    if not prefix or not image.startswith(prefix):
        return False
    m = re.fullmatch(r"p(\d+):[A-Za-z0-9._-]{1,128}", image[len(prefix):])
    return m is not None and (project_id is None or int(m.group(1)) == int(project_id))


def _wanted(project_id: int, current: str = "") -> str:
    """The image this project's computer should run. Unknown project: its current devcontainer image stays."""
    if project_id in _images:
        image = _images[project_id]
    else:
        image = current if _is_devcontainer(current, project_id) else ""
    if not image or _pull_failed.get(project_id) == image:
        return _image()
    return image


def _ssh_listen() -> str:
    """Address sshd in the project computer listens on (port 2222); empty: no sshd. Until the project pod has
    Tailscale (besluit 001) only for a test, e.g. 0.0.0.0, which the VM itself reaches on the container's address."""
    return os.environ.get("TB_SSH_LISTEN", "").strip()


# Runs as root in a one-off container with only the project's SSH volume (no network). stdin: the authorized_keys
# lines, already checked by sandboxd. Makes the project's host key once; prints JSON with the host's public key and
# whether a key was removed (then open sessions are closed).
_SSH_WRITER = r'''
import json, os, subprocess, sys
d = "/etc/tb-ssh"
os.chown(d, 0, 0); os.chmod(d, 0o755)
ak, hk = os.path.join(d, "authorized_keys"), os.path.join(d, "ssh_host_ed25519_key")
for p in (ak, hk, hk + ".pub", ak + ".tmp"):
    if os.path.islink(p):
        os.remove(p)
if not os.path.exists(hk):
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "teambots", "-f", hk], check=True)
os.chown(hk, 1000, 1000); os.chmod(hk, 0o600); os.chown(hk + ".pub", 0, 0); os.chmod(hk + ".pub", 0o644)
new = sys.stdin.read()
old = open(ak).read() if os.path.exists(ak) else ""
with open(ak + ".tmp", "w") as f:
    f.write(new)
os.chown(ak + ".tmp", 0, 0); os.chmod(ak + ".tmp", 0o644); os.replace(ak + ".tmp", ak)
removed = bool(set(old.splitlines()) - set(new.splitlines()))
print(json.dumps({"host_key": open(hk + ".pub").read().strip(), "removed": removed}))
'''


class DockerDirectSandbox(SandboxBase):
    def workspace(self, project_id: int) -> str:
        return "/workspace"

    def _run_args(self, project_id: int, image: str | None = None) -> list[str]:
        name = _name(project_id)
        gb = _memory_gb.get(project_id, 2)
        mem, cpus = f"{gb}g", str(cpus_for_memory(gb))
        # --init: tini as PID 1 reaps orphaned processes; under `sleep infinity` their zombies fill the pids limit.
        args = ["run", "-d", "--init", "--name", name, "--hostname", name, "--memory", mem, "--memory-swap", mem, "--cpus", cpus,
                "--pids-limit", "1024", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--network", os.environ.get("TB_SANDBOX_NETWORK", "tb-sandbox"),
                "-v", f"{name}:/workspace", "-v", f"{name}-ssh:/etc/tb-ssh:ro",
                "-v", f"{name}-vscode:/home/bot/.vscode-server", "--label", "teambots=1", "--restart", "no"]
        runtime = os.environ.get("TB_SANDBOX_RUNTIME", "")
        if runtime:
            args += ["--runtime", runtime]
        return args + [image or _image(), "sleep", "infinity"]

    def _personal_args(self, project_id: int, user_id: int) -> list[str]:
        """Like the project computer, with the same workspace volume, but its own container and its own homes for
        the Copilot CLI and Claude logins (volumes per person, so one login holds for all projects). No SSH or VS
        Code."""
        name, personal = _name(project_id), _personal_name(project_id, user_id)
        args = ["run", "-d", "--init", "--name", personal, "--hostname", personal, "--memory", "2g",
                "--memory-swap", "2g", "--cpus", "2", "--pids-limit", "512", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--network", os.environ.get("TB_SANDBOX_NETWORK", "tb-sandbox"),
                "-v", f"{name}:/workspace", "-v", f"tb-u{int(user_id)}-copilot:/home/bot/.copilot",
                "-v", f"tb-u{int(user_id)}-claude:/home/bot/.claude-personal",
                "--label", "teambots=1", "--label", f"tb-personal-of={name}", "--restart", "no"]
        runtime = os.environ.get("TB_SANDBOX_RUNTIME", "")
        if runtime:
            args += ["--runtime", runtime]
        return args + [_image(), "sleep", "infinity"]

    async def _ensure_personal(self, project_id: int, user_id: int) -> str:
        key, personal = (project_id, user_id), _personal_name(project_id, user_id)
        async with _personal_locks[key]:
            if time.monotonic() - _personal_running.get(key, -1e9) < RUNNING_CACHE_SECONDS:
                return personal
            state = await docker(["inspect", "-f", "{{.State.Running}} {{.Config.Image}}", personal], None, 30)
            running, image = (state.output.split() + ["", ""])[:2]
            if state.exit_code == 0 and running != "true" and image != _image():
                await docker(["rm", personal], None, 60)  # an older image: recreate, the volumes stay
                state = ExecResult("", 1)
            if state.exit_code != 0:
                r = await docker(self._personal_args(project_id, user_id), None, 120)
            elif running != "true":
                r = await docker(["start", personal], None, 60)
            else:
                r = ExecResult("", 0)
            if r.exit_code != 0:
                raise RuntimeError(f"kon je eigen computer niet starten: {r.output.strip()}")
            _personal_running[key] = time.monotonic()
        return personal

    async def run_personal(self, project_id, user_id, argv, stdin, env, timeout) -> ExecResult:
        personal = await self._ensure_personal(project_id, user_id)
        args = ["exec", "-i", "-w", "/workspace"]
        for k, v in env.items():
            args += ["-e", f"{k}={v}"]
        return await docker(args + [personal, *argv], stdin, timeout + 5)

    async def ensure(self, project_id: int) -> None:
        name = _name(project_id)
        async with _ensure_locks[project_id]:
            if time.monotonic() - _running.get(project_id, -1e9) < RUNNING_CACHE_SECONDS:
                return
            await self._ensure_unlocked(project_id, name)

    async def _ensure_unlocked(self, project_id: int, name: str) -> None:
        state = await docker(["inspect", "-f", "{{.State.Running}} {{.Config.Image}} {{.HostConfig.Init}}", name],
                             None, 30)
        running, image, init = (state.output.split() + ["", "", ""])[:3]
        if state.exit_code == 0 and running != "true" and (image != _wanted(project_id, image) or init != "true"):
            # A stopped computer from an older release or on another image: recreate it with the current image and
            # settings (the volume stays).
            await docker(["rm", name], None, 60)
            state = ExecResult("", 1)
        if state.exit_code != 0:
            wanted = _wanted(project_id, image)
            if wanted != _image() and not await self._pull(project_id, wanted):
                wanted = _image()
            r = await docker(self._run_args(project_id, wanted), None, 120)
            if r.exit_code != 0 and wanted != _image():
                log.warning("%s: devcontainer image did not start, standard image instead: %s", name,
                            r.output.strip()[-300:])
                _pull_failed[project_id] = wanted
                await docker(["rm", "-f", name], None, 60)
                r = await docker(self._run_args(project_id), None, 120)
            if r.exit_code != 0:
                raise RuntimeError(f"kon de projectcomputer niet starten: {r.output.strip()}")
            await self._start_sshd(name)
        elif running != "true":
            r = await docker(["start", name], None, 60)
            if r.exit_code != 0:
                raise RuntimeError(f"kon de projectcomputer niet starten: {r.output.strip()}")
            await self._start_sshd(name)
        _running[project_id] = time.monotonic()

    async def _start_sshd(self, name: str, restart: bool = False) -> None:
        """Start sshd in a running project computer when SSH is on (TB_SSH_LISTEN); tb-sshd itself does nothing
        without keys. restart: first close the listener and every open session (a key was removed)."""
        listen = _ssh_listen()
        if restart:
            await docker(["exec", "-u", "1000", name, "tb-sshd", "stop", "--sessions"], None, 30)
        if listen:
            r = await docker(["exec", "-u", "1000", name, "tb-sshd", "start", listen], None, 30)
            if r.exit_code != 0:
                log.warning("%s: sshd did not start: %s", name, r.output.strip()[-300:])

    async def set_ssh_keys(self, project_id: int, keys: list[str]) -> dict:
        """Write the members' public keys (authorized_keys lines) into the project's SSH volume, which the computer
        mounts read-only at /etc/tb-ssh. Works whether the computer runs or not; returns the host's public key."""
        if any(not SSH_KEY_LINE.match(k) for k in keys):
            raise ValueError("ongeldige SSH-sleutel")
        name = _name(project_id)
        run = ["run", "--rm", "-i", "--user", "0:0", "--cap-drop", "ALL", "--cap-add", "CHOWN", "--cap-add", "FOWNER",
               "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges", "--network", "none",
               "--pids-limit", "64", "--memory", "256m", "-v", f"{name}-ssh:/etc/tb-ssh", "--label", "teambots=1"]
        runtime = os.environ.get("TB_SANDBOX_RUNTIME", "")
        if runtime:
            run += ["--runtime", runtime]
        r = await docker(run + [_image(), "python3", "-c", _SSH_WRITER], "".join(k + "\n" for k in keys).encode(), 60)
        try:
            out = json.loads(r.output.strip().splitlines()[-1])
        except (ValueError, IndexError):
            out = None
        if r.exit_code != 0 or not isinstance(out, dict):
            raise RuntimeError(f"kon de SSH-sleutels niet schrijven: {r.output.strip()[-300:]}")
        running = await docker(["inspect", "-f", "{{.State.Running}}", name], None, 30)
        if running.exit_code == 0 and running.output.strip() == "true":
            await self._start_sshd(name, restart=bool(out.get("removed")) or not keys)
        return {"host_key": str(out.get("host_key", ""))}

    async def ssh_sessions(self, project_id: int) -> int:
        """Logged-in SSH sessions in the project computer; 0 when it does not run."""
        r = await docker(["exec", "-u", "1000", _name(project_id), "tb-sshd", "sessions"], None, 30)
        try:
            return int(r.output.strip()) if r.exit_code == 0 else 0
        except ValueError:
            return 0

    async def _pull(self, project_id: int, image: str) -> bool:
        """Make sure a devcontainer image is on this host: docker pull with the project's ACR token in a config of
        its own, removed afterwards. False (and noted) when that fails: the computer starts on the standard image."""
        if (await docker(["image", "inspect", "-f", "{{.Id}}", image], None, 30)).exit_code == 0:
            _pull_failed.pop(project_id, None)
            return True
        token = _registry_tokens.get(project_id, "")
        with tempfile.TemporaryDirectory(prefix="tb-pull-") as cfg:
            if token:
                auth = base64.b64encode(f"00000000-0000-0000-0000-000000000000:{token}".encode()).decode()
                with open(os.path.join(cfg, "config.json"), "w") as f:
                    json.dump({"auths": {image.split("/", 1)[0]: {"auth": auth}}}, f)
            r = await docker(["pull", "-q", image], None, 900, {"DOCKER_CONFIG": cfg})
        if r.exit_code != 0:
            log.warning("tb-p%s: could not pull %s: %s", project_id, image, r.output.strip()[-300:])
            _pull_failed[project_id] = image
            return False
        _pull_failed.pop(project_id, None)
        return True

    async def set_image(self, project_id: int, image: str, token: str = "") -> dict:
        """The project's devcontainer image (empty: the standard image), from the app. Pulled right away, so the
        restart onto it (idle.refresh_outdated_projects) is quick; the running computer is left alone."""
        if image and not _is_devcontainer(image, project_id):
            raise ValueError("image hoort niet bij dit project")
        if token:
            _registry_tokens[project_id] = token
        if _images.get(project_id) != image:
            _pull_failed.pop(project_id, None)
        _images[project_id] = image
        ok = await self._pull(project_id, image) if image else True
        return {"pulled": ok}

    async def set_memory(self, project_id: int, gb: int) -> None:
        """Remembered for when the container is created; a running or stopped one is updated in place.
        The CPUs follow the memory (cpus_for_memory)."""
        _memory_gb[project_id] = gb
        name = _name(project_id)
        if (await docker(["inspect", "-f", "{{.State.Running}}", name], None, 30)).exit_code == 0:
            mem = f"{gb}g"
            r = await docker(["update", "--memory", mem, "--memory-swap", mem, "--cpus", str(cpus_for_memory(gb)), name],
                             None, 60)
            if r.exit_code != 0:
                raise RuntimeError(f"kon het geheugen niet aanpassen: {r.output.strip()}")

    async def stop(self, project_id: int) -> None:
        """Stops the project computer and the personal computers of its members."""
        _running.pop(project_id, None)
        name = _name(project_id)
        for key in [k for k in _personal_running if k[0] == project_id]:
            _personal_running.pop(key, None)
        personal = (await docker(["ps", "-q", "--filter", f"label=tb-personal-of={name}"], None, 30)).output.split()
        await docker(["stop", "-t", "5", name, *personal], None, 60)

    async def outdated(self, project_id: int) -> bool:
        """Whether the project computer runs on an older image than the current one. A stopped one gets the new
        image on its next start (ensure); a running one only after a stop."""
        state = await docker(["inspect", "-f", "{{.State.Running}} {{.Config.Image}}", _name(project_id)], None, 30)
        running, image = (state.output.split() + ["", ""])[:2]
        return state.exit_code == 0 and running == "true" and image != _wanted(project_id, image)

    async def _git_worker(self, project_id, args, stdin) -> ExecResult:
        """A one-off container with the project's volume: the bots' processes cannot see the token."""
        name = _name(project_id)
        run = ["run", "--rm", "-i", "--init", "--user", "1000:1000", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--pids-limit", "256", "--memory", "1g", "--cpus", "1",
               "--network", os.environ.get("TB_SANDBOX_NETWORK", "tb-sandbox"), "-v", f"{name}:/workspace",
               "--label", "teambots=1"]
        runtime = os.environ.get("TB_SANDBOX_RUNTIME", "")
        if runtime:
            run += ["--runtime", runtime]
        run += [os.environ.get("TB_SANDBOX_IMAGE", "teambots-sandbox:latest"), "sh", "-c", GIT_WORKER, "tb-git", *args]
        return await docker(run, stdin, 620)

    async def _exec(self, project_id, argv, stdin, env, timeout) -> ExecResult:
        args = ["exec", "-i", "-w", "/workspace"]
        for k, v in env.items():
            args += ["-e", f"{k}={v}"]
        return await docker(args + [_name(project_id), *argv], stdin, timeout + 5)


def _is_loopback(url: str) -> bool:
    host = httpx.URL(url).host
    return host in ("localhost", "127.0.0.1", "::1")


class DockerSandbox:
    """The app's side: every call goes to sandboxd, local (Unix socket) or remote (url + token)."""

    def __init__(self, socket_path: str = "", *, url: str = "", token: str = "", ca: str = ""):
        if url and not token:
            raise ValueError("TB_SANDBOXD_TOKEN is verplicht bij een sandboxd op een andere host")
        if url and not url.startswith("https://") and not _is_loopback(url):
            raise ValueError("sandboxd op een andere host gaat alleen over https")
        self.socket_path, self.url, self.token, self.ca = socket_path, url.rstrip("/"), token, ca

    def _client(self, timeout: float) -> httpx.AsyncClient:
        if self.url:
            return httpx.AsyncClient(base_url=self.url, timeout=timeout, verify=self.ca or True,
                                     headers={"Authorization": f"Bearer {self.token}"})
        transport = httpx.AsyncHTTPTransport(uds=self.socket_path)
        return httpx.AsyncClient(transport=transport, base_url="http://sandboxd", timeout=timeout)

    # sandboxd restarts on a release that changes it: a call then finds no one on the socket for a few seconds.
    # Nothing was sent yet, so trying again is safe; a bot no longer stops with "Connection refused".
    CONNECT_RETRY_SECONDS = 90

    async def _post(self, path: str, body: dict, timeout: float = 120) -> dict:
        deadline, wait = asyncio.get_running_loop().time() + self.CONNECT_RETRY_SECONDS, 0.5
        while True:
            try:
                async with self._client(timeout) as c:
                    r = await c.post(path, json=body)
                break
            except httpx.ConnectError:
                if asyncio.get_running_loop().time() + wait > deadline:
                    raise
                log.warning("sandboxd not reachable, trying %s again in %.1f s", path, wait)
                await asyncio.sleep(wait)
                wait = min(wait * 2, 5)
        if r.status_code == 400:
            raise ValueError(r.json().get("detail", "ongeldig pad"))
        if r.status_code == 404:
            raise FileNotFoundError(r.json().get("detail", "niet gevonden"))
        r.raise_for_status()
        return r.json()

    async def ensure(self, project_id):
        await self._post("/ensure", {"project_id": project_id})

    async def outdated(self, project_id) -> bool:
        return bool((await self._post("/outdated", {"project_id": project_id}))["outdated"])

    async def stop(self, project_id):
        await self._post("/stop", {"project_id": project_id})

    async def set_memory(self, project_id, gb):
        await self._post("/memory", {"project_id": project_id, "gb": gb})

    async def set_image(self, project_id, image, token="") -> dict:
        return await self._post("/image", {"project_id": project_id, "image": image, "token": token}, 960)

    async def set_ssh_keys(self, project_id, keys) -> dict:
        return await self._post("/ssh_keys", {"project_id": project_id, "keys": keys})

    async def ssh_sessions(self, project_id) -> int:
        return int((await self._post("/ssh_sessions", {"project_id": project_id}, 60))["sessions"])

    async def interrupt(self, project_id, bot_id, chat_id=None):
        await self._post("/interrupt", {"project_id": project_id, "bot_id": bot_id, "chat_id": chat_id})

    async def exec_in_session(self, project_id, bot_id, command, env, timeout, chat_id=None) -> ExecResult:
        r = await self._post("/exec_session", {"project_id": project_id, "bot_id": bot_id, "chat_id": chat_id,
                                               "command": command, "env": env, "timeout": timeout}, timeout + 60)
        return ExecResult(**r)

    async def run_personal(self, project_id, user_id, argv, stdin, env, timeout) -> ExecResult:
        r = await self._post("/run_personal", {"project_id": project_id, "user_id": user_id, "argv": argv,
                                               "stdin_b64": base64.b64encode(stdin or b"").decode(), "env": env,
                                               "timeout": timeout}, timeout + 60)
        return ExecResult(**r)

    async def run(self, project_id, argv, stdin, env, timeout) -> ExecResult:
        r = await self._post("/run", {"project_id": project_id, "argv": argv,
                                      "stdin_b64": base64.b64encode(stdin or b"").decode(), "env": env,
                                      "timeout": timeout}, timeout + 60)
        return ExecResult(**r)

    async def git(self, project_id, op, repo, url, branch, auth_header) -> ExecResult:
        r = await self._post("/git", {"project_id": project_id, "op": op, "repo": repo, "url": url, "branch": branch,
                                      "auth_header_b64": base64.b64encode(auth_header.encode()).decode()}, 700)
        return ExecResult(**r)

    async def read_file(self, project_id, path, shared=False) -> bytes:
        r = await self._post("/read", {"project_id": project_id, "path": path, "shared": shared})
        return base64.b64decode(r["data_b64"])

    async def write_file(self, project_id, path, data) -> None:
        await self._post("/write", {"project_id": project_id, "path": path,
                                    "data_b64": base64.b64encode(data).decode()})

    async def list_files(self, project_id, path) -> list[FileEntry]:
        r = await self._post("/list", {"project_id": project_id, "path": path})
        return [FileEntry(**e) for e in r["entries"]]

    async def delete_file(self, project_id, path) -> None:
        await self._post("/delete", {"project_id": project_id, "path": path})

    def _ws(self, path: str):
        """A websocket to sandboxd: over TLS with the token when it runs on its own host, else the unix socket."""
        import websockets
        if self.url:
            import ssl
            from websockets.asyncio.client import connect
            ctx = ssl.create_default_context(cafile=self.ca or None) if self.url.startswith("https://") else None
            return connect("ws" + self.url[len("http"):] + path, ssl=ctx,
                           additional_headers={"Authorization": f"Bearer {self.token}"}, max_size=None, compression=None)
        return websockets.unix_connect(self.socket_path, f"ws://sandboxd{path}", max_size=None, compression=None)

    def screen(self, project_id: int):
        """A websocket to the project screen's VNC stream (sandboxd /vnc), as an async context manager."""
        return self._ws(f"/vnc/{int(project_id)}")

    def terminal(self, project_id: int, user_id: int):
        """A websocket to a user's terminal in the project computer (sandboxd /term), as an async context manager.
        Binary messages are keystrokes and output, text {"resize": [cols, rows]} resizes it."""
        return self._ws(f"/term/{int(project_id)}/{int(user_id)}")
