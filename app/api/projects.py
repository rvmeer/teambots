"""Projects, members and invites."""
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import access, coding, config, db, events, llm, people, private_instance, ssh_keys
from .. import router as mention_router
from ..auth import current_user
from .chats import chats_out, unread_mentions
from ..scm.base import get_provider

router = APIRouter(prefix="/api")


class ProjectIn(BaseModel):
    name: str
    description: str = ""


class ProjectPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    agents_md: str | None = None
    max_parallel_coding: int | None = None  # owner only; null follows the advice
    auto_mention: bool | None = None  # owner only: every message without @ costs a call to the router model
    github_models_org: str | None = None  # owner only: GitHub Models billed to this organisation; "" = the person


class OwnerIn(BaseModel):
    owner: bool


def _scm(p: db.Project) -> dict | None:
    if not p.scm_provider:
        return None
    try:
        label = get_provider(p.scm_provider).label
    except ValueError:
        label = p.scm_provider
    return {"provider": p.scm_provider, "label": label, "org": p.scm_org, "project": p.scm_project}


def project_out(session: Session, p: db.Project, user: db.User) -> dict:
    return {"id": p.id, "name": p.name, "description": p.description, "agents_md": p.agents_md,
            "role": "owner" if access.is_owner(session, user, p.id) else "member", "scm": _scm(p),
            "coding": coding.coding_out(p), "auto_mention": _auto_mention(p),
            "voice": {"enabled": p.voice_beta},
            "github_models": {"available": llm.github_enabled(), "org": p.github_models_org or ""},
            "chats": chats_out(session, p, user)}


def _auto_mention(p: db.Project) -> dict:
    available = mention_router.available()
    return {"enabled": p.auto_mention and available, "available": available}


def member_projects(session: Session, user: db.User) -> list[tuple[db.Project, str]]:
    """The projects this person is an active member of (not archived), by name, with their role."""
    return session.exec(select(db.Project, db.Membership.role).join(
        db.Membership, db.Membership.project_id == db.Project.id).where(
        db.Membership.user_id == user.id, db.Membership.removed_at == None,  # noqa: E711
        db.Project.archived_at == None).order_by(db.Project.name)).all()  # noqa: E711


