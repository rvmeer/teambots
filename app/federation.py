"""Narrow, approved chat delegation. No shell, file, secret or arbitrary HTTP tools."""
import json
import hashlib
import logging
import os
import uuid

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from . import access, auth, chat_tools, db, fleet, gateway_tokens

router = APIRouter(prefix="/api/federation")
log = logging.getLogger(__name__)
NAMES = {"remote_list_projects", "remote_list_chats", "remote_read_chat", "remote_post_chat"}


def local_request(request: Request) -> None:
    if request.headers.get("authorization"):
        raise HTTPException(403, "Gebruik je rechtstreekse login op deze instance")


def local_user(request: Request, session: Session = Depends(db.get_session)) -> db.User:
    local_request(request)
    return auth.current_user(request, session)


@router.get("/access")
def grants(user: db.User = Depends(local_user), session: Session = Depends(db.get_session)):
    rows = {r.issuer: r.enabled for r in session.exec(select(db.GatewayGrant).where(
        db.GatewayGrant.user_id == user.id)).all()}
    return [{"issuer": issuer, "enabled": rows.get(issuer, False)} for issuer in gateway_tokens.trusted_gateways()]


class GrantIn(BaseModel):
    issuer: str
    enabled: bool


@router.put("/access")
def set_grant(body: GrantIn, user: db.User = Depends(local_user), session: Session = Depends(db.get_session)):
    if body.issuer not in gateway_tokens.trusted_gateways():
        raise HTTPException(400, "De beheerder vertrouwt deze instance niet")
    row = session.exec(select(db.GatewayGrant).where(
        db.GatewayGrant.user_id == user.id, db.GatewayGrant.issuer == body.issuer)).first()
    row = row or db.GatewayGrant(user_id=user.id, issuer=body.issuer)
    row.enabled = body.enabled
    session.add(row)
    session.commit()
    log.info("federation consent user=%s issuer=%s enabled=%s", user.id, body.issuer, body.enabled)
    return {"ok": True}


@router.get("/audit")
def audit(user: db.User = Depends(local_user), session: Session = Depends(db.get_session)):
    return session.exec(select(db.FederationAudit).where(
        db.FederationAudit.user_id == user.id).order_by(db.FederationAudit.id.desc()).limit(100)).all()


class ChatAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str
    project_id: int = Field(ge=0)
    chat_id: int | None = Field(default=None, gt=0)
    text: str = Field(default="", max_length=chat_tools.POST_LIMIT)
    limit: int = Field(default=40, ge=1, le=200)
    before_id: int | None = Field(default=None, gt=0)


def action_digest(body: ChatAction) -> str:
    return hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@router.post("/chat")
async def receive(body: ChatAction, request: Request, user: db.User = Depends(auth.current_user),
                  session: Session = Depends(db.get_session)):
    claims = getattr(request.state, "federation", {})
    if ("TB_TRUSTED_GATEWAYS" not in os.environ or claims.get("purpose") != "remote_chat" or body.action not in NAMES or
            claims.get("action") != body.action or claims.get("project_id") != body.project_id or
            claims.get("chat_id") != body.chat_id or claims.get("body_hash") != action_digest(body) or
            not isinstance(claims.get("operation_id"), str)):
        raise HTTPException(403, "Geen geldig token voor deze chatactie")
    row = db.FederationAudit(user_id=user.id, direction="in", peer=claims["iss"],
                             operation_id=claims["operation_id"], action=body.action,
                             project_id=body.project_id, chat_id=body.chat_id)
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Deze gedelegeerde actie is al ontvangen; niet opnieuw uitvoeren") from None
    try:
        if body.action == "remote_list_projects":
            from .api.projects import list_projects
            result = json.dumps(list_projects(user, session), ensure_ascii=False)
        else:
            project = access.member_project(session, user, body.project_id)
            if body.action == "remote_list_chats":
                result = chat_tools.list_chats(session, project.id)
            else:
                chat, _ = access.member_chat(session, user, body.chat_id or 0)
                if chat.project_id != project.id:
                    raise HTTPException(404, "Chat hoort niet bij dit project")
                if body.action == "remote_read_chat":
                    result = chat_tools.read_chat(session, project.id, {
                        "chat": str(chat.id), "limit": body.limit, "before_id": body.before_id})
                else:
                    from .api.chats import post_text
                    source = str(claims.get("source_bot", "bot"))[:100]
                    message = await post_text(session, user, chat, project, body.text, extra_meta={
                        "via": "federation", "federation_issuer": claims["iss"], "source_bot": source,
                        "federation_operation": row.operation_id})
                    started = session.exec(select(db.Turn.bot_id).where(db.Turn.trigger_message_id == message.id)).all()
                    result = f"Geplaatst: bericht {message.id} in chat {chat.id}; {len(started)} botbeurt(en) gestart."
        row.outcome = "ok"
        session.add(row)
        session.commit()
        return {"result": result}
    except HTTPException as e:
        row.outcome = f"denied:{e.status_code}"
        session.add(row)
        session.commit()
        raise


