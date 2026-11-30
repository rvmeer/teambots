"""TeamBots as an MCP client: the project's bots use external MCP servers (besluit 027).

A project owner adds a server under Instellingen > MCP-servers (app/api/mcp_servers.py). Every server runs in
the project computer, never in the app: a stdio server is started for each call by CLIENT (below), which speaks
JSON-RPC to it over stdin/stdout; an http server is called from there too. So a server's credentials (a project
secret, /workspace/.secrets/<name>.env) stay on the project computer, like everything else the bots use.

Chatbots get the enabled tools as ordinary tools named `mcp__<server>__<tool>` (tools.definitions); coding bots get
the same tools through the bridge's MCP server (bridge._definitions), so approvals, the owner filter, masking and
the audit (db.McpCall) are the same for both. A tool marked "read" runs without approval, "write" asks like
run_command does. A server with owner_only offers its tools only in turns where its owner is the one who acts.
"""
import json
import re
import shlex
import time
from typing import Optional

from sqlmodel import Session, select

from . import db

PREFIX = "mcp__"
SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,19}$")
LIST_TIMEOUT = 180  # a first `npx -y ...` downloads the server
CALL_TIMEOUT = 300
MAX_TOOLS = 80  # per turn, over all servers
RESULT_LIMIT = 20_000
DESCRIPTION_LIMIT = 1000
MARK = "TBMCP:"

# Runs inside the project computer with `python3 -I -c`. Request (JSON on stdin): transport, argv | url + headers,
# secret_file, op ("list" | "call"), tool, arguments, timeout. Prints one line MARK + JSON: {"ok": result} or
# {"error": text}. The secret's KEY=value lines become the env of a stdio server and fill ${KEY} in http headers;
# they are never printed. A stdio server's stderr is dropped (it may log secrets), except its last lines on a failure.
CLIENT = r'''
import json, os, queue, shlex, subprocess, sys, threading, time, urllib.request, urllib.error
MARK = "TBMCP:"
req = json.loads(sys.stdin.read())
deadline = time.monotonic() + float(req.get("timeout") or 120)
INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "teambots", "version": "1"}}

def done(obj):
    print(MARK + json.dumps(obj)); sys.stdout.flush(); os._exit(0)

def secret_env():
    path = req.get("secret_file") or ""
    if not path:
        return {}
    try:
        lines = open(path).read().splitlines()
    except OSError:
        done({"error": "geheim niet gevonden: " + path})
    env = {}
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        try:
            env[k.strip()] = " ".join(shlex.split(v)) if v else ""
        except ValueError:
            env[k.strip()] = v
    return env

def fill(text, env):
    for k, v in env.items():
        text = text.replace("${" + k + "}", v)
    return text

def stdio(env):
    full = dict(os.environ); full.update(env)
    try:
        p = subprocess.Popen(req["argv"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=full, start_new_session=True)
    except OSError as e:
        done({"error": "kon de server niet starten: " + str(e)})
    lines, err = queue.Queue(), []
    def read_out():
        for l in iter(p.stdout.readline, b""):
            lines.put(l)
        lines.put(None)
    def read_err():
        for l in iter(p.stderr.readline, b""):
            err.append(l.decode("utf-8", "replace"))
            del err[:-20]
    threading.Thread(target=read_out, daemon=True).start()
    threading.Thread(target=read_err, daemon=True).start()
    def stop():
        try:
            os.killpg(p.pid, 9)
        except OSError:
            pass
    def send(msg):
        p.stdin.write((json.dumps(msg) + "\n").encode()); p.stdin.flush()
    def rpc(id_, method, params):
        send({"jsonrpc": "2.0", "id": id_, "method": method, "params": params})
        while True:
            left = deadline - time.monotonic()
            try:
                line = lines.get(timeout=max(0.01, left)) if left > 0 else None
            except queue.Empty:
                line = None
            if line is None:
                stop()
                tail = "".join(err[-5:]).strip()[-800:]
                done({"error": ("de server stopte" if p.poll() is not None else "time-out") + (": " + tail if tail else "")})
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("id") == id_ and "method" not in msg:
                if "error" in msg:
                    stop(); done({"error": str((msg["error"] or {}).get("message") or msg["error"])[:2000]})
                return msg.get("result") or {}
            if "method" in msg and "id" in msg:  # a request from the server (ping, roots/list): answer it
                send({"jsonrpc": "2.0", "id": msg["id"], "result": {}} if msg["method"] == "ping" else
                     {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "not supported"}})
    rpc(1, "initialize", INIT)
    send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    try:
        return work(rpc)
    finally:
        stop()

def http(env):
    url = req["url"]
    headers = {k: fill(v, env) for k, v in (req.get("headers") or {}).items()}
    state = {}
    def post(msg):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers}
        if state.get("session"):
            h["Mcp-Session-Id"] = state["session"]
        if state.get("version"):
            h["MCP-Protocol-Version"] = state["version"]
        r = urllib.request.Request(url, data=json.dumps(msg).encode(), headers=h, method="POST")
        try:
            resp = urllib.request.urlopen(r, timeout=max(1, deadline - time.monotonic()))
        except urllib.error.HTTPError as e:
            done({"error": "HTTP %s: %s" % (e.code, e.read(500).decode("utf-8", "replace"))})
        except (urllib.error.URLError, OSError) as e:
            done({"error": "niet bereikbaar: " + str(getattr(e, "reason", e))})
        state["session"] = resp.headers.get("Mcp-Session-Id") or state.get("session")
        return resp
    def rpc(id_, method, params):
        resp = post({"jsonrpc": "2.0", "id": id_, "method": method, "params": params})
        if "text/event-stream" in (resp.headers.get("Content-Type") or ""):
            data = []
            for raw in resp:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("data:"):
                    data.append(line[5:].strip())
                elif not line and data:
                    msg = json.loads("\n".join(data)); data = []
                    if msg.get("id") == id_ and "method" not in msg:
                        break
            else:
                done({"error": "geen antwoord van de server"})
        else:
            msg = json.loads(resp.read() or b"{}")
        if "error" in msg:
            done({"error": str((msg["error"] or {}).get("message") or msg["error"])[:2000]})
        return msg.get("result") or {}
    init = rpc(1, "initialize", INIT)
    state["version"] = init.get("protocolVersion") or INIT["protocolVersion"]
    post({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return work(rpc)

def work(rpc):
    if req["op"] == "list":
        tools, cursor, n = [], None, 2
        while True:
            res = rpc(n, "tools/list", {"cursor": cursor} if cursor else {})
            tools += res.get("tools") or []
            cursor, n = res.get("nextCursor"), n + 1
            if not cursor or n > 20:
                return tools
    return rpc(2, "tools/call", {"name": req["tool"], "arguments": req.get("arguments") or {}})

env = secret_env()
done({"ok": stdio(env) if req["transport"] == "stdio" else http(env)})
'''


