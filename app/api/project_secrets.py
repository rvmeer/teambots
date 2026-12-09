"""Project secrets (app/project_secrets.py): every member sees names and keys and sets or deletes them. Values never go back."""
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import access, db, events
from .. import project_secrets as ps
from ..auth import current_user
from ..sandbox import get_sandbox

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)


class Entry(BaseModel):
    key: str
    value: str | None = None  # None: keep the value it has now


class SecretIn(BaseModel):
    entries: list[Entry]


def _out(session: Session, s: db.ProjectSecret) -> dict:
    who = session.get(db.User, s.updated_by) if s.updated_by else None
    return {"name": s.name, "keys": s.keys or [], "path": ps.path(s.name),
            "updated_by": (who.name or who.email) if who else "", "updated_at": s.updated_at.isoformat()}


def _find(session: Session, project_id: int, name: str) -> db.ProjectSecret | None:
    return session.exec(select(db.ProjectSecret).where(db.ProjectSecret.project_id == project_id,
                                                       db.ProjectSecret.name == name)).first()


@router.get("/projects/{project_id}/secrets")
def list_secrets(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    rows = session.exec(select(db.ProjectSecret).where(db.ProjectSecret.project_id == p.id)
                        .order_by(db.ProjectSecret.name)).all()
    return [_out(session, s) for s in rows]


async def save(session: Session, p: db.Project, user: db.User, name: str, entries: list[Entry],
               keep_others: bool = False) -> db.ProjectSecret:
    """Validate, write the file, store encrypted. keep_others: keys of the secret that entries do not name stay
    (a bot's request card asks for some keys only); otherwise the secret becomes exactly these entries."""
    if not ps.NAME.match(name):
        raise HTTPException(400, "Naam: kleine letters, cijfers, - en _ (max 40)")
    s = _find(session, p.id, name)
    old = ps.values(s) if s else {}
    vals: dict[str, str] = dict(old) if keep_others else {}
    seen: set[str] = set()
    for e in entries:
        key = e.key.strip()
        if not ps.KEY.match(key):
            raise HTTPException(400, f"Ongeldige sleutel {key[:64]!r}: letters, cijfers en _, niet beginnen met een cijfer")
        if key in seen:
            raise HTTPException(400, f"Sleutel {key} staat er twee keer in")
        seen.add(key)
        if e.value is None or (keep_others and e.value == "" and key in old):
            if key not in old:
                raise HTTPException(400, f"Geef een waarde voor {key}")
            vals[key] = old[key]
        else:
            if len(e.value) > ps.MAX_VALUE or "\n" in e.value or "\0" in e.value:
                raise HTTPException(400, f"Waarde van {key}: één regel, max {ps.MAX_VALUE} tekens")
            vals[key] = e.value
    if not vals:
        raise HTTPException(400, "Geef minstens één sleutel")
    if len(vals) > ps.MAX_KEYS:
        raise HTTPException(400, f"Maximaal {ps.MAX_KEYS} sleutels")
    try:
        await ps.write(get_sandbox(), p.id, name, vals)
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    if s is None:
        s = db.ProjectSecret(project_id=p.id, name=name)
    ps.set_values(s, vals)
    s.updated_by, s.updated_at = user.id, db.now()
    session.add(s)
    session.commit()
    session.refresh(s)
    ps.forget(p.id)
    log.info("secret %s set in project %s by user %s (keys %s)", name, p.id, user.id, ",".join(vals))
    events.publish(p.id, {"type": "secrets"})
    return s


@router.put("/projects/{project_id}/secrets/{name}")
async def put_secret(project_id: int, name: str, body: SecretIn, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    return _out(session, await save(session, p, user, name, body.entries))


class RequestAnswer(BaseModel):
    entries: list[Entry] = []
    dismiss: bool = False


@router.post("/messages/{message_id}/secret")
async def answer_request(message_id: int, body: RequestAnswer, user: db.User = Depends(current_user),
                         session: Session = Depends(db.get_session)):
    """A member fills in (or dismisses) a bot's request card (request_secret in chat_tools.py). The values go
    straight into the secret; the chat only gets "set by". Then a message from that member starts the bot again."""
    from . import chats
    from .. import agent
    m = session.get(db.Message, message_id)
    if m is None or m.kind != "secret_request":
        raise HTTPException(404, "Verzoek niet gevonden")
    c, p = access.member_chat(session, user, m.chat_id)
    meta = dict(m.meta or {})
    if meta.get("status") != "open":
        raise HTTPException(409, "Dit verzoek is al afgehandeld")
    name = meta.get("name", "")
    if body.dismiss:
        meta.update(status="dismissed", by=user.name or user.email)
    else:
        asked = set(meta.get("keys") or [])
        if not body.entries or any(e.key.strip() not in asked for e in body.entries):
            raise HTTPException(400, "Vul de gevraagde sleutels in")
        await save(session, p, user, name, body.entries, keep_others=True)
        meta.update(status="set", by=user.name or user.email)
    m.meta = meta
    session.add(m)
    session.commit()
    session.refresh(m)
    agent.publish_update(session, p.id, m)
    bot = session.get(db.Bot, m.author_bot_id) if m.author_bot_id else None
    if bot is not None and c.archived_at is None:
        text = (f"Geheim `{name}` is gezet in {ps.path(name)} ({', '.join(meta.get('keys') or [])})."
                if meta["status"] == "set" else f"Geheim `{name}` vul ik niet in.")
        await chats.post_text(session, user, c, p, f"@{bot.handle} {text}")
    return agent.message_out(session, m)


@router.delete("/projects/{project_id}/secrets/{name}")
async def delete_secret(project_id: int, name: str, user: db.User = Depends(current_user),
                        session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    s = _find(session, p.id, name)
    if s is None:
        raise HTTPException(404, "Geheim niet gevonden")
    try:
        await ps.write(get_sandbox(), p.id, name, None)
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    session.delete(s)
    session.commit()
    ps.forget(p.id)
    log.info("secret %s deleted in project %s by user %s", name, p.id, user.id)
    events.publish(p.id, {"type": "secrets"})
    return {"ok": True}
