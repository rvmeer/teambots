"""Planned tasks: a message that the app posts in a chat at set moments (cron) or once (run_at).

A run is an ordinary message from the person who created the task, with @handle of the bot in front; the bot then
starts the usual way (agent.on_human_message). So queue, locks, approvals, DevOps tokens and resuming after a restart
work as for any message, and a run never gets more rights than its creator.

The planner (`loop`) checks every CHECK_SECONDS. A due task is claimed with a conditional UPDATE on next_run_at, so
it starts once even with several processes or during a deploy. A planned moment is skipped (not caught up) when the
app was down for more than MISSED_GRACE, or when the previous run of the task is still busy. A task pauses itself when
its creator left the project, its bot or chat is gone or archived, or MAX_FAILURES runs in a row ended in an error.
"""
import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import update
from sqlmodel import Session, func, select

from . import access, config, db, events

log = logging.getLogger(__name__)

CHECK_SECONDS = 30
MISSED_GRACE = timedelta(hours=1)
MAX_FAILURES = 3
CONTENT_LIMIT = 20_000
_SAMPLE = 60  # consecutive run times checked against the minimum interval

# Cron counts weekdays from Sunday (0 and 7); APScheduler from Monday. Names mean the same in both.
_DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def utc(t: datetime) -> datetime:
    """Aware UTC; the database may give back naive datetimes (which are UTC)."""
    return db.naive_utc(t).replace(tzinfo=timezone.utc)


def _utc_now() -> datetime:
    return utc(db.now())


def zone_name(s: db.Schedule) -> str:
    return s.timezone or config.TIMEZONE


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"onbekende tijdzone '{name}'")


def _trigger(cron: str, tz: str):
    from apscheduler.triggers.cron import CronTrigger
    fields = (cron or "").split()
    if len(fields) != 5:
        raise ValueError("een cron heeft 5 velden: minuut uur dag-van-de-maand maand weekdag (bv. '0 8 * * 1-5')")
    minute, hour, day, month, dow = fields
    dow = re.sub(r"(?<![/\d])([0-7])(?!\d)", lambda m: _DAYS[int(m.group(1))], dow.lower())
    try:
        return CronTrigger(minute=minute, hour=hour, day=day, month=month, day_of_week=dow, timezone=_zone(tz))
    except ValueError as e:
        raise ValueError(f"ongeldige cron '{cron}': {e}")


def next_times(cron: str, tz: str, after: Optional[datetime] = None, n: int = 3) -> list[datetime]:
    """The next n moments of a cron after `after` (default now), in UTC."""
    trigger = _trigger(cron, tz)
    t = utc(after or _utc_now()) + timedelta(microseconds=1)  # strictly after
    out: list[datetime] = []
    while len(out) < n:
        nxt = trigger.get_next_fire_time(None, t)
        if nxt is None:
            break
        out.append(utc(nxt))
        t = nxt + timedelta(seconds=1)
    return out


def check_cron(cron: str, tz: str) -> None:
    """Valid, runs at all, and never more often than SCHEDULE_MIN_MINUTES."""
    times = next_times(cron, tz, n=_SAMPLE)
    if not times:
        raise ValueError(f"cron '{cron}' valt nooit meer")
    gap = timedelta(minutes=config.SCHEDULE_MIN_MINUTES)
    if any(b - a < gap for a, b in zip(times, times[1:])):
        raise ValueError(f"cron '{cron}' draait vaker dan eens per {config.SCHEDULE_MIN_MINUTES} minuten")


def parse_run_at(text: str, tz: str) -> datetime:
    """A one-off moment as ISO 8601 ('2026-11-30T09:00'); without an offset it is local time in tz. In UTC."""
    try:
        t = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"ongeldig tijdstip '{text}', gebruik bv. 2026-11-30T09:00")
    if t.tzinfo is None:
        t = t.replace(tzinfo=_zone(tz))
    t = utc(t)
    if t <= _utc_now():
        raise ValueError("dat tijdstip is al voorbij")
    return t


def local(t: Optional[datetime], tz: str) -> Optional[str]:
    if t is None:
        return None
    return utc(t).astimezone(_zone(tz)).strftime("%Y-%m-%d %H:%M")


def describe(s: db.Schedule) -> str:
    if s.cron:
        return f"cron {s.cron} ({zone_name(s)})"
    return f"eenmalig op {local(s.run_at, zone_name(s))} ({zone_name(s)})"