def fn_name(server: str, tool: str) -> str:
    """The tool's name for the models: letters, digits, _ and -, at most 64 characters."""
    return (PREFIX + server + "__" + re.sub(r"[^A-Za-z0-9_-]", "_", tool))[:64]


def _workspace(sandbox, project_id: int) -> str:
    return sandbox.workspace(project_id) if hasattr(sandbox, "workspace") else "/workspace"


async def _run(sandbox, server: db.McpServer, op: str, tool: str = "", arguments: dict | None = None,
               timeout: float = CALL_TIMEOUT) -> dict:
    """Runs CLIENT in the project computer; returns {"ok": ...} or {"error": ...}."""
    ws = _workspace(sandbox, server.project_id)
    req = {"transport": server.transport, "argv": server.argv, "url": server.url, "headers": server.headers or {},
           "secret_file": f"{ws}/.secrets/{server.secret}.env" if server.secret else "", "op": op, "tool": tool,
           "arguments": arguments or {}, "timeout": timeout}
    r = await sandbox.run(server.project_id, ["python3", "-I", "-c", CLIENT], json.dumps(req).encode(), {},
                          timeout + 15)
    line = next((x for x in reversed(r.output.splitlines()) if x.startswith(MARK)), None)
    if line is None:
        return {"error": "time-out" if r.timed_out else f"geen antwoord (exit {r.exit_code}): {r.output[-500:]}"}
    return json.loads(line[len(MARK):])


async def refresh(sandbox, server: db.McpServer) -> None:
    """tools/list into server.tools, keeping the team's choices per tool. A new tool is enabled; it is "read" only
    when the server marks it read-only, so a tool that may change something asks for approval."""
    res = await _run(sandbox, server, "list", timeout=LIST_TIMEOUT)
    server.tools_at = db.now()
    if "error" in res:
        server.error = str(res["error"])[:1000]
        return
    old = {t["name"]: t for t in server.tools or []}
    out, seen = [], set()
    for t in res["ok"]:
        name = str(t.get("name") or "")
        fn = fn_name(server.name, name)
        if not name or fn in seen:
            continue
        seen.add(fn)
        prev = old.get(name, {})
        read_only = bool((t.get("annotations") or {}).get("readOnlyHint"))
        out.append({"name": name, "fn": fn, "description": str(t.get("description") or "")[:DESCRIPTION_LIMIT],
                    "input_schema": t.get("inputSchema") or {"type": "object", "properties": {}},
                    "read_only_hint": read_only, "enabled": prev.get("enabled", True),
                    "access": prev.get("access", "read" if read_only else "write")})
    server.tools, server.error = out, ""