@router.get("/projects")
def list_projects(user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    found = member_projects(session, user)
    rows, roles = [p for p, _ in found], {p.id: role for p, role in found}
    chats = session.exec(select(db.Chat.id, db.Chat.project_id).where(
        db.Chat.project_id.in_([p.id for p in rows]), db.Chat.deleted_at == None)).all()  # noqa: E711
    per_chat = unread_mentions(session, user, [cid for cid, _ in chats])
    unread: dict[int, int] = {}
    for cid, pid in chats:
        unread[pid] = unread.get(pid, 0) + per_chat.get(cid, 0)
    return [{"id": p.id, "name": p.name, "description": p.description,
             "role": "owner" if roles[p.id] == "owner" else "member", "scm": _scm(p),
             "unread": unread.get(p.id, 0), "last_used_at": db.iso_z(p.last_used_at)} for p in rows]


@router.post("/projects")
def create_project(body: ProjectIn, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Naam is verplicht")
    with private_instance.project_creation(session):
        p = db.Project(name=name, description=body.description.strip(), owner_id=user.id)
        session.add(p)
        session.commit()
        session.refresh(p)
        session.add(db.Membership(project_id=p.id, user_id=user.id, role="owner"))
        session.add(db.Chat(project_id=p.id, name="algemeen", created_by=user.id))
        session.commit()
    return project_out(session, p, user)


@router.get("/projects/{project_id}")
def get_project(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    return project_out(session, access.member_project(session, user, project_id), user)


@router.patch("/projects/{project_id}")
def patch_project(project_id: int, body: ProjectPatch, user: db.User = Depends(current_user),
                  session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    if "max_parallel_coding" in body.model_fields_set:
        if not access.is_owner(session, user, p.id):
            raise HTTPException(403, "Alleen een eigenaar van het project mag het aantal coding-runs aanpassen")
        value = body.max_parallel_coding
        if value is not None and value not in coding.MAX_PARALLEL_CHOICES:
            raise HTTPException(400, f"Kies {coding.MAX_PARALLEL_CHOICES.start} t/m "
                                     f"{coding.MAX_PARALLEL_CHOICES.stop - 1} coding-runs tegelijk, of het advies")
        p.max_parallel_coding = value
    if body.auto_mention is not None:
        if not access.is_owner(session, user, p.id):
            raise HTTPException(403, "Alleen een eigenaar van het project mag automatische mentions aan- of uitzetten")
        if body.auto_mention and not mention_router.available():
            raise HTTPException(400, "Automatische mentions zijn op deze server niet ingesteld (TB_ROUTER_MODEL)")
        p.auto_mention = body.auto_mention
    if body.github_models_org is not None:
        if not access.is_owner(session, user, p.id):
            raise HTTPException(403, "Alleen een eigenaar van het project mag de GitHub-organisatie voor modellen kiezen")
        org = body.github_models_org.strip()
        if org and not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", org):
            raise HTTPException(400, "Geen geldige naam van een GitHub-organisatie")
        p.github_models_org = org or None
    for field, value in body.model_dump(exclude_none=True, exclude={"max_parallel_coding", "auto_mention",
                                                                    "github_models_org"}).items():
        if field == "name" and not value.strip():
            raise HTTPException(400, "Naam is verplicht")
        setattr(p, field, value.strip() if field == "name" else value)
    session.add(p)
    session.commit()
    events.publish(p.id, {"type": "project"})
    return project_out(session, p, user)


class MemberPatch(BaseModel):
    description: str


def member_out(u: db.User, m: db.Membership) -> dict:
    return {"user_id": u.id, "email": u.email, "name": u.name, "role": "owner" if m.role == "owner" else "member",
            "handle": m.handle, "description": m.description}


@router.get("/projects/{project_id}/members")
def list_members(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    return [member_out(u, m) for u, m in people.team(session, p.id)]


@router.patch("/projects/{project_id}/members/{user_id}")
def patch_member(project_id: int, user_id: int, body: MemberPatch, user: db.User = Depends(current_user),
                 session: Session = Depends(db.get_session)):
    """Everyone edits their own role; the owners edit everyone's."""
    p = access.member_project(session, user, project_id)
    if user_id != user.id and not access.is_owner(session, user, p.id):
        raise HTTPException(403, "Alleen een eigenaar of de persoon zelf kan deze rol aanpassen")
    if len(body.description) > people.DESCRIPTION_LIMIT:
        raise HTTPException(400, f"Maximaal {people.DESCRIPTION_LIMIT} tekens")
    found = next(((u, m) for u, m in people.team(session, p.id) if u.id == user_id), None)
    if found is None:
        raise HTTPException(404, "Lid niet gevonden")
    u, m = found
    m.description = body.description.strip()
    session.add(m)
    session.commit()
    events.publish(p.id, {"type": "members"})
    return member_out(u, m)


@router.delete("/projects/{project_id}/members/{user_id}")
async def remove_member(project_id: int, user_id: int, user: db.User = Depends(current_user),
                        session: Session = Depends(db.get_session)):
    """An owner removes any member, other owners and themselves included, as long as one owner stays. Their SSH
    keys leave the project computer (and open SSH sessions close)."""
    p = access.owner_project(session, user, project_id)
    access.remove_member(session, p, user_id)
    if session.exec(select(db.SshKey.id).where(db.SshKey.project_id == p.id, db.SshKey.user_id == user_id)).first():
        await ssh_keys.sync_quietly(session, p)
    events.publish(p.id, {"type": "members"})
    return {"ok": True}


@router.put("/projects/{project_id}/members/{user_id}/owner")
def set_owner(project_id: int, user_id: int, body: OwnerIn, user: db.User = Depends(current_user),
              session: Session = Depends(db.get_session)):
    """Make a member owner, or an owner member again. All owners are equal; one owner always stays."""
    p = access.owner_project(session, user, project_id)
    m = access.set_owner(session, p, user_id, body.owner)
    events.publish(p.id, {"type": "members"})
    return member_out(session.get(db.User, user_id), m)


def _invite_out(inv: db.Invite) -> dict:
    return {"id": inv.id, "code": inv.code, "url": f"{config.PUBLIC_URL}/?invite={inv.code}",
            "created_at": inv.created_at.isoformat()}


@router.get("/projects/{project_id}/invites")
def list_invites(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.owner_project(session, user, project_id)
    rows = session.exec(select(db.Invite).where(db.Invite.project_id == p.id,
                                                db.Invite.revoked_at == None)).all()  # noqa: E711
    return [_invite_out(i) for i in rows]


@router.post("/projects/{project_id}/invites")
def create_invite(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.owner_project(session, user, project_id)
    if private_instance.enabled() and not private_instance.is_owner(user):
        raise HTTPException(403, "Alleen de eigenaar van de privé-instance mag mensen uitnodigen")
    inv = db.Invite(code=secrets.token_urlsafe(16), project_id=p.id, created_by=user.id)
    session.add(inv)
    session.commit()
    session.refresh(inv)
    return _invite_out(inv)


@router.delete("/projects/{project_id}/invites/{invite_id}")
def revoke_invite(project_id: int, invite_id: int, user: db.User = Depends(current_user),
                  session: Session = Depends(db.get_session)):
    p = access.owner_project(session, user, project_id)
    inv = session.get(db.Invite, invite_id)
    if inv is None or inv.project_id != p.id:
        raise HTTPException(404, "Uitnodiging niet gevonden")
    inv.revoked_at = db.now()
    session.add(inv)
    session.commit()
    return {"ok": True}


@router.post("/invites/{code}/accept")
def accept_invite(code: str, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    inv = session.exec(select(db.Invite).where(db.Invite.code == code)).first()
    p = session.get(db.Project, inv.project_id) if inv else None
    if inv is None or inv.revoked_at is not None or p is None or p.archived_at is not None:
        raise HTTPException(404, "Uitnodiging ongeldig of ingetrokken")
    m = session.exec(select(db.Membership).where(db.Membership.project_id == p.id,
                                                 db.Membership.user_id == user.id)).first()
    if m is None:
        session.add(db.Membership(project_id=p.id, user_id=user.id, role="member"))
    elif m.removed_at is not None:
        m.removed_at = None
        m.role = "member"  # an invite always makes a member (decision 010), also for a removed owner
        session.add(m)
    session.commit()
    events.publish(p.id, {"type": "members"})
    return {"project_id": p.id}
