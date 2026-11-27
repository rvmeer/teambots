"""Admin: archive and restore projects, and set who owns them. Admins see names, members and counts, never project
content."""
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import access, db, events
from ..admins import is_admin
from ..auth import current_user

router = APIRouter(prefix="/api/admin")
log = logging.getLogger(__name__)
# Called with the project id after a project is archived (wired to stopping its container).
on_archive: list = []


def admin_user(user: db.User = Depends(current_user)) -> db.User:
    if not is_admin(user.email):
        raise HTTPException(403, "Alleen voor admins")
    return user


def _team(session: Session, project_id: int) -> list[tuple[db.User, db.Membership]]:
    rows = session.exec(select(db.Membership, db.User).join(db.User, db.User.id == db.Membership.user_id).where(
        db.Membership.project_id == project_id, db.Membership.removed_at == None)  # noqa: E711
        .order_by(db.Membership.id)).all()
    return [(u, m) for m, u in rows]


def _project(session: Session, project_id: int) -> db.Project:
    p = session.get(db.Project, project_id)
    if p is None:
        raise HTTPException(404, "Project niet gevonden")
    return p


@router.get("/projects")
def list_all(_: db.User = Depends(admin_user), session: Session = Depends(db.get_session)):
    out = []
    for p in session.exec(select(db.Project).order_by(db.Project.name)).all():
        team = _team(session, p.id)
        out.append({"id": p.id, "name": p.name, "owners": [u.email for u, m in team if m.role == "owner"],
                    "member_count": len(team), "archived": p.archived_at is not None, "memory_gb": p.memory_gb,
                    "voice_beta": p.voice_beta})
    return out


class OwnerIn(BaseModel):
    owner: bool


def _member_out(u: db.User, m: db.Membership) -> dict:
    return {"user_id": u.id, "email": u.email, "name": u.name, "role": "owner" if m.role == "owner" else "member"}


@router.get("/projects/{project_id}/members")
def list_members(project_id: int, _: db.User = Depends(admin_user), session: Session = Depends(db.get_session)):
    """Names and roles only, also for projects the admin is not a member of."""
    p = _project(session, project_id)
    return [_member_out(u, m) for u, m in _team(session, p.id)]


@router.put("/projects/{project_id}/members/{user_id}/owner")
def set_owner(project_id: int, user_id: int, body: OwnerIn, admin: db.User = Depends(admin_user),
              session: Session = Depends(db.get_session)):
    """Same rules as for the owners themselves (access.set_owner): only members, one owner always stays."""
    p = _project(session, project_id)
    m = access.set_owner(session, p, user_id, body.owner)
    u = session.get(db.User, user_id)
    log.info("admin %s made %s %s in project %s (%s)", admin.email, u.email, m.role, p.id, p.name)
    events.publish(p.id, {"type": "members"})
    return _member_out(u, m)


MEMORY_CHOICES = (2, 4, 8)  # GB; the VM has 16 GB for all projects together


class ProjectSettings(BaseModel):
    memory_gb: int | None = None
    voice_beta: bool | None = None  # beta: talk to the bots through GPT-Live (voice.py)


@router.patch("/projects/{project_id}")
async def project_settings(project_id: int, body: ProjectSettings, _: db.User = Depends(admin_user),
                           session: Session = Depends(db.get_session)):
    if body.memory_gb is not None and body.memory_gb not in MEMORY_CHOICES:
        raise HTTPException(400, "Kies 2, 4 of 8 GB")
    p = _project(session, project_id)
    if body.voice_beta is not None:
        p.voice_beta = body.voice_beta
    if body.memory_gb is not None:
        p.memory_gb = body.memory_gb
    session.add(p)
    session.commit()
    if body.memory_gb is not None:
        from ..sandbox import get_sandbox
        await get_sandbox().set_memory(p.id, p.memory_gb)
    events.publish(p.id, {"type": "project"})  # the coding-run advice and the voice button follow these settings
    return {"id": p.id, "memory_gb": p.memory_gb, "voice_beta": p.voice_beta}


@router.post("/projects/{project_id}/archive")
def archive(project_id: int, _: db.User = Depends(admin_user), session: Session = Depends(db.get_session)):
    p = _project(session, project_id)
    if p.archived_at is None:
        p.archived_at = db.now()
        session.add(p)
        session.commit()
        for hook in on_archive:
            hook(p.id)
    return {"ok": True}


@router.post("/projects/{project_id}/restore")
def restore(project_id: int, _: db.User = Depends(admin_user), session: Session = Depends(db.get_session)):
    p = _project(session, project_id)
    p.archived_at = None
    session.add(p)
    session.commit()
    return {"ok": True}
