"""The TeamBots web app."""
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import agent, auth, config, db
from .api import admin, bots, chats, events, files, models, projects, scm

STATIC = Path(__file__).parent / "static"


class RevalidatedStatic(StaticFiles):
    """The browser asks every time (a cheap 304 via the ETag), so a release shows up without a hard refresh."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response
IDLE_CHECK_SECONDS = 600


async def _idle_loop():
    from .idle import stop_idle_projects
    from .sandbox import get_sandbox
    while True:
        await asyncio.sleep(IDLE_CHECK_SECONDS)
        try:
            await stop_idle_projects(get_sandbox())
        except Exception:
            logging.exception("idle check failed")


async def _send_memory_settings() -> None:
    """sandboxd keeps no state; after a restart it learns each project's memory from the app again."""
    from sqlmodel import Session, select
    from .sandbox import get_sandbox
    with Session(db.get_engine()) as session:
        rows = session.exec(select(db.Project).where(db.Project.memory_gb != 2)).all()
    for p in rows:
        try:
            await get_sandbox().set_memory(p.id, p.memory_gb)
        except Exception:
            logging.exception("could not set memory for project %s", p.id)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    app.state.loop = asyncio.get_running_loop()
    await _send_memory_settings()
    task = asyncio.create_task(_idle_loop())
    yield
    task.cancel()


def create_app() -> FastAPI:
    app = FastAPI(title="TeamBots", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
    app.state.auth_limiter = auth.RateLimiter(auth.AUTH_RATE_LIMIT)
    db.init_db()
    agent.abandon_unfinished_turns()
    app.include_router(auth.router)
    for module in (projects, admin, events, models, bots, chats, files, scm):
        app.include_router(module.router)

    def stop_archived(project_id: int) -> None:
        """Archive runs in a worker thread; the stop runs on the app's loop."""
        from .sandbox import get_sandbox
        loop = getattr(app.state, "loop", None)
        if loop is not None:
            async def stop_all():
                try:
                    await agent.stop_project_turns(project_id)
                    await get_sandbox().stop(project_id)
                except Exception:
                    logging.exception("could not stop archived project %s", project_id)
            asyncio.run_coroutine_threadsafe(stop_all(), loop)

    admin.on_archive[:] = [stop_archived]  # one app per process; tests create many

    @app.get("/healthz")
    def healthz():
        return "ok"

    @app.get("/api/config")
    def public_config():
        return {"dev_login": config.DEV_LOGIN}

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", RevalidatedStatic(directory=STATIC), name="static")

    return app


app = create_app()
