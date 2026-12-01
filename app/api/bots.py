"""Bots of a project. Every member may create, change and delete the project bots; a personal bot (besluit 031) only
its owner, and only they see it in the list."""
from fastapi import APIRouter, Depends, HTTPException
from typing import Literal

from pydantic import BaseModel
from sqlmodel import Session, select

from .. import access, claude_personal, copilot, db, events, llm, people
from ..auth import current_user
from ..people import handle_for

router = APIRouter(prefix="/api")


class BotIn(BaseModel):
    name: str
    model: str
    instructions: str = ""
    auto_approve: bool = False
    scm_enabled: bool | None = None  # "Repo's gebruiken"; default on when the project has a repo link
    kind: Literal["chat", "coding"] = "chat"
    engine: Literal["claude-code", "opencode"] | None = None
    personal: bool = False  # only for me, on my own GitHub account (GitHub models)


class BotPatch(BaseModel):
    name: str | None = None
    model: str | None = None
    instructions: str | None = None
    auto_approve: bool | None = None
    scm_enabled: bool | None = None
    disabled: bool | None = None  # switch off (True) or on again (False)
    engine: Literal["claude-code", "opencode"] | None = None


class PushAutoIn(BaseModel):
    enabled: bool


def bot_out(b: db.Bot, my_push_auto: bool = False) -> dict:
    """my_push_auto: whether the asking person lets this bot push to feature branches without approval."""
    return {"id": b.id, "project_id": b.project_id, "name": b.name, "handle": b.handle, "model": b.model,
            "instructions": b.instructions, "auto_approve": b.auto_approve, "scm_enabled": b.scm_enabled,
            "kind": b.kind, "engine": b.engine, "personal": b.owner_user_id is not None, "disabled": b.disabled_at is not None,
            "my_push_auto": my_push_auto}


def _push_allowed(session: Session, user: db.User, bot_ids: list[int]) -> set[int]:
    return set(session.exec(select(db.PushAllow.bot_id).where(db.PushAllow.user_id == user.id,
                                                             db.PushAllow.bot_id.in_(bot_ids))).all())


def _engine(model: str, kind: str, selected: str | None = None, personal: bool = False) -> str:
    """copilot: the owner's Copilot CLI (besluit 033); claude-personal: Claude Code on the owner's own subscription
    (besluit 038); claude-code or opencode for a project coding bot; "" a chat bot."""
    if selected and (kind != "coding" or personal):
        raise HTTPException(400, "Een engine kies je alleen voor een coding-projectbot")
    if model.startswith(copilot.PREFIX):
        return "copilot"
    if claude_personal.is_model(model):
        return "claude-personal"
    return (selected or "claude-code") if kind == "coding" else ""


async def _check_model(model: str, kind: str, user_id: int, personal: bool, project_id: int,
                       engine: str = "claude-code") -> None:
    """A project bot runs on the project's Foundry deployments; a personal bot on a GitHub model, the Copilot CLI or
    the own Claude subscription of its owner. A personal coding bot needs the Copilot CLI or Claude."""
    cli = model.startswith(copilot.PREFIX) or claude_personal.is_model(model)
    own = model.startswith(llm.GITHUB_PREFIX) or cli
    if personal != own:
        raise HTTPException(400, "Een persoonlijke bot gebruikt een GitHub-, Copilot- of Claude-model van je eigen "
                            "account" if personal else "Een GitHub-, Copilot- of claude:-model kan alleen in een "
                            "persoonlijke bot (op je eigen account)")
    if personal and kind == "coding" and not cli:
        raise HTTPException(400, "Een persoonlijke coding-bot draait op de Copilot CLI of je eigen Claude-abonnement: "
                            "kies een copilot:- of claude:-model")
    if model.startswith(copilot.PREFIX):  # personal: the models of the person's own Copilot plan
        if not copilot.valid(model, copilot.hosts()) or model not in await copilot.models_for(project_id, user_id):
            raise HTTPException(400, f"Model '{model}' zit niet in jouw Copilot-abonnement")
        return
    try:
        deployments = {m.name: m for m in await llm.models_for(user_id if personal else None)}
    except Exception as e:
        raise HTTPException(502, f"Kon de modellen niet ophalen: {e}")
    if model not in deployments:
        if personal:
            raise HTTPException(400, f"Model '{model}' is niet beschikbaar via jouw GitHub-account")
        raise HTTPException(400, f"Model '{model}' is geen deployment in de AI Foundry")
    if kind == "coding" and engine == "opencode" and deployments[model].format not in ("Anthropic", "OpenAI"):
        raise HTTPException(400, "OpenCode heeft een Anthropic- of OpenAI-deployment in AI Foundry nodig")
    if kind == "coding" and engine != "opencode" and deployments[model].format not in ("Anthropic", "Copilot", "Claude"):
        raise HTTPException(400, "Een coding-bot (Claude Code) heeft een Claude-model nodig")


