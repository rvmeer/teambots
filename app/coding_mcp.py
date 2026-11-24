"""The TeamBots tools for coding bots, as an MCP server that Claude Code in the sandbox calls.

A coding bot runs Claude Code, which brings its own shell and file tools. The TeamBots tools that
need the app (knowledge base, memory, skills, secrets, routines, other bots, chats, the screen and
the protected git push) are offered here over MCP's streamable HTTP transport, stateless and JSON
only. Every run gets its own bearer token; it only works while that run is running, and it acts
for the person who started the run. Risky tools still need that person's approval: the call waits
for the approval card in the bot's chat.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import socket
import uuid
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from . import config
from .db import Approval, Bot, CodingRun, session
from .events import publish

log = logging.getLogger("teambots.coding_mcp")
router = APIRouter()
PATH = "/api/coding/mcp"
SERVER_NAME = "teambots"
PROTOCOL = "2025-06-18"
# Claude Code has its own Bash, Read, Write and Edit in the same sandbox.
SKIP = {"run_command", "write_file", "read_file"}
APPROVAL_POLL_S = 0.5


def token(run_id: int) -> str:
    mac = hmac.new(config.SECRET_KEY.encode(), f"coding-mcp:{run_id}".encode(), hashlib.sha256).hexdigest()
    return f"{run_id}.{mac[:40]}"


def base_url() -> str:
    """TB_CODING_MCP_URL with its host name resolved here, in the app: a sandbox under gVisor has no
    Docker DNS, so it could not look up a compose service name such as `app` itself."""
    url = config.CODING_MCP_URL.rstrip("/")
    parts = urlsplit(url)
    host = parts.hostname or ""
    try:
        ipaddress.ip_address(host)
        return url
    except ValueError:
        pass
    try:
        ip = socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
    except (OSError, IndexError):
        return url  # leave it to the sandbox
    netloc = ip + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def config_json(run_id: int) -> str:
    """The --mcp-config file for one run."""
    return json.dumps({"mcpServers": {SERVER_NAME: {
        "type": "http", "url": base_url() + PATH,
        "headers": {"Authorization": f"Bearer {token(run_id)}"}}}})


def _run_for(auth: str) -> tuple[CodingRun, Bot] | None:
    raw = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    run_id = raw.split(".", 1)[0]
    if not run_id.isdigit() or not hmac.compare_digest(raw, token(int(run_id))):
        return None
    with session() as s:
        run = s.get(CodingRun, int(run_id))
        bot = s.get(Bot, run.bot_id) if run else None
    if not (run and bot and bot.runner and run.status == "running"):
        return None
    return run, bot


def _spec(t: dict) -> dict:
    return {"name": t["function"]["name"], "description": t["function"]["description"],
            "inputSchema": t["function"]["parameters"]}


def builtin_specs() -> list[dict]:
    from . import agent
    return [_spec(t) for t in agent.BUILTIN_TOOLS + agent.HOME_TOOLS + agent.SCREEN_TOOLS
            if t["function"]["name"] not in SKIP]


async def tools_for(run: CodingRun, bot: Bot) -> tuple[list[dict], dict]:
    """The TeamBots tools plus the tools of the MCP servers attached to the bot or its project."""
    from . import agent
    _, mcp_map = await agent.build_tools(bot, _ctx(run, bot))
    specs = builtin_specs()
    names = {t["name"] for t in specs}
    for name, (srv, real) in mcp_map.items():
        if name not in names:
            t = next((x for x in await _server_tools(srv, run.requester_id) if x["name"] == real), None)
            if t:
                specs.append({"name": name, "description": t["description"][:1000], "inputSchema": t["parameters"]})
    return specs, mcp_map


async def _server_tools(srv, user_id: int) -> list[dict]:
    from . import mcp_client
    try:
        return await asyncio.wait_for(mcp_client.list_tools(srv, user_id), 20)
    except Exception:  # noqa: BLE001 - build_tools already left unreachable servers out
        return []


def _ctx(run: CodingRun, bot: Bot):
    from . import agent
    # A coding bot is personal like the Overview bot: the owner's sandbox, all their projects.
    return agent.Ctx(bot.id, run.requester_id, run.conversation_id, is_channel=False, depth=0,
                     team_id=bot.team_id, is_home=True)


async def _approved(run: CodingRun, bot: Bot, name: str, args: dict) -> bool:
    """Show an approval card in the bot's chat and wait for the answer (or for the run to end)."""
    with session() as s:
        a = Approval(conversation_id=run.conversation_id, bot_id=bot.id, message_id=0,
                     tool_call_id=f"mcp-{uuid.uuid4().hex[:16]}", tool_name=name, arguments=json.dumps(args),
                     requester_id=run.requester_id)
        s.add(a)
        s.commit()
        s.refresh(a)
    publish(run.conversation_id, "approval", id=a.id)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + config.CODING_APPROVAL_TIMEOUT_S
    while True:
        await asyncio.sleep(APPROVAL_POLL_S)
        with session() as s:
            a = s.get(Approval, a.id)
            r = s.get(CodingRun, run.id)
            if a.status != "pending":
                return a.status == "allowed"
            if r is None or r.status != "running" or loop.time() > deadline:
                a.status = "denied"
                s.add(a)
                s.commit()
                publish(run.conversation_id, "approval", id=a.id)
                return False


