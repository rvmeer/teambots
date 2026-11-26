"""MCP server for assistants such as Grok: streamable HTTP at /mcp, read-only tools over /api/v1.

Transport (MCP 2025-06-18 and 2025-03-26, streamable HTTP, stateless): a client POSTs one JSON-RPC message per
request and gets one JSON answer (application/json; no SSE stream, no session id). Notifications get 202. GET and
DELETE on /mcp give 405: the server never sends messages of its own.

Security, in the order a request meets it:
1. Origin: a request from a browser carries an Origin header; it must be in TB_MCP_ALLOWED_ORIGINS (or the app's own
   origin), so a web page can not drive the server through someone's browser (DNS rebinding). Requests without
   Origin (servers, apps) pass this step.
2. Rate limit per client IP for requests without a valid key, so keys can not be guessed.
3. Credential: an API key (`Authorization: Bearer tbk_...`, or `X-API-Key`; keys.py) or an OAuth access token
   (`Bearer tbo_...`; oauth.py): known, not revoked, not expired. Without one: 401 with a WWW-Authenticate header
   that points to the OAuth metadata (RFC 9728), so a client like Grok can start the OAuth flow.
4. Rate limit per key (TB_MCP_RATE_PER_MINUTE, default 60).
5. Per tool: the key's scope must allow the tool's scope, and the person must be a member of the project.
6. Every string of a result goes through redact.py, so a token pasted in a chat does not leave the server.
Every request that reaches step 2 or further is written to McpAudit (key, person, IP, method, tool, arguments
without secrets, outcome, duration).

Without the Key Vault secret `teambots-mcp-key-pepper` the server answers 503.
"""
import asyncio
import inspect
import json
import logging
import os
import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError
from sqlmodel import Session

from .. import config, db
from . import keys, oauth
from .redact import redact, redact_all
from .tools import TOOLS

log = logging.getLogger("teambots.mcp")
router = APIRouter()

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26")  # newest first
SERVER_INFO = {"name": "teambots", "title": "TeamBots", "version": "1"}
INSTRUCTIONS = ("TeamBots: chats of people and bots per project. Start with projects_list for the project ids. "
                "my_open_items tells what waits for the person whose key this is. With write access, chat_post posts a "
                "message as that person (@handle gives a bot a task).")
MAX_BODY = 64 * 1024
ARGS_LOG_LIMIT = 1000


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


class _Limiter:
    def __init__(self):
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, limit: int, window: float = 60.0) -> bool:
        now, q = time.monotonic(), self.hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    def clear(self) -> None:
        self.hits.clear()


limiter = _Limiter()


def allowed_origins() -> set[str]:
    extra = {o.strip().rstrip("/") for o in os.environ.get("TB_MCP_ALLOWED_ORIGINS", "").split(",") if o.strip()}
    return extra | {config.PUBLIC_URL.rstrip("/")}


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _audit(request: Request, *, outcome: str, method: str = "", tool: str = "", arguments=None, detail: str = "",
           key: "db.ApiKey | db.OAuthGrant | None" = None, started: float | None = None) -> None:
    args = ""
    if arguments:
        args = redact(json.dumps(arguments, ensure_ascii=False, default=str))
        args = args if len(args) <= ARGS_LOG_LIMIT else args[:ARGS_LOG_LIMIT] + "…"
    is_grant = isinstance(key, db.OAuthGrant)
    row = db.McpAudit(api_key_id=key.id if key and not is_grant else None,
                      oauth_grant_id=key.id if is_grant else None, user_id=key.user_id if key else None, ip=_ip(request),
                      method=method[:60], tool=tool[:60], arguments=args, outcome=outcome, detail=redact(detail)[:500],
                      duration_ms=int((time.monotonic() - started) * 1000) if started else 0)
    log.info("mcp %s %s %s key=%s grant=%s user=%s ip=%s", outcome, method, tool, row.api_key_id, row.oauth_grant_id,
             row.user_id, row.ip)
    try:
        with Session(db.get_engine(), expire_on_commit=False) as s:
            s.add(row)
            s.commit()
    except Exception:  # noqa: BLE001 - the audit must not take the server down; the log line still has it
        log.exception("mcp audit write failed")


