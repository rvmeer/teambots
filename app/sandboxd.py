"""sandboxd: the only process with the Docker socket, offering a narrow API on project containers `tb-p<id>`.

On the same host as the app it has no network and listens on a Unix socket shared with the app alone:

    uvicorn app.sandboxd:app --uds /run/teambots/sandboxd.sock

On its own host (a sandbox VM, or a Hetzner server behind WireGuard) it listens on a private address over TLS,
and every call except /health needs `Authorization: Bearer $TB_SANDBOXD_TOKEN`:

    TB_SANDBOXD_LISTEN=10.60.1.5:8443 TB_SANDBOXD_TOKEN=... TB_SANDBOXD_TLS_CERT=... TB_SANDBOXD_TLS_KEY=... \
        python -m app.sandboxd
"""
import base64
import hmac
import os
from dataclasses import asdict
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .sandbox.docker import DockerDirectSandbox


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


class InterruptReq(_Req):
    bot_id: int = Field(gt=0)
    chat_id: int | None = Field(None, gt=0)


class RunReq(_Req):
    argv: list[str] = Field(min_length=1)
    stdin_b64: str = ""
    env: dict[str, str] = {}
    timeout: float = Field(60, gt=0, le=600)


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


class WriteReq(PathReq):
    data_b64: str


def create_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    sb = DockerDirectSandbox()
    token = os.environ.get("TB_SANDBOXD_TOKEN", "")

    if token:
        expected = f"Bearer {token}".encode()

        @app.middleware("http")
        async def require_token(request: Request, call_next):
            if request.url.path != "/health" and not hmac.compare_digest(
                    request.headers.get("authorization", "").encode(), expected):
                return JSONResponse({"detail": "niet toegestaan"}, status_code=401)
            return await call_next(request)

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

    @app.post("/stop")
    async def stop(req: _Req):
        await sb.stop(req.project_id)
        return {"ok": True}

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

    @app.post("/git")
    async def git(req: GitReq):
        if req.op == "push" and not req.branch:
            raise HTTPException(422, "branch is verplicht bij push")
        return asdict(await sb.git(req.project_id, req.op, req.repo, req.url, req.branch,
                                   base64.b64decode(req.auth_header_b64).decode()))

    @app.post("/read")
    async def read(req: PathReq):
        return {"data_b64": base64.b64encode(await files(sb.read_file(req.project_id, req.path))).decode()}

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

    return app


app = create_app()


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
