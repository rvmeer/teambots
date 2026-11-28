"""Planned tasks (app/schedules.py): list, create, change, delete and run now.

Every member may plan tasks; they run as whoever created them. Only the creator may change a task or run it now;
the creator or an owner of the project may switch it off or delete it."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from .. import access, agent, config, db, schedules
from ..auth import current_user

router = APIRouter(prefix="/api")


class ScheduleIn(BaseModel):
    bot_id: int
    content: str
    cron: Optional[str] = None
    run_at: Optional[str] = None  # ISO 8601; without an offset local time in `timezone`
    timezone: Optional[str] = None


class ScheduleChange(BaseModel):
    content: Optional[str] = None
    cron: Optional[str] = None
    run_at: Optional[str] = None
    timezone: Optional[str] = None
    enabled: Optional[bool] = None


def _own(session: Session, user: db.User, schedule_id: int) -> db.Schedule:
    s = session.get(db.Schedule, schedule_id)
    if s is None or s.deleted_at is not None:
        raise HTTPException(404, "Geplande opdracht niet gevonden")
    access.member_project(session, user, s.project_id)
    return s


def _manage(session: Session, user: db.User, s: db.Schedule) -> None:
    if user.id != s.created_by and not access.is_owner(session, user, s.project_id):
        raise HTTPException(403, "Alleen wie de opdracht maakte of een eigenaar van het project mag dit")


def _edit(user: db.User, s: db.Schedule) -> None:
    if user.id != s.created_by:
        raise HTTPException(403, "Alleen wie de opdracht maakte mag hem wijzigen of starten; hij draait namens hem")


@router.get("/projects/{project_id}/schedules")
def list_schedules(project_id: int, chat_id: Optional[int] = None, user: db.User = Depends(current_user),
                   session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    return [schedules.schedule_out(session, s, user) for s in schedules.visible(session, p.id, chat_id)]


@router.get("/schedules/preview")
def preview(cron: str, timezone: Optional[str] = None, user: db.User = Depends(current_user)):
    """The next run times of a cron, for the form; 400 with the reason when it is not allowed."""
    tz = timezone or config.TIMEZONE
    try:
        schedules.check_cron(cron, tz)
        return {"timezone": tz, "upcoming": [schedules.local(t, tz) for t in schedules.next_times(cron, tz, n=3)]}
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/chats/{chat_id}/schedules")
def create_schedule(chat_id: int, body: ScheduleIn, user: db.User = Depends(current_user),
                    session: Session = Depends(db.get_session)):
    c, p = access.member_chat(session, user, chat_id)
    try:
        s = schedules.create(session, p, c, session.get(db.Bot, body.bot_id), user, body.content,
                             body.cron, body.run_at, body.timezone)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return schedules.schedule_out(session, s, user)


@router.patch("/schedules/{schedule_id}")
def change_schedule(schedule_id: int, body: ScheduleChange, user: db.User = Depends(current_user),
                    session: Session = Depends(db.get_session)):
    s = _own(session, user, schedule_id)
    only_off = body.enabled is False and all(v is None for v in (body.content, body.cron, body.run_at, body.timezone))
    if only_off:
        _manage(session, user, s)
    else:
        _edit(user, s)
    try:
        s = schedules.change(session, s, body.content, body.cron, body.run_at, body.timezone, body.enabled)
    except ValueError as e:
        session.rollback()
        raise HTTPException(400, str(e))
    return schedules.schedule_out(session, s, user)


@router.delete("/schedules/{schedule_id}")
def delete_schedule(schedule_id: int, user: db.User = Depends(current_user),
                    session: Session = Depends(db.get_session)):
    s = _own(session, user, schedule_id)
    _manage(session, user, s)
    schedules.delete(session, s)
    return {"ok": True}


@router.post("/schedules/{schedule_id}/run")
async def run_schedule(schedule_id: int, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    s = _own(session, user, schedule_id)
    _edit(user, s)
    try:
        turn = schedules.run_now(session, s)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True, "turn": agent.turn_out(turn)}