async def call_tool(run: CodingRun, bot: Bot, name: str, args: dict) -> dict:
    from . import agent
    specs, mcp_map = await tools_for(run, bot)
    if name not in {t["name"] for t in specs}:
        return _text(f"error: unknown tool {name}", True)
    ctx = _ctx(run, bot)
    if agent.needs_approval(bot, ctx, name, mcp_map, args) and not await _approved(run, bot, name, args):
        return _text("denied: the person did not approve this action", True)
    result = await agent.execute_tool(ctx, name, args, mcp_map)
    if result.startswith(agent.IMAGE_MARK):
        path, _, rest = result[len(agent.IMAGE_MARK):].partition("\n")
        try:
            with open(path, "rb") as f:
                data = base64.b64encode(f.read()).decode()
        except OSError as e:
            return _text(f"error: screenshot not readable: {e}", True)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        return {"content": [{"type": "image", "data": data, "mimeType": "image/jpeg"},
                            {"type": "text", "text": rest or "screenshot"}], "isError": False}
    return _text(result, result.startswith(("error:", "denied:")))


def _text(text: str, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _reply(rid, result=None, error: tuple[int, str] | None = None) -> dict:
    out = {"jsonrpc": "2.0", "id": rid}
    if error:
        out["error"] = {"code": error[0], "message": error[1]}
    else:
        out["result"] = result
    return out


async def _handle(msg: dict, run: CodingRun, bot: Bot) -> dict | None:
    method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if rid is None:  # a notification: nothing to answer
        return None
    if method == "initialize":
        return _reply(rid, {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                            "capabilities": {"tools": {"listChanged": False}},
                            "serverInfo": {"name": SERVER_NAME, "version": "1"}})
    if method == "ping":
        return _reply(rid, {})
    if method == "tools/list":
        return _reply(rid, {"tools": (await tools_for(run, bot))[0]})
    if method == "tools/call":
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return _reply(rid, error=(-32602, "arguments must be an object"))
        try:
            return _reply(rid, await call_tool(run, bot, str(params.get("name") or ""), args))
        except Exception as e:  # noqa: BLE001 - the model gets the error and can react to it
            log.exception("coding MCP tool %s failed", params.get("name"))
            return _reply(rid, _text(f"error: {e}", True))
    return _reply(rid, error=(-32601, f"method not found: {method}"))


@router.post(PATH)
async def mcp_post(request: Request):
    found = _run_for(request.headers.get("authorization", "")) if config.CODING_BOTS else None
    if not found:
        return JSONResponse({"error": "invalid or expired run token"}, status_code=401)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(_reply(None, error=(-32700, "parse error")), status_code=400)
    msgs = body if isinstance(body, list) else [body]
    if not all(isinstance(m, dict) for m in msgs):
        return JSONResponse(_reply(None, error=(-32600, "invalid request")), status_code=400)
    replies = [r for r in [await _handle(m, *found) for m in msgs] if r is not None]
    if not replies:
        return Response(status_code=202)
    return JSONResponse(replies if isinstance(body, list) else replies[0])


@router.get(PATH)
async def mcp_get():
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete(PATH)
async def mcp_delete():
    return Response(status_code=405, headers={"Allow": "POST"})
