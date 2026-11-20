"""sandboxd: the only process with the Docker socket. It has no network and listens on a Unix socket
shared with the app alone, offering a narrow API on project containers `tb-p<id>`.

    uvicorn app.sandboxd:app --uds /run/teambots/sandboxd.sock
"""
import base64
from dataclasses import asdict

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .sandbox.docker import DockerDirectSandbox


class _Req(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: int = Field(gt=0, strict=True)


class SessionReq(_Req):
    bot_id: int = Field(gt=0)
    command: str
    env: dict[str, str] = {}
    timeout: float = Field(60, gt=0, le=600)


class InterruptReq(_Req):
    bot_id: int = Field(gt=0)


class RunReq(_Req):
    argv: list[str] = Field(min_length=1)
    stdin_b64: str = ""
    env: dict[str, str] = {}
    timeout: float = Field(60, gt=0, le=600)


class PathReq(_Req):
    path: str


class WriteReq(PathReq):
    data_b64: str


def create_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    sb = DockerDirectSandbox()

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

    @app.post("/stop")
    async def stop(req: _Req):
        await sb.stop(req.project_id)
        return {"ok": True}

    @app.post("/interrupt")
    async def interrupt(req: InterruptReq):
        await sb.interrupt(req.project_id, req.bot_id)
        return {"ok": True}

    @app.post("/exec_session")
    async def exec_session(req: SessionReq):
        return asdict(await sb.exec_in_session(req.project_id, req.bot_id, req.command, req.env, req.timeout))

    @app.post("/run")
    async def run(req: RunReq):
        return asdict(await sb.run(req.project_id, req.argv, base64.b64decode(req.stdin_b64) or None, req.env,
                                   req.timeout))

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
