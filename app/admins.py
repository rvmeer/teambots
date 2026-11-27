"""Admins: a comma-separated list of email addresses in Key Vault secret `teambots-admins`.

Read again every 5 minutes; when Key Vault fails, the last known list stays in force.
"""
import logging
import time

from .secrets import get_secret

log = logging.getLogger(__name__)

CACHE_SECONDS = 300
_admins: set[str] = set()
_loaded_at: float | None = None


def refresh_admins() -> None:
    global _admins, _loaded_at
    try:
        raw = get_secret("teambots-admins")
        _admins = {e.strip().lower() for e in raw.split(",") if e.strip()}
    except Exception:
        log.exception("could not read teambots-admins; keeping the last list")
    _loaded_at = time.monotonic()


def is_admin(email: str) -> bool:
    if _loaded_at is None or time.monotonic() - _loaded_at >= CACHE_SECONDS:
        refresh_admins()
    return bool(email) and email.strip().lower() in _admins
