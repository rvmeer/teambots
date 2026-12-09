"""The TeamBots web app."""
import asyncio
import os
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import agent, auth, config, db, github_auth, oidc, private_instance, social_login, telemetry
from .api import (admin, bots, chats, claude_login, copilot_login, discovery, docs, events, files, mcp_servers,
                  knowledge, models, overview, project_secrets, projects, schedules, scm, screen, skills, ssh_keys,
                  terminal, tree, v1, voice)
from .mcp import keys as mcp_keys, oauth as mcp_oauth, server as mcp_server

STATIC = Path(__file__).parent / "static"
NOVNC = os.environ.get("TB_NOVNC_DIR", "/opt/novnc")
XTERM = os.environ.get("TB_XTERM_DIR", "/opt/xterm")
log = logging.getLogger(__name__)


class RevalidatedStatic(StaticFiles):
    """The browser asks every time (a cheap 304 via the ETag), so a release shows up without a hard refresh."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response
IDLE_CHECK_SECONDS = 600


async def _idle_loop():
    from .idle import refresh_outdated_projects, stop_idle_projects
    from .sandbox import get_sandbox
    while True:
        await asyncio.sleep(IDLE_CHECK_SECONDS)
        try:
            await stop_idle_projects(get_sandbox())
            await refresh_outdated_projects(get_sandbox())
        except Exception:
            log.exception("idle check failed")
        try:
            from . import devcontainer
            await devcontainer.check_all()
        except Exception:
            log.exception("devcontainer check failed")
        try:
            from .trace import purge_expired
            await asyncio.to_thread(purge_expired)
        except Exception:
            log.exception("trace purge failed")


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
            log.exception("could not set memory for project %s", p.id)


async def _resync_ssh_keys() -> None:
    """Rewrite the SSH keys of projects that have any, so a change sandboxd missed (a member left while it was
    restarting) is corrected."""
    from sqlmodel import Session, select
    from . import ssh_keys as sk
    with Session(db.get_engine()) as session:
        for pid in set(session.exec(select(db.SshKey.project_id)).all()):
            p = session.get(db.Project, pid)
            if p is not None and p.archived_at is None:
                await sk.sync_quietly(session, p)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    if app.state.gateway:
        yield
        return
    app.state.loop = asyncio.get_running_loop()
    await _send_memory_settings()
    app.state.ssh_resync = asyncio.create_task(_resync_ssh_keys())  # in the background: sandboxd may be restarting
    from . import devcontainer
    devcontainer.reset_interrupted()
    app.state.devcontainers = asyncio.create_task(devcontainer.check_all())  # sandboxd learns the images again
    agent.accept_turns()
    resumed = agent.resume_unfinished_turns()
    if resumed:
        log.info("resumed %s turns after a restart", resumed)
    docs.resume_waiting_asks()  # remarks whose next bot still waits for the one before it
    task = asyncio.create_task(_idle_loop())
    from . import workitems
    sync_task = asyncio.create_task(workitems.sync_loop())
    from .schedules import loop as planner_loop
    planner = asyncio.create_task(planner_loop())  # planned tasks; safe in more than one process (claim)
    from . import prwatch
    pr_watcher = asyncio.create_task(prwatch.loop())  # wakes bots when their PR is merged or its build fails
    bridge_server = None
    if os.environ.get("TB_BRIDGE") == "1":  # on the VM; the port is published on the tb-sandbox gateway only
        import uvicorn
        from . import bridge
        bridge_server = uvicorn.Server(uvicorn.Config(bridge.app, host="0.0.0.0", port=bridge.PORT,
                                                      log_level="warning"))
        bridge_task = asyncio.create_task(bridge_server.serve())
    yield
    # From here on running turns are left as they are: the next app process resumes them.
    agent.begin_shutdown()
    task.cancel()
    sync_task.cancel()
    planner.cancel()
    pr_watcher.cancel()
    if bridge_server is not None:
        bridge_server.should_exit = True
        await bridge_task


def create_app() -> FastAPI:
    from . import bridge
    app = FastAPI(title="TeamBots", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
    telemetry.setup(app, bridge.app)
    app.state.auth_limiter = auth.RateLimiter(auth.AUTH_RATE_LIMIT)
    mode = os.environ.get("TEAMBOTS_MODE", "instance")
    if mode not in ("instance", "gateway"):
        raise ValueError("TEAMBOTS_MODE moet instance of gateway zijn")
    app.state.gateway = mode == "gateway"
    app.state.home = os.environ.get("TB_GATEWAY") == "on"
    if app.state.gateway and app.state.home:
        raise ValueError("TB_GATEWAY=on vereist TEAMBOTS_MODE=instance, niet de oude gatewaymodus")
    if private_instance.enabled():
        if app.state.gateway or not private_instance.owner_email():
            raise ValueError("Een privé-instance vereist TB_PRIVATE_OWNER en TEAMBOTS_MODE=instance")
        private_instance.max_projects()
    oidc.providers()  # fail at startup on invalid operator configuration
    db.init_db()
    app.include_router(auth.router)
    app.include_router(social_login.router)
    app.include_router(oidc.router)
    if app.state.gateway or app.state.home:
        from . import fleet, gateway, gateway_tokens
        app.state.fleet = fleet.load()
        gateway_tokens.jwks()  # refuse to start without a valid signing key
        app.include_router(gateway.home_router if app.state.home and not app.state.gateway else gateway.router)
    if not app.state.gateway:
        agent.abandon_unfinished_turns()
        app.include_router(github_auth.router)
        app.include_router(private_instance.router)
        for module in (projects, project_secrets, mcp_servers, ssh_keys, admin, events, models, bots, chats, schedules,
                       copilot_login, claude_login, files, docs, scm, tree, screen, terminal, v1, voice, overview, skills, knowledge):
            if module is admin and private_instance.enabled():
                continue
            app.include_router(module.router)
        app.include_router(v1.pages)
        app.include_router(mcp_keys.router)
        app.include_router(mcp_server.router)
        app.include_router(mcp_oauth.router)
        discovery.install(app)
        from . import federation, gateway_tokens
        gateway_tokens.trusted_gateways()
        app.include_router(federation.router)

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
                    log.exception("could not stop archived project %s", project_id)
            asyncio.run_coroutine_threadsafe(stop_all(), loop)

    admin.on_archive[:] = [stop_archived]  # one app per process; tests create many

    @app.get("/healthz")
    def healthz():
        return "ok"

    @app.get("/api/config")
    def public_config():
        microsoft = ["microsoft"] if config.CLIENT_ID and config.TENANT_ID else []
        result = {"dev_login": config.DEV_LOGIN, "login_providers": microsoft + social_login.enabled()}
        providers = oidc.providers()
        if providers:
            result["oidc_providers"] = {key: p.label for key, p in providers.items()}
        if app.state.gateway or app.state.home:
            result["gateway"] = True
        if app.state.home:
            result["home"] = True
        if app.state.home or os.environ.get("TB_TRUSTED_GATEWAYS"):
            result["federation_access"] = True
        if private_instance.enabled():
            result["profile"] = "private"
        return result

    # The results page of a chat (plan docs/plans/chat-instellingen.md): a stable link that opens the app there.
    @app.get("/p/{project_id}/c/{chat_id}/resultaten", include_in_schema=False)
    def results_page(project_id: str, chat_id: int):
        from fastapi.responses import RedirectResponse
        return RedirectResponse(f"/?project={project_id}&chat={chat_id}&view=results", status_code=307)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    # Served from the root so the service worker's scope covers the whole app (installable PWA).
    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json",
                            headers={"Cache-Control": "no-cache"})

    app.mount("/static", RevalidatedStatic(directory=STATIC), name="static")
    # The VNC viewer for the project screen (app/api/screen.py), downloaded into the image (Dockerfile).
    if os.path.isdir(NOVNC):
        app.mount("/novnc", RevalidatedStatic(directory=NOVNC), name="novnc")
    # xterm.js for the terminal (app/api/terminal.py), downloaded into the image (Dockerfile).
    if os.path.isdir(XTERM):
        app.mount("/xterm", RevalidatedStatic(directory=XTERM), name="xterm")

    return app


app = create_app()