def definitions() -> list[dict]:
    if os.environ.get("TB_GATEWAY") != "on":
        return []
    orgs = ", ".join(i.org for i in fleet.load())
    common = {"org": {"type": "string", "description": "instance-slug uit: " + orgs}}
    defs = []
    for name in sorted(NAMES):
        props = dict(common)
        required = ["org"]
        if name != "remote_list_projects":
            props["project_id"] = {"type": "integer"}
            required.append("project_id")
        if name in ("remote_read_chat", "remote_post_chat"):
            props["chat_id"] = {"type": "integer"}
            required.append("chat_id")
        if name == "remote_read_chat":
            props.update(limit={"type": "integer"}, before_id={"type": "integer"})
        if name == "remote_post_chat":
            props["text"] = {"type": "string", "description": "Bericht; @handle start daar een bot namens jou"}
            required.append("text")
        defs.append(chat_tools._fn(name, "Remote chatactie namens de aanspreker. Vraagt elke keer goedkeuring, "
                                  "ook voor lezen. Geen bestanden/geheimen/commando's. Kies eerst de org uit "
                                  "de gekoppelde instances; doelrechten blijven leidend.", props, required))
    return defs


async def execute(ctx, name: str, args: dict) -> str:
    from . import gateway
    if os.environ.get("TB_GATEWAY") != "on":
        return "fout: instancefederatie staat uit"
    with Session(db.get_engine()) as session:
        approval = session.exec(select(db.Approval).where(
            db.Approval.turn_id == ctx.turn.id, db.Approval.tool == name,
            db.Approval.status == "allow_once", db.Approval.decided_by == ctx.requester.id)
            .order_by(db.Approval.id.desc())).first()
        if approval is None or approval.args != args:
            return "fout: deze exacte remote actie vereist een eenmalige goedkeuring van de aanspreker"
        i = next((i for i in fleet.load() if i.org == args.get("org")), None)
        if i is None:
            return "fout: onbekende instance"
        try:
            account = gateway.linked(session, ctx.requester, i.org)
            if account.issuer != i.idp.issuer:
                raise HTTPException(403, "Provider gewijzigd; koppel opnieuw")
            payload = {k: v for k, v in args.items() if k != "org"}
            if name == "remote_list_projects":
                payload["project_id"] = 0
            body = ChatAction(action=name, **payload)
            row = db.FederationAudit(user_id=ctx.requester.id, direction="out", peer=i.url,
                                    operation_id=str(uuid.uuid4()), action=name, project_id=body.project_id,
                                    chat_id=body.chat_id, approval_id=approval.id)
            session.add(row)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                return "fout: deze goedkeuring is al gebruikt; vraag opnieuw toestemming"
            token = gateway_tokens.issue(account, i.instance_id, delegation={
                "purpose": "remote_chat", "action": name, "project_id": body.project_id, "chat_id": body.chat_id,
                "body_hash": action_digest(body), "operation_id": row.operation_id, "source_bot": ctx.bot.name})
            try:
                async with gateway.client() as c:
                    response = await c.post(i.url + "/api/federation/chat", json=body.model_dump(),
                                            headers={"Authorization": "Bearer " + token})
                response.raise_for_status()
                result = response.json()["result"]
                if not isinstance(result, str):
                    raise ValueError("Ongeldige remote respons")
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                row.outcome = "error"
                session.add(row)
                session.commit()
                log.warning("remote chat failed peer=%s action=%s operation=%s error=%s",
                            i.org, name, row.operation_id, type(e).__name__)
                return "fout: remote actie niet bevestigd; controleer de doelchat/audit voordat je opnieuw post"
            row.outcome = "ok"
            session.add(row)
            session.commit()
            return result
        except HTTPException as e:
            return f"fout: {e.detail}"
