"""The bridge between a coding agent in a project computer and the app.

A second HTTP server in the app process, reachable from the project containers only (published on the
tb-sandbox gateway, see deploy/sandbox-net.sh). It offers exactly two things, each behind a token that is
valid for one turn:

- POST /anthropic/v1/messages: a proxy to the AI Foundry with the app's managed identity, for Claude
  deployments only. The container never holds a Foundry key or an Entra token.
- POST /copilot/permission: the approval hook of a personal bot's Copilot CLI (copilot.py), same rules and card.
- POST /mcp: an MCP server (JSON over HTTP) with `approve`, Claude Code's permission prompt, which shows the
  usual approval card in the chat, and the bot's `scm_*` tools, which run with the DevOps token of whoever acts in the turn
  inside the app, the same way as for the other bots.
"""
import base64
import hashlib
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass

import asyncio
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlmodel import Session

from . import config, db, llm, telemetry, tools, trace

log = logging.getLogger(__name__)

PORT = int(os.environ.get("TB_BRIDGE_PORT", "8091"))
TOKEN_HOURS = 6  # a turn never runs this long; the token is revoked when the turn ends anyway
OWN_TOOLS = "mcp__teambots__"  # our MCP tools approve themselves where needed


@dataclass
class _Turn:
    turn_id: int
    cancel: asyncio.Event
    expires: float


_turns: dict[str, _Turn] = {}  # sha256(token) -> turn


def _key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue(turn_id: int, cancel: asyncio.Event) -> str:
    token = "tbt_" + secrets.token_urlsafe(32)
    _turns[_key(token)] = _Turn(turn_id, cancel, time.time() + TOKEN_HOURS * 3600)
    return token


def adopt(key: str, turn_id: int, cancel: asyncio.Event) -> None:
    """After an app restart: accept again the token a still running claude has (known only by its hash)."""
    _turns[key] = _Turn(turn_id, cancel, time.time() + TOKEN_HOURS * 3600)


def drop(key: str) -> None:
    _turns.pop(key, None)


def revoke(token: str) -> None:
    _turns.pop(_key(token), None)


def _turn(request: Request) -> _Turn:
    auth = request.headers.get("authorization", "")
    token = (request.headers.get("x-api-key") or request.headers.get("api-key")
             or (auth[7:] if auth.lower().startswith("bearer ") else ""))
    t = _turns.get(_key(token)) if token else None
    if t is None or t.expires < time.time():
        raise HTTPException(401, "invalid token")
    return t


def _context(session: Session, t: _Turn) -> tools.TurnContext:
    from .sandbox import get_sandbox
    turn = session.get(db.Turn, t.turn_id)
    bot = session.get(db.Bot, turn.bot_id)
    chat = session.get(db.Chat, turn.chat_id)
    project = session.get(db.Project, bot.project_id)
    telemetry.bind_turn(telemetry.turn_attributes(turn, bot, chat, project))
    return tools.TurnContext(turn, bot, chat, project, session.get(db.User, turn.requested_by), get_sandbox(),
                             session.get(db.User, turn.task_by) if turn.task_by else None)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.post("/anthropic/v1/messages")
async def messages(request: Request):
    turn_id = _turn(request).turn_id
    telemetry.trace.get_current_span().set_attribute("teambots.turn.id", turn_id)
    raw = await request.body()
    try:
        request_body = json.loads(raw)
        model = request_body.get("model", "")
    except (ValueError, AttributeError):
        raise HTTPException(400, "invalid body")
    allowed = {m.name for m in await llm.list_deployments() if m.format == "Anthropic"}
    if model not in allowed:
        raise HTTPException(403, f"model {model} is not available here")
    base = (os.environ.get("TB_LLM_BASE_URL") or config.FOUNDRY_ENDPOINT).rstrip("/")
    headers = await llm._auth_headers("x-api-key") | {"content-type": "application/json"}
    for h in ("anthropic-version", "anthropic-beta"):
        if request.headers.get(h):
            headers[h] = request.headers[h]
    client = llm._client(timeout=900)
    upstream = await client.send(client.build_request("POST", f"{base}/anthropic/v1/messages", content=raw,
                                                      headers=headers, params=request.query_params), stream=True)

    started, seen, size = time.monotonic(), [], 0

    async def body():
        nonlocal size
        error = ""
        try:
            async for chunk in upstream.aiter_bytes():  # decoded; content-encoding is not passed on
                if size < trace.RESPONSE_LIMIT:
                    seen.append(chunk)
                    size += len(chunk)
                yield chunk
        except BaseException as e:  # noqa: BLE001 - also a client that went away; recorded, then raised again
            error = str(e) or type(e).__name__
            raise
        finally:
            await upstream.aclose()
            await client.aclose()
            await asyncio.to_thread(_trace_call, turn_id, model, request_body, b"".join(seen), upstream.status_code,
                                    started, error)
    return StreamingResponse(body(), status_code=upstream.status_code,
                             media_type=upstream.headers.get("content-type", "application/json"))


def _trace_call(turn_id: int, model: str, body: dict, raw: bytes, status: int, started: float, error: str) -> None:
    """One model call of Claude Code, for the trace of its turn (trace.py). Never fails the request."""
    try:
        _trace_call_unsafe(turn_id, model, body, raw, status, started, error)
    except Exception:
        log.exception("could not trace a model call of turn %s", turn_id)


