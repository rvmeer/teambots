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


@router.put("/projects/{project_id}/secrets/{name}")
async def put_secret(project_id: int, name: str, body: SecretIn, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    if not ps.NAME.match(name):
        raise HTTPException(400, "Naam: kleine letters, cijfers, - en _ (max 40)")
    s = _find(session, p.id, name)
    old = ps.values(s) if s else {}
    vals: dict[str, str] = {}
    for e in body.entries:
        key = e.key.strip()
        if not ps.KEY.match(key):
            raise HTTPException(400, f"Ongeldige sleutel {key[:64]!r}: letters, cijfers en _, niet beginnen met een cijfer")
        if key in vals:
            raise HTTPException(400, f"Sleutel {key} staat er twee keer in")
        if e.value is None:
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
    return _out(session, s)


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