def _error(id_, code: int, message: str, status: int = 200, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}, status_code=status,
                        headers=headers)


def _result(id_, result: dict) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": id_, "result": result})


def _tool_error(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": True}


def _bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-api-key", "").strip()


def _unauthorized_headers() -> dict:
    return {"WWW-Authenticate": oauth.challenge_header()}


def _credential(session: Session, token: str):
    """An active API key or OAuth grant for this token, or None."""
    if token.startswith("tbo_"):
        return oauth.lookup_access(session, token)
    return keys.lookup(session, token)


@router.get("/mcp", include_in_schema=False)
@router.delete("/mcp", include_in_schema=False)
def not_offered():
    return Response(status_code=405, headers={"Allow": "POST"})


@router.post("/mcp", include_in_schema=False)
async def mcp(request: Request):
    started = time.monotonic()
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") not in allowed_origins():
        _audit(request, outcome="forbidden_origin", detail=origin)
        return _error(None, -32600, "Origin niet toegestaan", 403)
    if not keys.configured():
        return _error(None, -32603, "De MCP-server is niet ingericht", 503)
    version = request.headers.get("mcp-protocol-version")
    if version and version not in PROTOCOL_VERSIONS:
        return _error(None, -32600, f"Niet ondersteunde MCP-Protocol-Version: {version}", 400)

    token = _bearer(request)
    with Session(db.get_engine()) as session:
        key = _credential(session, token) if token else None
        if key is None:
            if not limiter.allow("ip:" + _ip(request), _int_env("TB_MCP_AUTH_FAILURES_PER_MINUTE", 10)):
                return _error(None, -32000, "Te veel verzoeken", 429, {"Retry-After": "60"})
            _audit(request, outcome="unauthorized", detail="geen key" if not token else "onbekende, ingetrokken of "
                                                                                       "verlopen key")
            return _error(None, -32001, "Log in via OAuth of gebruik een API-key (Authorization: Bearer ...)", 401,
                          _unauthorized_headers())
        user = session.get(db.User, key.user_id)
        if user is None:
            return _error(None, -32001, "Geldige API-key nodig", 401, _unauthorized_headers())
        kind = "grant" if isinstance(key, db.OAuthGrant) else "key"
        if not limiter.allow(f"{kind}:{key.id}", _int_env("TB_MCP_RATE_PER_MINUTE", 60)):
            _audit(request, outcome="rate_limited", key=key)
            return _error(None, -32000, "Te veel verzoeken voor deze key, probeer het over een minuut opnieuw", 429,
                          {"Retry-After": "60"})
        key.last_used_at = db.now()
        session.add(key)
        session.commit()
        session.refresh(key)
        session.refresh(user)

        body = await request.body()
        if len(body) > MAX_BODY:
            _audit(request, outcome="invalid", detail="te groot", key=key)
            return _error(None, -32600, "Verzoek te groot", 413)
        try:
            msg = json.loads(body)
        except ValueError:
            _audit(request, outcome="invalid", detail="geen JSON", key=key)
            return _error(None, -32700, "Ongeldige JSON", 400)
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            _audit(request, outcome="invalid", detail="geen JSON-RPC 2.0-bericht", key=key)
            return _error(None, -32600, "Eén JSON-RPC 2.0-bericht per verzoek", 400)
        method, id_ = msg.get("method"), msg.get("id")
        if not isinstance(method, str):  # a response to us; we never ask anything
            return Response(status_code=202)
        if "id" not in msg:  # a notification (initialized, cancelled)
            return Response(status_code=202)
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            return _error(id_, -32602, "params moet een object zijn")

        if method == "initialize":
            wanted = params.get("protocolVersion")
            _audit(request, outcome="ok", method=method, key=key, started=started)
            return _result(id_, {"protocolVersion": wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                                 "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER_INFO,
                                 "instructions": INSTRUCTIONS})
        if method == "ping":
            return _result(id_, {})
        if method == "tools/list":
            _audit(request, outcome="ok", method=method, key=key, started=started)
            return _result(id_, {"tools": [t.definition() for t in TOOLS.values() if keys.allows(key.scope, t.scope)]})
        if method == "tools/call":
            return await _call(request, session, key, user, id_, params, started)
        _audit(request, outcome="invalid", method=method, detail="onbekende methode", key=key)
        return _error(id_, -32601, f"Onbekende methode: {method}")


def _via(session: Session, key) -> dict:
    """How a message posted through MCP is labelled (Message.meta.via): set here from the credential, never taken
    from the client."""
    if isinstance(key, db.OAuthGrant):
        from sqlmodel import select
        client = session.exec(select(db.OAuthClient).where(db.OAuthClient.client_id == key.client_id)).first()
        return {"source": "mcp", "credential": "oauth", "client": client.name if client else "OAuth-app",
                "grant_id": key.id}
    return {"source": "mcp", "credential": "api_key", "client": key.name or "API-key", "key_id": key.id}


async def _call(request: Request, session: Session, key, user: db.User, id_, params: dict,
                started: float) -> JSONResponse:
    name, arguments = params.get("name"), params.get("arguments") or {}
    tool = TOOLS.get(name) if isinstance(name, str) else None

    def audit(outcome: str, detail: str = "") -> None:
        _audit(request, outcome=outcome, method="tools/call", tool=str(name or ""), arguments=arguments,
               detail=detail, key=key, started=started)

    if tool is None:
        audit("invalid", "onbekende tool")
        return _error(id_, -32602, f"Onbekende tool: {name}")
    if not keys.allows(key.scope, tool.scope):
        audit("denied", f"scope {key.scope} is niet genoeg voor {tool.scope}")
        return _result(id_, _tool_error(f"Deze key (scope {key.scope}) mag {name} niet gebruiken."))
    if not isinstance(arguments, dict):
        audit("invalid", "arguments is geen object")
        return _error(id_, -32602, "arguments moet een object zijn")
    try:
        args = tool.args.model_validate(arguments)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(str(x) for x in err['loc']) or 'arguments'}: {err['msg']}"
                             for err in e.errors())
        audit("invalid", problems)
        return _result(id_, _tool_error(f"Ongeldige argumenten: {problems}"))
    if tool.scope == "write" and not limiter.allow(f"write:{type(key).__name__}:{key.id}",
                                                   _int_env("TB_MCP_WRITES_PER_MINUTE", 10)):
        audit("rate_limited", "te veel schrijfacties")
        return _result(id_, _tool_error("Te veel berichten achter elkaar; probeer het over een minuut opnieuw."))
    try:
        out = tool.run(session, user, args, _via(session, key))
        if inspect.isawaitable(out):
            out = await asyncio.wait_for(out, timeout=30)
    except HTTPException as e:
        audit("denied" if e.status_code in (401, 403, 404) else "error", str(e.detail))
        return _result(id_, _tool_error(str(e.detail)))
    except asyncio.TimeoutError:
        audit("error", "time-out")
        return _result(id_, _tool_error("Dat duurde te lang; probeer het opnieuw."))
    except Exception:  # noqa: BLE001 - never show a stack trace or internals to the client
        log.exception("mcp tool %s failed", name)
        audit("error", "interne fout")
        return _result(id_, _tool_error("Er ging iets mis in TeamBots."))
    data = redact_all(json.loads(json.dumps(out, default=str)))
    audit("ok")
    return _result(id_, {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                         "structuredContent": data, "isError": False})
