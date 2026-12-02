"""Settings for the whole TeamBots instance, set by an admin in Beheer (stored in AppSetting).

foundry_blocked: no calls to the AI Foundry for any project, to save costs (Ralf, 02-12). Project bots on a Foundry
model then say so in the chat instead of running; the bridge (Claude Code, OpenCode), choice questions and voice
refuse too. Personal bots on the person's own GitHub, Copilot or Claude account keep working: they cost the project
nothing. Read with a short cache, because every model call asks.
"""
import time

from sqlmodel import Session

from . import db

FOUNDRY_BLOCKED = "foundry_blocked"
FOUNDRY_BLOCKED_TEXT = ("AI Foundry staat tijdelijk dicht (een TeamBots-admin heeft het in Beheer uitgezet om kosten "
                        "te besparen); projectbots draaien nu niet, persoonlijke bots op je eigen account wel")
CACHE_SECONDS = 5
_cache: dict[str, tuple[float, str]] = {}


def get(key: str, default: str = "") -> str:
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    with Session(db.get_engine()) as session:
        row = session.get(db.AppSetting, key)
    value = row.value if row else default
    _cache[key] = (time.monotonic(), value)
    return value


def put(session: Session, key: str, value: str, user_id: int | None) -> None:
    row = session.get(db.AppSetting, key) or db.AppSetting(key=key)
    row.value, row.updated_by, row.updated_at = value, user_id, db.now()
    session.add(row)
    session.commit()
    _cache.pop(key, None)


def foundry_blocked() -> bool:
    return get(FOUNDRY_BLOCKED) == "1"


def uses_foundry(bot: db.Bot) -> bool:
    """A project bot runs on the Foundry; a personal bot on its owner's own account (GitHub, Copilot, Claude)."""
    from . import llm
    return bot.engine not in db.PERSONAL_ENGINES and not bot.model.startswith(llm.GITHUB_PREFIX)
