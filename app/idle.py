"""Stop the computer of a project nobody used for TB_IDLE_MINUTES. Files stay; the bots' terminals
start fresh on the next use.

A computer still running on an older image (after a deploy changed sandbox/) is stopped as soon as no bot works
in its project, so its next use starts it on the new image."""
import logging
from datetime import timedelta

from sqlmodel import Session, select

from . import config, db

log = logging.getLogger(__name__)

_stopped: dict[int, object] = {}  # project id -> last_used_at when it was stopped


async def stop_idle_projects(sandbox) -> None:
    cutoff = db.now() - timedelta(minutes=config.IDLE_MINUTES)
    with Session(db.get_engine()) as session:
        rows = session.exec(select(db.Project).where(db.Project.last_used_at != None)).all()  # noqa: E711
    for p in rows:
        last = db.naive_utc(p.last_used_at)
        if last >= db.naive_utc(cutoff) or _stopped.get(p.id) == last:
            continue
        try:
            await sandbox.stop(p.id)
            _stopped[p.id] = last
        except Exception:
            log.exception("could not stop idle project %s", p.id)


def busy(session: Session, project_id: int) -> bool:
    """Whether a bot has a queued or running turn in the project."""
    return session.exec(select(db.Turn.id).join(db.Chat, db.Chat.id == db.Turn.chat_id).where(
        db.Chat.project_id == project_id, db.Turn.status.in_(db.LIVE_TURN))).first() is not None


async def refresh_outdated_projects(sandbox) -> list[int]:
    """Stop the computers on an older image in projects where no bot is busy; returns their project ids."""
    with Session(db.get_engine()) as session:
        ids = session.exec(select(db.Project.id).where(db.Project.archived_at == None)).all()  # noqa: E711
    stopped = []
    for pid in ids:
        try:
            if not await sandbox.outdated(pid):
                continue
            with Session(db.get_engine()) as session:  # checked right before the stop: a turn may just have started
                if busy(session, pid):
                    continue
            await sandbox.stop(pid)
            stopped.append(pid)
            log.info("project %s: computer stopped to move to the new image", pid)
        except Exception:
            log.exception("could not refresh the computer of project %s", pid)
    return stopped
