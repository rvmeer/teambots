"""The TeamBots web app."""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import agent, auth, db
from .api import admin, bots, chats, events, files, models, projects, scm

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


@asynccontextmanager
async def _lifespan(app: FastAPI):
    app.state.loop = asyncio.get_running_loop()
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
            asyncio.run_coroutine_threadsafe(get_sandbox().stop(project_id), loop)

    admin.on_archive[:] = [stop_archived]  # one app per process; tests create many

    @app.get("/healthz")
    def healthz():
        return "ok"

    return app


app = create_app()
