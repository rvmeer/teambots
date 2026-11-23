"""Admin: archive and restore projects. Admins see names and counts, never project content."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, func, select

from .. import db, events
from ..admins import is_admin
from ..auth import current_user

router = APIRouter(prefix="/api/admin")
# Called with the project id after a project is archived (wired to stopping its container).
on_archive: list = []


def admin_user(user: db.User = Depends(current_user)) -> db.User:
    if not is_admin(user.email):
        raise HTTPException(403, "Alleen voor admins")
    return user


def _project(session: Session, project_id: int) -> db.Project:
    p = session.get(db.Project, project_id)
    if p is None:
        raise HTTPException(404, "Project niet gevonden")
    return p


@router.get("/projects")
def list_all(_: db.User = Depends(admin_user), session: Session = Depends(db.get_session)):
    out = []
    for p in session.exec(select(db.Project).order_by(db.Project.name)).all():
        owner = session.get(db.User, p.owner_id)
        count = session.exec(select(func.count()).select_from(db.Membership).where(
            db.Membership.project_id == p.id, db.Membership.removed_at == None)).one()  # noqa: E711
        out.append({"id": p.id, "name": p.name, "owner_email": owner.email if owner else "",
                    "member_count": count, "archived": p.archived_at is not None, "memory_gb": p.memory_gb})
    return out


MEMORY_CHOICES = (2, 4, 8)  # GB; the VM has 16 GB for all projects together


class ProjectSettings(BaseModel):
    memory_gb: int


@router.patch("/projects/{project_id}")
async def project_settings(project_id: int, body: ProjectSettings, _: db.User = Depends(admin_user),
                           session: Session = Depends(db.get_session)):
    if body.memory_gb not in MEMORY_CHOICES:
        raise HTTPException(400, "Kies 2, 4 of 8 GB")
    p = _project(session, project_id)
    p.memory_gb = body.memory_gb
    session.add(p)
    session.commit()
    from ..sandbox import get_sandbox
    await get_sandbox().set_memory(p.id, p.memory_gb)
    events.publish(p.id, {"type": "project"})  # the coding-run advice in the project settings follows the memory
    return {"id": p.id, "memory_gb": p.memory_gb}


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
