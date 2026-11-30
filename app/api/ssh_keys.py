"""SSH keys for the project computer (app/ssh_keys.py): each member adds and deletes their own keys; an owner may
delete anyone's. Every member sees whose keys there are (label and fingerprint), so access stays visible."""
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import access, db, events
from .. import ssh_keys as sk
from ..auth import current_user

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)


class KeyIn(BaseModel):
    public_key: str
    label: str = ""


def _out(session: Session, k: db.SshKey, user: db.User) -> dict:
    who = session.get(db.User, k.user_id)
    return {"id": k.id, "label": k.label, "fingerprint": k.fingerprint, "type": k.key.split(" ", 1)[0],
            "owner": (who.name or who.email) if who else "?", "mine": k.user_id == user.id,
            "created_at": k.created_at.isoformat()}


@router.get("/projects/{project_id}/ssh-keys")
def list_keys(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    active = {m.user_id for m in access._active_members(session, p.id)}
    rows = session.exec(select(db.SshKey).where(db.SshKey.project_id == p.id).order_by(db.SshKey.id)).all()
    return {"keys": [_out(session, k, user) for k in rows if k.user_id in active],
            "host_key": p.ssh_host_key, "host": f"tb-p{p.id}", "user": "bot", "port": 2222}


async def _sync(session: Session, p: db.Project) -> None:
    try:
        await sk.sync(session, p)
    except (RuntimeError, ValueError) as e:
        session.rollback()
        raise HTTPException(502, str(e))


@router.post("/projects/{project_id}/ssh-keys")
async def add_key(project_id: int, body: KeyIn, user: db.User = Depends(current_user),
                  session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    try:
        key, comment, fp = sk.parse(body.public_key)
    except ValueError as e:
        raise HTTPException(400, str(e))
    mine = session.exec(select(db.SshKey).where(db.SshKey.project_id == p.id, db.SshKey.user_id == user.id)).all()
    if any(k.key == key for k in mine):
        raise HTTPException(409, "Deze sleutel staat er al")
    if len(mine) >= sk.MAX_PER_MEMBER:
        raise HTTPException(400, f"Maximaal {sk.MAX_PER_MEMBER} sleutels per lid")
    k = db.SshKey(project_id=p.id, user_id=user.id, key=key, label=(body.label.strip() or comment)[:80],
                  fingerprint=fp)
    session.add(k)
    session.flush()
    await _sync(session, p)  # the key only counts once it is on the computer
    session.commit()
    session.refresh(k)
    log.info("ssh key %s added in project %s by user %s", fp, p.id, user.id)
    events.publish(p.id, {"type": "ssh_keys"})
    return _out(session, k, user)


@router.delete("/projects/{project_id}/ssh-keys/{key_id}")
async def delete_key(project_id: int, key_id: int, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    k = session.get(db.SshKey, key_id)
    if k is None or k.project_id != p.id:
        raise HTTPException(404, "Sleutel niet gevonden")
    if k.user_id != user.id and not access.is_owner(session, user, p.id):
        raise HTTPException(403, "Alleen je eigen sleutels, of als eigenaar")
    fp = k.fingerprint
    session.delete(k)
    session.flush()
    await _sync(session, p)
    session.commit()
    log.info("ssh key %s deleted in project %s by user %s", fp, p.id, user.id)
    events.publish(p.id, {"type": "ssh_keys"})
    return {"ok": True}
