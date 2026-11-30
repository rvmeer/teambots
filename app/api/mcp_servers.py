"""Instellingen > MCP-servers (app/mcp_client.py, besluit 027). Every member sees the servers and their tools;
project owners add, change, refresh and delete them and choose per tool whether it is on and whether it reads or
writes. The calls of the last days are in the audit list."""
import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import access, db, events, mcp_client
from .. import project_secrets as ps
from ..auth import current_user
from ..sandbox import get_sandbox

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)
AUDIT_ROWS = 100


class ServerIn(BaseModel):
    transport: Literal["stdio", "http"] = "stdio"
    command: str = ""  # stdio: the command line, split like a shell does
    url: str = ""
    headers: dict[str, str] = {}
    secret: str = ""
    owner_only: bool = True
    enabled: bool = True


class ToolIn(BaseModel):
    enabled: Optional[bool] = None
    access: Optional[Literal["read", "write"]] = None


def _out(session: Session, s: db.McpServer, user: db.User, owner: bool) -> dict:
    who = session.get(db.User, s.owner_id)
    return {"name": s.name, "transport": s.transport, "command": " ".join(s.argv or []) if s.transport == "stdio" else "",
            "url": s.url, "headers": s.headers or {}, "secret": s.secret, "owner_only": s.owner_only,
            "enabled": s.enabled, "owner": (who.name or who.email) if who else "", "mine": s.owner_id == user.id,
            "can_edit": owner, "error": s.error, "tools_at": db.iso_z(s.tools_at),
            "tools": [{k: t.get(k) for k in ("name", "fn", "description", "enabled", "access", "read_only_hint")}
                      for t in s.tools or []]}


def _find(session: Session, project_id: int, name: str) -> db.McpServer:
    s = session.exec(select(db.McpServer).where(db.McpServer.project_id == project_id,
                                                db.McpServer.name == name)).first()
    if s is None:
        raise HTTPException(404, "MCP-server niet gevonden")
    return s


@router.get("/projects/{project_id}/mcp-servers")
def list_servers(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    owner = access.is_owner(session, user, p.id)
    rows = session.exec(select(db.McpServer).where(db.McpServer.project_id == p.id).order_by(db.McpServer.name)).all()
    return [_out(session, s, user, owner) for s in rows]


@router.put("/projects/{project_id}/mcp-servers/{name}")
async def put_server(project_id: int, name: str, body: ServerIn, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    """Add or change a server, then ask it for its tools. A failing tools/list still saves the server, with the
    error, so the owner can fix the command or the secret and refresh."""
    p = access.owner_project(session, user, project_id)
    if not mcp_client.SERVER_NAME.match(name):
        raise HTTPException(400, "Naam: kleine letters, cijfers en - (max 20)")
    if body.secret and not ps.NAME.match(body.secret):
        raise HTTPException(400, "Ongeldige naam van het geheim")
    if body.secret and session.exec(select(db.ProjectSecret).where(
            db.ProjectSecret.project_id == p.id, db.ProjectSecret.name == body.secret)).first() is None:
        raise HTTPException(400, f"Geheim {body.secret} bestaat niet; zet het eerst bij Geheimen")
    if body.transport == "stdio":
        try:
            argv = mcp_client.server_argv(body.command)
        except ValueError as e:
            raise HTTPException(400, str(e))
        url, headers = "", {}
    else:
        url, argv = body.url.strip(), []
        if not url.startswith(("https://", "http://")) or any(c in url for c in " \n\r\t"):
            raise HTTPException(400, "Geef een http(s)-URL")
        headers = {k.strip(): v for k, v in body.headers.items() if k.strip()}
        if any(not k.replace("-", "").isalnum() or "\n" in v or "\r" in v for k, v in headers.items()):
            raise HTTPException(400, "Ongeldige header")
    s = session.exec(select(db.McpServer).where(db.McpServer.project_id == p.id, db.McpServer.name == name)).first()
    if s is None:
        s = db.McpServer(project_id=p.id, name=name, owner_id=user.id)
    s.transport, s.argv, s.url, s.headers, s.secret = body.transport, argv, url, headers, body.secret
    s.owner_only, s.enabled, s.updated_at = body.owner_only, body.enabled, db.now()
    await mcp_client.refresh(get_sandbox(), s)
    session.add(s)
    session.commit()
    session.refresh(s)
    log.info("mcp server %s set in project %s by user %s (%s)", name, p.id, user.id, s.transport)
    events.publish(p.id, {"type": "mcp_servers"})
    return _out(session, s, user, True)


@router.post("/projects/{project_id}/mcp-servers/{name}/refresh")
async def refresh_server(project_id: int, name: str, user: db.User = Depends(current_user),
                         session: Session = Depends(db.get_session)):
    p = access.owner_project(session, user, project_id)
    s = _find(session, p.id, name)
    await mcp_client.refresh(get_sandbox(), s)
    session.add(s)
    session.commit()
    session.refresh(s)
    events.publish(p.id, {"type": "mcp_servers"})
    return _out(session, s, user, True)


@router.patch("/projects/{project_id}/mcp-servers/{name}/tools/{tool}")
def patch_tool(project_id: int, name: str, tool: str, body: ToolIn, user: db.User = Depends(current_user),
               session: Session = Depends(db.get_session)):
    p = access.owner_project(session, user, project_id)
    s = _find(session, p.id, name)
    tools = [dict(t) for t in s.tools or []]
    t = next((t for t in tools if t["name"] == tool), None)
    if t is None:
        raise HTTPException(404, "Tool niet gevonden")
    if body.enabled is not None:
        t["enabled"] = body.enabled
    if body.access is not None:
        t["access"] = body.access
    s.tools, s.updated_at = tools, db.now()  # a new list, so the JSON column is saved
    session.add(s)
    session.commit()
    session.refresh(s)
    events.publish(p.id, {"type": "mcp_servers"})
    return _out(session, s, user, True)


@router.delete("/projects/{project_id}/mcp-servers/{name}")
def delete_server(project_id: int, name: str, user: db.User = Depends(current_user),
                  session: Session = Depends(db.get_session)):
    p = access.owner_project(session, user, project_id)
    s = _find(session, p.id, name)
    session.delete(s)
    session.commit()
    log.info("mcp server %s deleted in project %s by user %s", name, p.id, user.id)
    events.publish(p.id, {"type": "mcp_servers"})
    return {"ok": True}


@router.get("/projects/{project_id}/mcp-calls")
def list_calls(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """The latest calls of bots to MCP servers, for owners: who, which tool, the outcome. No arguments or output."""
    p = access.owner_project(session, user, project_id)
    rows = session.exec(select(db.McpCall).where(db.McpCall.project_id == p.id)
                        .order_by(db.McpCall.id.desc()).limit(AUDIT_ROWS)).all()
    names: dict[int, str] = {}

    def name(model, id_):
        if id_ is None:
            return ""
        if (model, id_) not in names:
            o = session.get(model, id_)
            names[(model, id_)] = (getattr(o, "name", "") or getattr(o, "email", "")) if o else ""
        return names[(model, id_)]
    return [{"at": db.iso_z(c.created_at), "server": c.server, "tool": c.tool, "bot": name(db.Bot, c.bot_id),
             "user": name(db.User, c.user_id), "outcome": c.outcome, "detail": c.detail,
             "duration_ms": c.duration_ms} for c in rows]