def _next_run(s: db.Schedule, after: datetime) -> Optional[datetime]:
    if not s.cron:
        return utc(s.run_at) if s.run_at and utc(s.run_at) > utc(after) else None
    times = next_times(s.cron, zone_name(s), after, 1)
    return times[0] if times else None


def schedule_out(session: Session, s: db.Schedule, user: Optional[db.User] = None) -> dict:
    bot = session.get(db.Bot, s.bot_id)
    creator = session.get(db.User, s.created_by)
    last = session.get(db.Turn, s.last_turn_id) if s.last_turn_id else None
    tz = zone_name(s)
    upcoming = []
    if s.enabled and s.cron:
        try:
            upcoming = [local(t, tz) for t in next_times(s.cron, tz, n=3)]
        except ValueError:
            pass
    elif s.enabled and s.next_run_at:
        upcoming = [local(s.next_run_at, tz)]
    out = {"id": s.id, "project_id": s.project_id, "chat_id": s.chat_id, "bot_id": s.bot_id,
           "bot": {"handle": bot.handle, "name": bot.name} if bot else None,
           "created_by": s.created_by, "creator": (creator.name or creator.email) if creator else "?",
           "cron": s.cron, "run_at": local(s.run_at, tz), "timezone": tz, "content": s.content,
           "enabled": s.enabled, "description": describe(s), "next_run_at": db.iso_z(s.next_run_at),
           "upcoming": upcoming, "last_run_at": db.iso_z(s.last_run_at), "last_turn_id": s.last_turn_id,
           "last_status": last.status if last else None, "failures": s.failures, "note": s.note}
    if user is not None:
        out["can_edit"] = user.id == s.created_by
        out["can_manage"] = user.id == s.created_by or access.is_owner(session, user, s.project_id)
    return out


def _publish(s: db.Schedule) -> None:
    events.publish(s.project_id, {"type": "schedules", "chat_id": s.chat_id})


def _usable_chat(chat: Optional[db.Chat], project: db.Project) -> db.Chat:
    if chat is None or chat.deleted_at is not None or chat.project_id != project.id:
        raise ValueError("chat niet gevonden")
    if chat.archived_at is not None:
        raise ValueError(f"chat #{chat.id} {chat.name} is gearchiveerd")
    return chat


def _usable_bot(bot: Optional[db.Bot], project: db.Project) -> db.Bot:
    if bot is None or bot.deleted_at is not None or bot.project_id != project.id:
        raise ValueError("bot niet gevonden in dit project")
    if bot.disabled_at is not None:
        raise ValueError(f"bot @{bot.handle} staat uit")
    return bot


def _check_content(content: str) -> str:
    content = (content or "").strip()
    if not content:
        raise ValueError("de opdracht is leeg")
    if len(content) > CONTENT_LIMIT:
        raise ValueError(f"de opdracht is {len(content)} tekens, het maximum is {CONTENT_LIMIT}")
    return content


def _active_count(session: Session, project_id: int) -> int:
    return session.exec(select(func.count()).select_from(db.Schedule).where(
        db.Schedule.project_id == project_id, db.Schedule.enabled == True,  # noqa: E712
        db.Schedule.deleted_at == None)).one()  # noqa: E711


def _check_limit(session: Session, project_id: int) -> None:
    if _active_count(session, project_id) >= config.SCHEDULE_MAX_PER_PROJECT:
        raise ValueError(f"dit project heeft al {config.SCHEDULE_MAX_PER_PROJECT} actieve geplande opdrachten; "
                         "zet er eerst een uit")


def _set_when(s: db.Schedule, cron: Optional[str], run_at: Optional[str], tz: str) -> None:
    cron, run_at = (cron or "").strip(), (run_at or "").strip()
    if bool(cron) == bool(run_at):
        raise ValueError("geef een cron (terugkerend) of een run_at (eenmalig), niet allebei")
    _zone(tz)
    if cron:
        check_cron(cron, tz)
        s.cron, s.run_at = " ".join(cron.split()), None
    else:
        s.cron, s.run_at = "", parse_run_at(run_at, tz)
    s.timezone = tz


