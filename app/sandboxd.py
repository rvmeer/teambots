"""sandboxd: the only process with the Docker socket, offering a narrow API on project containers `tb-p<id>`.

On the same host as the app it has no network and listens on a Unix socket shared with the app alone:

    uvicorn app.sandboxd:app --uds /run/teambots/sandboxd.sock

On its own host (a sandbox VM, or a Hetzner server behind WireGuard) it listens on a private address over TLS,
and every call except /health needs `Authorization: Bearer $TB_SANDBOXD_TOKEN`:

    TB_SANDBOXD_LISTEN=10.60.1.5:8443 TB_SANDBOXD_TOKEN=... TB_SANDBOXD_TLS_CERT=... TB_SANDBOXD_TLS_KEY=... \
        python -m app.sandboxd
"""
import asyncio
import base64
import hmac
import fcntl
import json
import os
import pty
import struct
import termios
from dataclasses import asdict
from typing import Literal

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .sandbox.base import SSH_KEY_LINE
from .sandbox.docker import DockerDirectSandbox, _name


class _Req(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: int = Field(gt=0, strict=True)


class SessionReq(_Req):
    bot_id: int = Field(gt=0)
    chat_id: int | None = Field(None, gt=0)
    command: str
    env: dict[str, str] = {}
    timeout: float = Field(60, gt=0, le=600)


class MemoryReq(_Req):
    gb: int = Field(ge=1, le=8)


class ImageReq(_Req):
    image: str = Field("", max_length=300)  # checked in DockerDirectSandbox.set_image: only the project's own
    token: str = Field("", max_length=8000)


class InterruptReq(_Req):
    bot_id: int = Field(gt=0)
    chat_id: int | None = Field(None, gt=0)


class SshKeysReq(_Req):
    keys: list[str] = Field(max_length=200)

    @field_validator("keys")
    @classmethod
    def _lines(cls, keys: list[str]) -> list[str]:
        if any(not SSH_KEY_LINE.match(k) for k in keys):
            raise ValueError("ongeldige SSH-sleutel")
        return keys


class RunReq(_Req):
    argv: list[str] = Field(min_length=1)
    stdin_b64: str = ""
    env: dict[str, str] = {}
    timeout: float = Field(60, gt=0, le=600)


class PersonalRunReq(RunReq):
    user_id: int = Field(gt=0, strict=True)


def _url_prefixes() -> list[str]:
    """Git hosts a token may be sent to; https only."""
    raw = os.environ.get("TB_SCM_URL_PREFIXES", "https://dev.azure.com/,https://github.com/")
    return [p.strip() for p in raw.split(",") if p.strip().startswith("https://")]


class GitReq(_Req):
    op: Literal["clone", "fetch", "push"]
    repo: str = Field(pattern=r"^[A-Za-z0-9._][A-Za-z0-9._ -]{0,99}$")
    url: str
    branch: str = Field("", pattern=r"^$|^[A-Za-z0-9._][A-Za-z0-9._/-]{0,199}$")
    auth_header_b64: str

    @field_validator("url")
    @classmethod
    def _allowed(cls, url: str) -> str:
        if not any(url.startswith(p) for p in _url_prefixes()) or any(c in url for c in " \n\r\t"):
            raise ValueError("git-URL hoort niet bij de provider")
        return url

    @field_validator("repo", "branch")
    @classmethod
    def _no_dots(cls, v: str) -> str:
        if ".." in v:
            raise ValueError("ongeldige naam")
        return v


class PathReq(_Req):
    path: str


class ReadReq(PathReq):
    shared: bool = False  # for a person in the app: refuses /workspace/.secrets (sandbox/base.py)


class WriteReq(PathReq):
    data_b64: str


class RequireToken:
    """ASGI middleware: every HTTP call and websocket except /health needs `Authorization: Bearer <token>`.
    Plain ASGI (not @app.middleware("http")) so the /vnc websocket is covered too."""

    def __init__(self, app, token: str):
        self.app, self.expected = app, f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and scope["path"] != "/health":
            auth = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(auth, self.expected):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body", "body": b'{"detail":"niet toegestaan"}'})
                return
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    sb = DockerDirectSandbox()
    token = os.environ.get("TB_SANDBOXD_TOKEN", "")

    if token:
        app.add_middleware(RequireToken, token=token)

    async def files(coro):
        try:
            return await coro
        except ValueError as e:
            raise HTTPException(400, str(e))
        except FileNotFoundError as e:
            raise HTTPException(404, str(e))

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/ensure")
    async def ensure(req: _Req):
        await sb.ensure(req.project_id)
        return {"ok": True}

    @app.post("/memory")
    async def memory(req: MemoryReq):
        await sb.set_memory(req.project_id, req.gb)
        return {"ok": True}

    @app.post("/image")
    async def image(req: ImageReq):
        try:
            return await sb.set_image(req.project_id, req.image, req.token)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/ssh_keys")
    async def ssh_keys(req: SshKeysReq):
        return await sb.set_ssh_keys(req.project_id, req.keys)

    @app.post("/ssh_sessions")
    async def ssh_sessions(req: _Req):
        return {"sessions": await sb.ssh_sessions(req.project_id)}

    @app.post("/stop")
    async def stop(req: _Req):
        await sb.stop(req.project_id)
        return {"ok": True}

    @app.post("/outdated")
    async def outdated(req: _Req):
        return {"outdated": await sb.outdated(req.project_id)}

    @app.post("/interrupt")
    async def interrupt(req: InterruptReq):
        await sb.interrupt(req.project_id, req.bot_id, req.chat_id)
        return {"ok": True}

    @app.post("/exec_session")
    async def exec_session(req: SessionReq):
        return asdict(await sb.exec_in_session(req.project_id, req.bot_id, req.command, req.env, req.timeout,
                                               req.chat_id))

    @app.post("/run")
    async def run(req: RunReq):
        return asdict(await sb.run(req.project_id, req.argv, base64.b64decode(req.stdin_b64) or None, req.env,
                                   req.timeout))

    @app.post("/run_personal")
    async def run_personal(req: PersonalRunReq):
        return asdict(await sb.run_personal(req.project_id, req.user_id, req.argv,
                                            base64.b64decode(req.stdin_b64) or None, req.env, req.timeout))

    @app.post("/git")
    async def git(req: GitReq):
        if req.op == "push" and not req.branch:
            raise HTTPException(422, "branch is verplicht bij push")
        return asdict(await sb.git(req.project_id, req.op, req.repo, req.url, req.branch,
                                   base64.b64decode(req.auth_header_b64).decode()))

    @app.post("/read")
    async def read(req: ReadReq):
        data = await files(sb.read_file(req.project_id, req.path, shared=req.shared))
        return {"data_b64": base64.b64encode(data).decode()}

    @app.post("/write")
    async def write(req: WriteReq):
        await files(sb.write_file(req.project_id, req.path, base64.b64decode(req.data_b64)))
        return {"ok": True}

    @app.post("/list")
    async def list_(req: PathReq):
        return {"entries": [asdict(e) for e in await files(sb.list_files(req.project_id, req.path))]}

    @app.post("/delete")
    async def delete(req: PathReq):
        await files(sb.delete_file(req.project_id, req.path))
        return {"ok": True}

    @app.websocket("/vnc/{project_id}")
    async def vnc(ws: WebSocket, project_id: int):
        """The project screen's VNC stream (sandbox/tb-browser vnc-pipe), for the app's viewer. Binary
        messages both ways; the app checks who may watch."""
        try:
            name = _name(project_id)
        except ValueError:
            await ws.close(1008)
            return
        await ws.accept()
        await relay_vnc(ws, name)

    @app.websocket("/term/{project_id}/{user_id}")
    async def term(ws: WebSocket, project_id: int, user_id: int):
        """A person's tmux session in the project computer, on a pty; the app checks who may open it."""
        try:
            name = _name(project_id)
        except ValueError:
            await ws.close(1008)
            return
        await ws.accept()
        await relay_terminal(ws, name, int(user_id))

    return app


async def relay_vnc(ws: WebSocket, container: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        "docker", "exec", "-i", container, "tb-browser", "vnc-pipe", stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)

    async def down():
        while chunk := await proc.stdout.read(65536):
            await ws.send_bytes(chunk)

    async def up():
        try:
            while True:
                data = await ws.receive_bytes()
                proc.stdin.write(data)
                await proc.stdin.drain()
        except (WebSocketDisconnect, KeyError, RuntimeError):
            pass

    tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        try:
            await ws.close()
        except RuntimeError:
            pass


app = create_app()


def _resize(fd: int, cols: int, rows: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


async def relay_terminal(ws: WebSocket, container: str, user_id: int) -> None:
    """`docker exec -it` on a pty we hold: tmux needs a real terminal for prompt, colours and resizing. The docker
    client passes window size changes on to the container. The tmux session (one per user) outlives the websocket."""
    master, slave = pty.openpty()
    _resize(master, 80, 24)
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker", "exec", "-it", "-u", "bot", "-w", "/workspace", "-e", "TERM=xterm-256color", container,
            "tmux", "new-session", "-A", "-s", f"tb-{user_id}", stdin=slave, stdout=slave, stderr=slave,
            start_new_session=True)
    finally:
        os.close(slave)
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def readable():
        try:
            data = os.read(master, 65536)
        except OSError:
            data = b""
        if not data:
            loop.remove_reader(master)
        queue.put_nowait(data)

    loop.add_reader(master, readable)

    async def down():
        while data := await queue.get():
            await ws.send_bytes(data)

    async def up():
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    return
                if msg.get("bytes"):
                    os.write(master, msg["bytes"])
                elif msg.get("text"):
                    try:
                        cols, rows = json.loads(msg["text"])["resize"]
                        _resize(master, max(1, min(int(cols), 1000)), max(1, min(int(rows), 1000)))
                    except (ValueError, KeyError, TypeError, OSError):
                        pass
        except (WebSocketDisconnect, KeyError, RuntimeError):
            pass

    tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        loop.remove_reader(master)
        if proc.returncode is None:
            proc.kill()  # only the docker client: tmux keeps the session
        await proc.wait()
        os.close(master)
        try:
            await ws.close()
        except RuntimeError:
            pass


def _listen_config() -> dict:
    """uvicorn settings for TCP mode; refuses to listen without a token, or without TLS off loopback."""
    host, _, port = os.environ.get("TB_SANDBOXD_LISTEN", "").rpartition(":")
    if not host or not port.isdigit():
        raise SystemExit("TB_SANDBOXD_LISTEN=<ip>:<poort> ontbreekt")
    if len(os.environ.get("TB_SANDBOXD_TOKEN", "")) < 32:
        raise SystemExit("TB_SANDBOXD_TOKEN (minstens 32 tekens) is verplicht als sandboxd op het netwerk luistert")
    if host in ("0.0.0.0", "::", "[::]"):
        raise SystemExit("luister op het private adres (VNet of WireGuard), niet op alle adressen")
    cert, key = os.environ.get("TB_SANDBOXD_TLS_CERT", ""), os.environ.get("TB_SANDBOXD_TLS_KEY", "")
    if not (cert and key) and host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("TB_SANDBOXD_TLS_CERT en TB_SANDBOXD_TLS_KEY zijn verplicht buiten loopback")
    cfg = {"host": host.strip("[]"), "port": int(port)}
    if cert and key:
        cfg |= {"ssl_certfile": cert, "ssl_keyfile": key}
    return cfg


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.sandboxd:app", **_listen_config())
