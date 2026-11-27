"""How an agent finds the read-only API (api/v1.py) without being told: an OpenAPI spec, llms.txt, an API catalog
(RFC 9727), robots.txt that points to them, Link headers (RFC 8288/8631) and the same links in the HTML head.

All of these are public: they describe the API, not anyone's data. The API itself still needs the login.
"""
from functools import lru_cache

from fastapi import APIRouter, FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, PlainTextResponse

from .. import config
from ..auth import SESSION_COOKIE
from . import v1

router = APIRouter()

OPENAPI = "/api/v1/openapi.json"
LLMS = "/llms.txt"
CATALOG = "/.well-known/api-catalog"
DOCS = "/api/v1/docs"

# One Link header for the app's home page and every /api/v1 response, so an agent that lands anywhere finds the rest.
LINK = ", ".join([f'<{OPENAPI}>; rel="service-desc"; type="application/openapi+json"',
                  f'<{LLMS}>; rel="service-doc"; type="text/markdown"',
                  f'<{CATALOG}>; rel="api-catalog"; type="application/linkset+json"'])

DESCRIPTION = """Read-only JSON API for assistants: the state of a TeamBots project, and a person's notifications and
approvals, in one call. Only GET; approving, posting and changing stay in the app.

Sign in with the Microsoft login of the app; the API uses the same session cookie. Every item has a stable id
(q-, turn-, apr-, n- plus a number) that does not change when a text changes, a `url` (web page that opens the
chat) and an `api_url`. Times are ISO 8601 in UTC."""


@lru_cache(maxsize=1)
def spec() -> dict:
    doc = get_openapi(title="TeamBots read-only API", version="1", description=DESCRIPTION,
                      routes=v1.router.routes, servers=[{"url": config.PUBLIC_URL}] if config.PUBLIC_URL else None)
    doc.setdefault("components", {})["securitySchemes"] = {
        "session": {"type": "apiKey", "in": "cookie", "name": SESSION_COOKIE,
                    "description": "Session of the Microsoft login (/auth/login)"}}
    doc["security"] = [{"session": []}]
    for path in doc["paths"].values():
        for op in path.values():
            op.setdefault("responses", {}).update({
                "401": {"description": "Not signed in"},
                "404": {"description": "Not found, or not a member of the project"}})
    return doc


LLMS_TXT = f"""# TeamBots

> TeamBots lets a team work with AI bots in shared projects and chats. This read-only JSON API gives an assistant
> the state of a project, and a person's notifications and approvals, in one call. Only GET; approving, posting
> and changing stay in the app.

Sign in with the Microsoft login of the app (`/auth/login`); the API uses the same session cookie (`{SESSION_COOKIE}`).
Not signed in: 401. Not a member of the project: 404. Times are ISO 8601 in UTC (`2026-11-25T12:00:00Z`).

Every item (action, approval, notification) has the same fields: `id`, `type` (question, bot_task, approval,
mention), `status` (open or closed) with `outcome`, `title`, `summary`, `project`, `project_id`, `channel`,
`chat_id`, `message_id`, `since`, `from`, `from_type`, `bot`, `tool`, `waiting_on`, `waiting_on_type`,
`waiting_on_handle`, `url` and `api_url`. Ids are stable (`q-12` open question of a bot to a person, `turn-34` bot
busy with a task, `apr-5` approval, `n-78` notification) and do not change when a text changes. `url` is a web page
on the same path without `/api/v1` that opens the chat the item comes from.

## API

- [OpenAPI spec]({OPENAPI}): the full machine-readable description
- [Your projects](/api/v1/projects): ids and names
- [Project status](/api/v1/projects/{{projectId}}/status): `open_actions` and `pending_approvals`
- [Your notifications](/api/v1/me/notifications): unread mentions and approval cards over all projects; \
`?include_read=true` for all
- [Your approvals](/api/v1/me/approvals): approvals that wait for you over all projects
- [One item](/api/v1/projects/{{projectId}}/actions/{{id}}): also `approvals/{{id}}` and `notifications/{{id}}`; \
still there after it closed
- [Chats](/api/v1/projects/{{projectId}}/chats), [messages of a chat](/api/v1/projects/{{projectId}}/chats/{{chatId}}/messages), \
[search](/api/v1/projects/{{projectId}}/search?q=), [what waits for you](/api/v1/me/open-items), \
[bot tasks](/api/v1/projects/{{projectId}}/tasks), [pull requests](/api/v1/projects/{{projectId}}/pull-requests)

## MCP

- [MCP server](/mcp): streamable HTTP with the same data as read-only tools, for assistants such as Grok; \
`Authorization: Bearer <personal API key>` (made in the app)

## Optional

- [API catalog]({CATALOG}): RFC 9727 linkset
"""
DOCS_LINE = f"- [Swagger UI]({DOCS}): the same spec to read and try in a browser\n"

ROBOTS_TXT = f"""User-agent: *
Allow: /$
Allow: {LLMS}
Allow: {OPENAPI}
Allow: {CATALOG}
Disallow: /

# Machine-readable description of the read-only API (needs the login of the app)
# llms.txt: {LLMS}
# OpenAPI: {OPENAPI}
# API catalog: {CATALOG}
"""


@router.get(OPENAPI, include_in_schema=False)
def openapi():
    return JSONResponse(spec())


@router.get(LLMS, include_in_schema=False)
def llms_txt():
    text = LLMS_TXT + (DOCS_LINE if config.ENABLE_DOCS else "")
    return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")


@router.get("/robots.txt", include_in_schema=False)
def robots_txt():
    return PlainTextResponse(ROBOTS_TXT)


@router.get(CATALOG, include_in_schema=False)
def api_catalog():
    """RFC 9727: where the API is and what describes it."""
    base = config.PUBLIC_URL.rstrip("/")
    body = {"linkset": [{"anchor": f"{base}/api/v1",
                         "service-desc": [{"href": f"{base}{OPENAPI}", "type": "application/openapi+json"}],
                         "service-doc": [{"href": f"{base}{LLMS}", "type": "text/markdown"}]}]}
    return JSONResponse(body, media_type="application/linkset+json")


class LinkHeader:
    """Plain ASGI middleware (no BaseHTTPMiddleware, so the app's event streams pass untouched): the Link header on
    the home page and on every /api/v1 response."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else None
        if path != "/" and not (path or "").startswith("/api/v1/"):
            return await self.app(scope, receive, send)

        async def with_link(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), (b"link", LINK.encode())]}
            await send(message)
        await self.app(scope, receive, with_link)


def docs_page():
    """Swagger UI on the v1 spec only. In the browser of someone signed in, "Try it out" sends their session cookie
    (same origin), so it shows their own data; signed out it gets 401 like any other call."""
    return get_swagger_ui_html(openapi_url=OPENAPI, title="TeamBots read-only API",
                               swagger_ui_parameters={"supportedSubmitMethods": ["get"]})


def install(app: FastAPI) -> None:
    app.include_router(router)
    if config.ENABLE_DOCS:  # TB_ENABLE_DOCS, read when the app is made
        app.add_api_route(DOCS, docs_page, methods=["GET"], include_in_schema=False)
    app.add_middleware(LinkHeader)