def create(session: Session, project: db.Project, chat: db.Chat, bot: db.Bot, user: db.User, content: str,
           cron: Optional[str] = None, run_at: Optional[str] = None, tz: Optional[str] = None) -> db.Schedule:
    """Raises ValueError with a message for the person or bot that asked."""
    _usable_chat(chat, project)
    _usable_bot(bot, project)
    if access.membership(session, user, project.id) is None:
        raise ValueError("alleen leden van het project kunnen opdrachten plannen")
    _check_limit(session, project.id)
    s = db.Schedule(project_id=project.id, chat_id=chat.id, bot_id=bot.id, created_by=user.id,
                    content=_check_content(content))
    _set_when(s, cron, run_at, tz or config.TIMEZONE)
    s.next_run_at = _next_run(s, _utc_now())
    session.add(s)
    session.commit()
    session.refresh(s)
    _publish(s)
    return s


def change(session: Session, s: db.Schedule, content: Optional[str] = None, cron: Optional[str] = None,
           run_at: Optional[str] = None, tz: Optional[str] = None, enabled: Optional[bool] = None) -> db.Schedule:
    """Edit and/or switch on or off. Switching on again clears the failures and the note."""
    project = session.get(db.Project, s.project_id)
    if content is not None:
        s.content = _check_content(content)
    if cron is not None or run_at is not None or tz is not None:
        if cron is None and run_at is None:  # only the zone changes
            cron, run_at = (s.cron, None) if s.cron else (None, local(s.run_at, zone_name(s)))
        _set_when(s, cron, run_at, tz or zone_name(s))
    if enabled is True and not s.enabled:
        _usable_chat(session.get(db.Chat, s.chat_id), project)
        _usable_bot(session.get(db.Bot, s.bot_id), project)
        _check_limit(session, s.project_id)
        s.failures, s.note = 0, ""
    if enabled is not None:
        s.enabled = enabled
    s.next_run_at = _next_run(s, _utc_now()) if s.enabled else None
    if s.enabled and s.next_run_at is None:
        raise ValueError("deze opdracht heeft geen volgend tijdstip meer; kies een nieuw moment")
    session.add(s)
    session.commit()
    session.refresh(s)
    _publish(s)
    return s


def delete(session: Session, s: db.Schedule) -> None:
    s.deleted_at, s.enabled, s.next_run_at = db.now(), False, None
    session.add(s)
    session.commit()
    _publish(s)


def visible(session: Session, project_id: int, chat_id: Optional[int] = None) -> list[db.Schedule]:
    q = select(db.Schedule).where(db.Schedule.project_id == project_id, db.Schedule.deleted_at == None)  # noqa: E711
    if chat_id is not None:
        q = q.where(db.Schedule.chat_id == chat_id)
    return list(session.exec(q.order_by(db.Schedule.id)).all())


def _blocked(session: Session, s: db.Schedule) -> Optional[str]:
    """Why this task can no longer run, or None."""
    project = session.get(db.Project, s.project_id)
    if project is None or project.archived_at is not None:
        return "het project is gearchiveerd"
    chat = session.get(db.Chat, s.chat_id)
    if chat is None or chat.deleted_at is not None:
        return "de chat is verwijderd"
    if chat.archived_at is not None:
        return "de chat is gearchiveerd"
    bot = session.get(db.Bot, s.bot_id)
    if bot is None or bot.deleted_at is not None:
        return "de bot is verwijderd"
    if bot.disabled_at is not None:
        return f"bot @{bot.handle} staat uit"
    creator = session.get(db.User, s.created_by)
    if creator is None or access.membership(session, creator, s.project_id) is None:
        return "wie de opdracht maakte is geen lid meer van het project"
    return None


def _pause(session: Session, s: db.Schedule, reason: str) -> None:
    from . import agent
    s.enabled, s.next_run_at, s.note = False, None, f"gepauzeerd: {reason}"
    session.add(s)
    session.commit()
    chat = session.get(db.Chat, s.chat_id)
    if chat is not None and chat.deleted_at is None and chat.archived_at is None:
        agent.add_message(session, s.project_id, chat_id=s.chat_id, author_bot_id=s.bot_id, kind="error",
                          content=f"Geplande opdracht {s.id} ({describe(s)}) is gepauzeerd: {reason}. "
                                  "Zet hem weer aan onder Gepland.", meta={"schedule": {"id": s.id}})
    _publish(s)