def _check_handle(session: Session, project_id: int, handle: str, bot_id: int | None = None) -> None:
    if not handle:
        raise HTTPException(400, "Naam is verplicht (letters of cijfers)")
    clash = session.exec(select(db.Bot).where(db.Bot.project_id == project_id, db.Bot.handle == handle,
                                              db.Bot.deleted_at == None)).first()  # noqa: E711
    if clash and clash.id != bot_id:
        raise HTTPException(409, f"Er is al een bot met @{handle} in dit project")
    people.ensure_handles(session, project_id)
    if session.exec(select(db.Membership).where(db.Membership.project_id == project_id, db.Membership.handle == handle,
                                                db.Membership.removed_at == None)).first():  # noqa: E711
        raise HTTPException(409, f"@{handle} is al de naam van een lid van dit project")


@router.get("/projects/{project_id}/bots")
def list_bots(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    rows = session.exec(select(db.Bot).where(db.Bot.project_id == p.id, db.Bot.deleted_at == None)  # noqa: E711
                        .order_by(db.Bot.name)).all()
    rows = [b for b in rows if access.may_use_bot(b, user.id)]  # someone else's personal bot stays hidden
    mine = _push_allowed(session, user, [b.id for b in rows])
    return [bot_out(b, b.id in mine) for b in rows]


@router.post("/projects/{project_id}/bots")
async def create_bot(project_id: int, body: BotIn, user: db.User = Depends(current_user),
               session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    handle = handle_for(body.name)
    _check_handle(session, p.id, handle)
    engine = _engine(body.model, body.kind, body.engine, body.personal)
    await _check_model(body.model, body.kind, user.id, body.personal, p.id, engine)
    b = db.Bot(project_id=p.id, name=body.name.strip(), handle=handle, model=body.model,
               instructions=body.instructions, auto_approve=body.auto_approve,
               owner_user_id=user.id if body.personal else None,
               scm_enabled=bool(p.scm_provider) if body.scm_enabled is None else body.scm_enabled,
               kind=body.kind, engine=engine)
    session.add(b)
    session.commit()
    session.refresh(b)
    events.publish(p.id, {"type": "bots"})
    return bot_out(b)


@router.patch("/bots/{bot_id}")
async def patch_bot(bot_id: int, body: BotPatch, user: db.User = Depends(current_user),
              session: Session = Depends(db.get_session)):
    b, p = access.member_bot(session, user, bot_id)
    data = body.model_dump(exclude_none=True)
    if "model" in data or "engine" in data:
        selected = data.pop("engine", b.engine if b.engine in ("claude-code", "opencode") else None)
        model = data.get("model", b.model)
        engine = _engine(model, b.kind, selected, b.owner_user_id is not None)
        await _check_model(model, b.kind, user.id, b.owner_user_id is not None, p.id, engine)
        if engine != b.engine:
            active = session.exec(select(db.Turn).where(db.Turn.bot_id == b.id,
                                                        db.Turn.status.in_(["queued", "running", "waiting"]))).first()
            if active:
                raise HTTPException(409, "Stop eerst de actieve beurten voordat je de coding-engine wijzigt")
            for stored in session.exec(select(db.CodingSession).where(db.CodingSession.bot_id == b.id)).all():
                session.delete(stored)
        b.engine = engine
    if "name" in data:
        handle = handle_for(data["name"])
        _check_handle(session, p.id, handle, b.id)
        b.name, b.handle = data.pop("name").strip(), handle
    if "disabled" in data:
        off = data.pop("disabled")
        if off != (b.disabled_at is not None):
            b.disabled_at = db.now() if off else None
    for field, value in data.items():
        setattr(b, field, value)
    session.add(b)
    session.commit()
    events.publish(p.id, {"type": "bots"})
    return bot_out(b, b.id in _push_allowed(session, user, [b.id]))


@router.put("/bots/{bot_id}/push-auto")
def set_push_auto(bot_id: int, body: PushAutoIn, user: db.User = Depends(current_user),
                  session: Session = Depends(db.get_session)):
    """Each person decides for themselves: pushes run under their name. main and master keep asking."""
    b, _ = access.member_bot(session, user, bot_id)
    rows = session.exec(select(db.PushAllow).where(db.PushAllow.bot_id == b.id, db.PushAllow.user_id == user.id)).all()
    if body.enabled and not rows:
        session.add(db.PushAllow(bot_id=b.id, user_id=user.id))
    if not body.enabled:
        for r in rows:
            session.delete(r)
    session.commit()
    return bot_out(b, body.enabled)


@router.delete("/bots/{bot_id}")
def delete_bot(bot_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    b, p = access.member_bot(session, user, bot_id)
    b.deleted_at = db.now()
    session.add(b)
    session.commit()
    events.publish(p.id, {"type": "bots"})
    return {"ok": True}