def _trace_call_unsafe(turn_id: int, model: str, body: dict, raw: bytes, status: int, started: float,
                       error: str) -> None:
    with Session(db.get_engine()) as session:
        turn = session.get(db.Turn, turn_id)
        chat = session.get(db.Chat, turn.chat_id) if turn else None
    if chat is None:
        return
    response, tokens = trace.anthropic_stream(raw)
    if status >= 400 and not error:
        error = f"HTTP {status}: {raw[:500].decode('utf-8', 'replace')}"
    system, messages, tool_defs, params = trace.anthropic_request(body)
    trace.record_llm_call(model=model, api="anthropic", system=system, messages=messages, tools=tool_defs,
                          params=params, response=response, started=started, error=error, tokens=tokens,
                          turn_id=turn_id, project_id=chat.project_id)


APPROVE_TOOL = {"name": "approve", "description": "Ask the person who gave the task for permission.",
                "inputSchema": {"type": "object", "properties": {"tool_name": {"type": "string"},
                                                                 "input": {"type": "object"}},
                                "required": ["tool_name"]}}


def _text(text: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": error}


async def _approval(session: Session, ctx: tools.TurnContext, t: _Turn, name: str, args: dict) -> str:
    """allow | deny | cancelled, using the same approval rules and card as the other bots."""
    from .agent import _ask_approval
    if not tools.needs_approval(session, ctx.bot, ctx.chat.id, name, args, ctx.requester.id, ctx.turn.voice):
        return "allow"
    decision = await _ask_approval(session, ctx, name, args, t.cancel)
    return "allow" if decision.startswith("allow") else decision


def _definitions(ctx: tools.TurnContext) -> list[dict]:
    """The app's own tools a coding agent gets besides approve: the project's browser and screen, reading other
    chats, DevOps when enabled, and the project's MCP servers that the person who acts may use (mcp_client.py)."""
    from . import mcp_client
    from .browser import BROWSER_DEFINITIONS
    from .chat_tools import CHAT_DEFINITIONS
    from .scm.tools import scm_definitions
    return (BROWSER_DEFINITIONS + CHAT_DEFINITIONS + scm_definitions(ctx.bot, ctx.project)
            + mcp_client.definitions(ctx.project.id, ctx.requester.id))


async def _call(session: Session, t: _Turn, name: str, args: dict) -> dict:
    ctx = _context(session, t)
    who = ctx.requester.name or ctx.requester.email
    if name == "approve":
        tool, tool_input = args.get("tool_name", ""), args.get("input") or {}
        if tool.startswith(OWN_TOOLS):
            return _text(json.dumps({"behavior": "allow", "updatedInput": tool_input}))
        decision = await _approval(session, ctx, t, tool, tool_input)
        if decision == "allow":
            return _text(json.dumps({"behavior": "allow", "updatedInput": tool_input}))
        return _text(json.dumps({"behavior": "deny", "message": f"Geweigerd door {who}; voer dit niet uit."
                                 if decision == "deny" else "De beurt is gestopt."}))
    if name not in {d["function"]["name"] for d in _definitions(ctx)}:
        return _text(f"onbekende tool: {name}", True)
    decision = await _approval(session, ctx, t, name, args)
    if decision != "allow":
        return _text(f"Geweigerd door {who}; voer dit niet uit." if decision == "deny" else "De beurt is gestopt.",
                     True)
    result = await tools.execute(ctx, name, args)
    if isinstance(result, tools.ToolImage):  # screenshots and rendered diagrams: the agent sees the image
        return {"content": [{"type": "text", "text": str(result)},
                            {"type": "image", "data": base64.b64encode(result.data).decode(),
                             "mimeType": result.media_type}], "isError": False}
    return _text(str(result))


@app.post("/copilot/permission")
async def copilot_permission(request: Request):
    """The Copilot CLI's preToolUse hook asks here (copilot.PERMISSION_HOOK). Our own MCP tools approve themselves in
    _call, like Claude Code's mcp__teambots__ tools; everything else goes through the usual approval rules."""
    t = _turn(request)
    body = await request.json()
    name, args = str(body.get("tool_name") or ""), body.get("input") or {}
    if body.get("mcp_server") == "teambots" or name.startswith("teambots"):
        return {"decision": "allow"}
    with Session(db.get_engine()) as session:
        ctx = _context(session, t)
        who = ctx.requester.name or ctx.requester.email
        decision = await _approval(session, ctx, t, name, args if isinstance(args, dict) else {"value": args})
    if decision == "allow":
        return {"decision": "allow"}
    return {"decision": "deny", "reason": f"Geweigerd door {who}; voer dit niet uit." if decision == "deny"
            else "De beurt is gestopt."}


@app.post("/mcp")
async def mcp(request: Request):
    t = _turn(request)
    msg = await request.json()
    method, params, id_ = msg.get("method", ""), msg.get("params") or {}, msg.get("id")
    if id_ is None:  # a notification
        return Response(status_code=202)
    with Session(db.get_engine()) as session:
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                      "capabilities": {"tools": {}}, "serverInfo": {"name": "teambots", "version": "1"}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            ctx = _context(session, t)
            result = {"tools": [APPROVE_TOOL] + [
                {"name": d["function"]["name"], "description": d["function"]["description"],
                 "inputSchema": d["function"]["parameters"]} for d in _definitions(ctx)]}
        elif method == "tools/call":
            result = await _call(session, t, params.get("name", ""), params.get("arguments") or {})
        else:
            return JSONResponse({"jsonrpc": "2.0", "id": id_,
                                 "error": {"code": -32601, "message": f"unknown method {method}"}})
    return JSONResponse({"jsonrpc": "2.0", "id": id_, "result": result})
