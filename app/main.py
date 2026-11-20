"""The TeamBots web app."""
from fastapi import FastAPI

from . import auth, db


def create_app() -> FastAPI:
    app = FastAPI(title="TeamBots", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.auth_limiter = auth.RateLimiter(auth.AUTH_RATE_LIMIT)
    db.init_db()
    app.include_router(auth.router)

    @app.get("/healthz")
    def healthz():
        return "ok"

    return app


app = create_app()
