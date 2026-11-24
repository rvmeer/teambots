"""Stop the computer of a project nobody used for TB_IDLE_MINUTES. Files stay; the bots' terminals
start fresh on the next use."""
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
        last = p.last_used_at.replace(tzinfo=None)
        if last >= cutoff.replace(tzinfo=None) or _stopped.get(p.id) == last:
            continue
        try:
            await sandbox.stop(p.id)
            _stopped[p.id] = last
        except Exception:
            log.exception("could not stop idle project %s", p.id)
