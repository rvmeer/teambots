"""Admin: archive and restore projects, and set who owns them. Admins see names, members and counts, never project
content."""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import access, db, devcontainer, events, settings
from ..admins import is_admin
from ..auth import current_user

router = APIRouter(prefix="/api/admin")
log = logging.getLogger(__name__)
# Called with the project id after a project is archived (wired to stopping its container).
on_archive: list = []
_background: set = set()  # devcontainer checks started from a request (kept so they are not garbage collected)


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
                    "voice_beta": p.voice_beta, "devcontainer": devcontainer.status(p),
                    "compute_target": p.compute_target})
    return out


class InstanceSettings(BaseModel):
    foundry_blocked: bool


@router.get("/settings")
def get_settings(_: db.User = Depends(admin_user)):
    """Settings for the whole instance (settings.py)."""
    return {"foundry_blocked": settings.foundry_blocked()}


@router.put("/settings")
def put_settings(body: InstanceSettings, admin: db.User = Depends(admin_user),
                 session: Session = Depends(db.get_session)):
    settings.put(session, settings.FOUNDRY_BLOCKED, "1" if body.foundry_blocked else "", admin.id)
    log.warning("AI Foundry %s by user %s", "closed" if body.foundry_blocked else "opened", admin.id)
    return {"foundry_blocked": settings.foundry_blocked()}


@router.get("/compute-targets")
def compute_targets(_: db.User = Depends(admin_user)):
    """Where a project computer can run (sandbox/targets.py); names and labels only."""
    from ..sandbox.targets import choices
    return choices()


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


def _bot_busy(session: Session, project_id: int) -> bool:
    """A turn that has not finished yet in one of the project's chats."""
    return session.exec(select(db.Turn.id).join(db.Chat, db.Chat.id == db.Turn.chat_id).where(
        db.Chat.project_id == project_id, db.Turn.status.in_(db.LIVE_TURN)).limit(1)).first() is not None


class ProjectSettings(BaseModel):
    memory_gb: int | None = None
    voice_beta: bool | None = None  # beta: talk to the bots through GPT-Live (voice.py)
    compute_target: str | None = None  # where the project computer runs (sandbox/targets.py)


@router.patch("/projects/{project_id}")
async def project_settings(project_id: int, body: ProjectSettings, _: db.User = Depends(admin_user),
                           session: Session = Depends(db.get_session)):
    if body.memory_gb is not None and body.memory_gb not in MEMORY_CHOICES:
        raise HTTPException(400, "Kies 2, 4 of 8 GB")
    p = _project(session, project_id)
    moved_from = None
    if body.compute_target is not None and body.compute_target != p.compute_target:
        from ..sandbox.targets import targets
        if body.compute_target not in targets():
            raise HTTPException(400, "Onbekende rekenomgeving")
        if _bot_busy(session, p.id):
            raise HTTPException(409, "Er is een bot bezig in dit project; wissel als het project stilstaat")
        moved_from, p.compute_target = p.compute_target, body.compute_target
    if body.voice_beta is not None:
        p.voice_beta = body.voice_beta
    if body.memory_gb is not None:
        p.memory_gb = body.memory_gb
    if moved_from is not None:
        # Stop the computer on the old host first: it must not keep running there. The files stay on that host;
        # moving them along is a later step (docs/plans/compute-targets.md).
        from ..sandbox import assign_target, get_sandbox
        try:
            await get_sandbox().stop(p.id)
        except Exception:
            log.exception("could not stop project %s on %s", p.id, moved_from)
        assign_target(p.id, p.compute_target)
        log.info("project %s moved from compute target %s to %s", p.id, moved_from, p.compute_target)
    session.add(p)
    session.commit()
    if body.memory_gb is not None or moved_from is not None:
        from ..sandbox import get_sandbox
        await get_sandbox().set_memory(p.id, p.memory_gb)
    events.publish(p.id, {"type": "project"})  # the coding-run advice and the voice button follow these settings
    return {"id": p.id, "memory_gb": p.memory_gb, "voice_beta": p.voice_beta, "compute_target": p.compute_target}


class DevcontainerIn(BaseModel):
    repo: str = ""  # empty: off, the standard project computer


@router.put("/projects/{project_id}/devcontainer")
async def set_devcontainer(project_id: int, body: DevcontainerIn, admin: db.User = Depends(admin_user),
                           session: Session = Depends(db.get_session)):
    """Build this project's computer from the repo's devcontainer.json (devcontainer.py, decision 034)."""
    if not devcontainer.enabled():
        raise HTTPException(400, "Devcontainers staan uit op deze TeamBots (geen ACR ingesteld)")
    p = _project(session, project_id)
    try:
        p = await devcontainer.set_repo(p.id, body.repo)
    except ValueError as e:
        raise HTTPException(400, str(e))
    log.info("admin %s set the devcontainer repo of project %s to %r", admin.email, p.id, p.devcontainer_repo)
    if p.devcontainer_repo:
        await _start_check(p.id, force=True)
    return devcontainer.status(p)


@router.post("/projects/{project_id}/devcontainer/build")
async def build_devcontainer(project_id: int, _: db.User = Depends(admin_user),
                             session: Session = Depends(db.get_session)):
    """Build again now, also when .devcontainer did not change (e.g. a new version of a feature or base image)."""
    p = _project(session, project_id)
    if not devcontainer.enabled() or not p.devcontainer_repo:
        raise HTTPException(400, "Voor dit project staat geen devcontainer aan")
    await _start_check(p.id, force=True)
    session.refresh(p)
    return devcontainer.status(p)


async def _start_check(project_id: int, force: bool) -> None:
    """Reading the repo needs the project computer, which may first have to start: not in the request."""
    async def run():
        try:
            await devcontainer.check(project_id, force=force)
        except Exception:
            log.exception("devcontainer check of project %s failed", project_id)
    t = asyncio.get_running_loop().create_task(run())
    _background.add(t)
    t.add_done_callback(_background.discard)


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
