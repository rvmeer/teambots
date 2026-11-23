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


def owner_project(session: Session, user: db.User, project_id: int) -> db.Project:
    project = member_project(session, user, project_id)
    if project.owner_id != user.id:
        raise HTTPException(403, "Alleen de eigenaar van het project mag dit")
    return project


def member_chat(session: Session, user: db.User, chat_id: int) -> tuple[db.Chat, db.Project]:
    chat = session.get(db.Chat, chat_id)
    if chat is None or chat.deleted_at is not None:
        raise HTTPException(404, "Chat niet gevonden")
    return chat, member_project(session, user, chat.project_id)


def member_bot(session: Session, user: db.User, bot_id: int) -> tuple[db.Bot, db.Project]:
    bot = session.get(db.Bot, bot_id)
    if bot is None or bot.deleted_at is not None:
        raise HTTPException(404, "Bot niet gevonden")
    return bot, member_project(session, user, bot.project_id)