def _claim(session: Session, s: db.Schedule, now: datetime) -> bool:
    """Move next_run_at on, only if nobody else did since we read it: whoever moves it runs this moment."""
    old = utc(s.next_run_at)
    new = _next_run(s, max(utc(now), old)) if s.cron else None
    res = session.execute(update(db.Schedule).where(
        db.Schedule.id == s.id, db.Schedule.next_run_at == old, db.Schedule.enabled == True)  # noqa: E712
        .values(next_run_at=new, enabled=bool(s.cron) and new is not None))
    session.commit()
    if res.rowcount != 1:
        return False
    session.refresh(s)
    return True


def _post(session: Session, s: db.Schedule, now: datetime) -> Optional[db.Turn]:
    """Post the task as its creator; the bot starts like for a typed message. Must run on the event loop."""
    from . import agent
    project = session.get(db.Project, s.project_id)
    bot = session.get(db.Bot, s.bot_id)
    content = s.content
    if bot not in agent.parse_mentions(content, [bot]):
        content = f"@{bot.handle} {content}"
    m = agent.add_message(session, project.id, chat_id=s.chat_id, author_user_id=s.created_by, kind="text",
                          content=content, meta={"schedule": {"id": s.id, "description": describe(s)}})
    turns = agent.on_human_message(session, project, m)
    turn = next((t for t in turns if t.bot_id == s.bot_id), None)
    s.last_run_at, s.last_turn_id, s.note = now, turn.id if turn else s.last_turn_id, ""
    session.add(s)
    session.commit()
    _publish(s)
    return turn


def _previous(session: Session, s: db.Schedule) -> Optional[db.Turn]:
    return session.get(db.Turn, s.last_turn_id) if s.last_turn_id else None


def _skip(session: Session, s: db.Schedule, note: str) -> None:
    s.note = note
    session.add(s)
    session.commit()
    _publish(s)


def fire(session: Session, s: db.Schedule, now: Optional[datetime] = None) -> Optional[db.Turn]:
    """Run a due task once (claim, checks, post). Returns the started turn, or None when skipped or paused."""
    now = utc(now or _utc_now())
    planned = utc(s.next_run_at)
    reason = _blocked(session, s)
    if reason:
        _pause(session, s, reason)
        return None
    if not _claim(session, s, now):
        return None
    prev = _previous(session, s)
    if prev is not None and prev.status in db.LIVE_TURN:
        _skip(session, s, f"{local(planned, zone_name(s))} overgeslagen: de vorige run liep nog")
        return None
    if now - planned > MISSED_GRACE:
        _skip(session, s, f"{local(planned, zone_name(s))} overgeslagen: TeamBots draaide toen niet")
        return None
    if prev is not None:  # counted right before the next run, so every run counts once
        s.failures = s.failures + 1 if prev.status == "error" else 0
        if s.failures >= MAX_FAILURES:
            _pause(session, s, f"de laatste {MAX_FAILURES} runs eindigden in een fout")
            return None
    return _post(session, s, now)


def run_now(session: Session, s: db.Schedule) -> db.Turn:
    """Run outside the plan ("nu draaien"); the plan itself stays as it is."""
    reason = _blocked(session, s)
    if reason:
        raise ValueError(f"kan niet draaien: {reason}")
    prev = _previous(session, s)
    if prev is not None and prev.status in db.LIVE_TURN:
        raise ValueError("de vorige run loopt nog")
    turn = _post(session, s, _utc_now())
    if turn is None:
        raise ValueError("de bot is niet gestart")
    return turn


def fire_due(now: Optional[datetime] = None) -> int:
    """Run every task that is due. Must run on the event loop. Returns how many runs started."""
    from . import agent
    if agent.shutting_down():
        return 0
    now = utc(now or _utc_now())
    started = 0
    with Session(db.get_engine()) as session:
        due = session.exec(select(db.Schedule).where(
            db.Schedule.enabled == True, db.Schedule.deleted_at == None,  # noqa: E712, E711
            db.Schedule.next_run_at != None, db.Schedule.next_run_at <= now)  # noqa: E711
            .order_by(db.Schedule.next_run_at)).all()
        for s in due:
            try:
                if fire(session, s, now) is not None:
                    started += 1
            except Exception:
                session.rollback()
                log.exception("planned task %s failed to start", s.id)
    return started


async def loop() -> None:
    while True:
        await asyncio.sleep(CHECK_SECONDS)
        try:
            fire_due()
        except Exception:
            log.exception("schedule check failed")
