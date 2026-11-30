"""Every access rule. A project that is archived, or that the user is not an active member of,
does not exist for that user (404); admins get no exception here."""
from fastapi import HTTPException
from sqlmodel import Session, select

from . import db


def membership(session: Session, user: db.User, project_id: int) -> db.Membership | None:
    return session.exec(select(db.Membership).where(
        db.Membership.project_id == project_id, db.Membership.user_id == user.id,
        db.Membership.removed_at == None)).first()  # noqa: E711


def member_project(session: Session, user: db.User, project_id: int) -> db.Project:
    project = session.get(db.Project, project_id)
    if project is None or project.archived_at is not None or membership(session, user, project_id) is None:
        raise HTTPException(404, "Project niet gevonden")
    return project


def is_owner(session: Session, user: db.User, project_id: int) -> bool:
    """Ownership lives in Membership.role; a project can have several owners, all equal."""
    m = membership(session, user, project_id)
    return m is not None and m.role == "owner"


def owner_project(session: Session, user: db.User, project_id: int) -> db.Project:
    project = member_project(session, user, project_id)
    if not is_owner(session, user, project_id):
        raise HTTPException(403, "Alleen een eigenaar van het project mag dit")
    return project


def _active_members(session: Session, project_id: int) -> list[db.Membership]:
    return session.exec(select(db.Membership).where(db.Membership.project_id == project_id,
                                                    db.Membership.removed_at == None)).all()  # noqa: E711


def _guard_last_owner(session: Session, m: db.Membership) -> None:
    """At least one owner always stays: the last owner cannot become a member or leave the project."""
    if m.role == "owner" and not any(o.id != m.id and o.role == "owner" for o in _active_members(session, m.project_id)):
        raise HTTPException(409, "Een project heeft altijd minstens één eigenaar; maak eerst een ander lid eigenaar")


def set_owner(session: Session, project: db.Project, user_id: int, make_owner: bool) -> db.Membership:
    """Make a member owner or back member. The one place for these rules; the project owners and the admin screen
    both come here. Only someone who already is a member can become owner."""
    m = next((m for m in _active_members(session, project.id) if m.user_id == user_id), None)
    if m is None:
        raise HTTPException(400, "Alleen leden kunnen eigenaar worden")
    if not make_owner:
        _guard_last_owner(session, m)
    m.role = "owner" if make_owner else "member"
    session.add(m)
    session.commit()
    return m


def remove_member(session: Session, project: db.Project, user_id: int) -> None:
    m = next((m for m in _active_members(session, project.id) if m.user_id == user_id), None)
    if m is None:
        raise HTTPException(404, "Lid niet gevonden")
    _guard_last_owner(session, m)
    m.removed_at = db.now()
    session.add(m)
    session.commit()


def member_chat(session: Session, user: db.User, chat_id: int) -> tuple[db.Chat, db.Project]:
    chat = session.get(db.Chat, chat_id)
    if chat is None or chat.deleted_at is not None:
        raise HTTPException(404, "Chat niet gevonden")
    return chat, member_project(session, user, chat.project_id)


def project_chat(session: Session, project: db.Project, chat_id: int | None, what: str = "Chat") -> db.Chat:
    """A chat of this project (the caller already checked the project) that is not deleted; else 404 for `what`."""
    chat = session.get(db.Chat, chat_id) if chat_id is not None else None
    if chat is None or chat.deleted_at is not None or chat.project_id != project.id:
        raise HTTPException(404, f"{what} niet gevonden")
    return chat


def may_use_bot(bot: db.Bot, user_id: int | None) -> bool:
    """A project bot is for every member; a personal bot only for its owner (seeing, setting, addressing)."""
    return bot.owner_user_id is None or bot.owner_user_id == user_id


def member_bot(session: Session, user: db.User, bot_id: int) -> tuple[db.Bot, db.Project]:
    bot = session.get(db.Bot, bot_id)
    if bot is None or bot.deleted_at is not None or not may_use_bot(bot, user.id):
        raise HTTPException(404, "Bot niet gevonden")
    return bot, member_project(session, user, bot.project_id)