def _servers(session: Session, project_id: int, user_id: Optional[int]) -> list[db.McpServer]:
    """The project's servers this person may use now: enabled, and not someone else's private one."""
    rows = session.exec(select(db.McpServer).where(db.McpServer.project_id == project_id,
                                                   db.McpServer.enabled == True)  # noqa: E712
                        .order_by(db.McpServer.name)).all()
    return [s for s in rows if not s.owner_only or s.owner_id == user_id]


def _schema(schema: dict) -> dict:
    schema = dict(schema or {})
    schema["type"] = "object"
    schema.setdefault("properties", {})
    return schema


def definitions(project_id: int, user_id: Optional[int]) -> list[dict]:
    """Function definitions (the format of tools.BASE_TOOLS) of the external tools this person may use."""
    out = []
    with Session(db.get_engine()) as session:
        for s in _servers(session, project_id, user_id):
            for t in s.tools or []:
                if t.get("enabled") and len(out) < MAX_TOOLS:
                    desc = f"[MCP-server {s.name}] {t.get('description') or t['name']}"
                    out.append({"type": "function", "function": {"name": t["fn"], "description": desc,
                                                                 "parameters": _schema(t.get("input_schema"))}})
    return out


def find(session: Session, project_id: int, user_id: Optional[int], fn: str) -> tuple[db.McpServer, dict] | None:
    for s in _servers(session, project_id, user_id):
        for t in s.tools or []:
            if t["fn"] == fn and t.get("enabled"):
                return s, t
    return None


def approval_policy(name: str, project_id: Optional[int]) -> Optional[str]:
    """"never" for a tool the team marked read, else "default" (approval unless the bot auto-approves)."""
    if not name.startswith(PREFIX):
        return None
    if project_id is None:
        return "default"
    with Session(db.get_engine()) as session:
        for s in session.exec(select(db.McpServer).where(db.McpServer.project_id == project_id)):
            for t in s.tools or []:
                if t["fn"] == name:
                    return "never" if t.get("access") == "read" else "default"
    return "default"


def _text(result: dict) -> str:
    parts = []
    for c in result.get("content") or []:
        kind = c.get("type") if isinstance(c, dict) else None
        if kind == "text":
            parts.append(str(c.get("text", "")))
        elif kind == "resource":
            r = c.get("resource") or {}
            parts.append(str(r.get("text") or f"[bron {r.get('uri', '')}]"))
        elif kind == "resource_link":
            parts.append(f"[link {c.get('name', '')}: {c.get('uri', '')}]")
        elif kind:
            parts.append(f"[{kind} {c.get('mimeType', '')}, niet getoond]")
    if not parts and result.get("structuredContent") is not None:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    text = "\n".join(parts) or "(leeg resultaat)"
    if len(text) > RESULT_LIMIT:
        text = text[:RESULT_LIMIT] + f"\n... ({len(text)} tekens, ingekort)"
    return ("fout: " + text) if result.get("isError") else text


async def execute(ctx, name: str, args: dict) -> str:
    """Call an external tool for a turn (ctx: tools.TurnContext) and record it in db.McpCall."""
    started = time.monotonic()
    with Session(db.get_engine()) as session:
        found = find(session, ctx.project.id, ctx.requester.id, name)
        call = db.McpCall(project_id=ctx.project.id, tool=name, bot_id=ctx.bot.id, turn_id=ctx.turn.id,
                          user_id=ctx.requester.id)
        if found is None:
            text, call.outcome = f"fout: tool {name} is niet beschikbaar (uitgezet, of van een andere eigenaar)", \
                "unavailable"
        else:
            server, tool = found
            call.server_id, call.server, call.tool = server.id, server.name, tool["name"]
            res = await _run(ctx.sandbox, server, "call", tool["name"], args)
            if "error" in res:
                text, call.outcome, call.detail = f"fout: {res['error']}", "error", str(res["error"])[:300]
            else:
                text = _text(res["ok"] or {})
                call.outcome = "error" if text.startswith("fout:") else "ok"
        call.duration_ms = int((time.monotonic() - started) * 1000)
        from . import project_secrets
        call.detail = project_secrets.mask(session, ctx.project.id, call.detail)
        session.add(call)
        session.commit()
    return text


def server_argv(command: str) -> list[str]:
    try:
        argv = shlex.split(command or "")
    except ValueError as e:
        raise ValueError(f"commando: {e}")
    if not argv:
        raise ValueError("geef een commando")
    return argv
