"""Automatic @mention: for a person's message without @, a decision model (decision.py) guesses from the
conversation who it is meant for. When it is sure enough, the message gets that @handle in front, and from there
it goes as if the person had typed it: a bot starts a turn, a person gets a mention.

Off unless TB_ROUTER_MODEL is set and the project has auto_mention on. Never blocks a message: on an error, a
timeout or an unclear answer, the message goes without mention.
"""
import asyncio
import logging
from dataclasses import dataclass

from sqlmodel import Session, select

from . import config, db, decision, people

HISTORY_MESSAGES = 12
TEXT_LIMIT = 600          # characters per message in the state
DESCRIPTION_LIMIT = 300   # characters of a bot's instructions or a person's role
SUGGEST_MIN = 0.25        # in doubt, the author is offered every participant at least this likely (at most 3)
GENERAL = "_algemeen"     # the fallback option; a handle never starts with "_"
QUESTION = "ontvanger"
INSTRUCTIONS = ("Bepaal aan wie 'nieuw_bericht' primair is gericht, op basis van de gespreksgeschiedenis en de "
                "inhoud. Kies '" + GENERAL + "' als het bericht aan de hele groep gaat, aan niemand in het "
                "bijzonder, of als niet duidelijk is wie bedoeld wordt.")

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Suggestion:
    handle: str
    confidence: float
    is_bot: bool


def available() -> bool:
    return bool(config.ROUTER_MODEL)


def _short(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _participants(session: Session, project_id: int, author_id: int) -> tuple[list[dict], dict[str, str], dict]:
    """(state entries, criteria per handle, handle -> is_bot) for everyone the author could mean."""
    entries, criteria, kinds = [], {}, {}
    for user, m in people.team(session, project_id):
        if not m.handle:
            continue
        name = user.name or user.email
        role = _short(m.description, DESCRIPTION_LIMIT)
        entries.append({"id": m.handle, "naam": name, "soort": "mens", "rol": role})
        if user.id == author_id:
            continue  # someone does not address themselves; they stay in the state as a speaker
        criteria[m.handle] = (f"Het bericht is gericht aan {name} (mens, @{m.handle})"
                              + (f", rol: {role}" if role else "") + ", of reageert op wat die zei of vroeg.")
        kinds[m.handle] = False
    bots = session.exec(select(db.Bot).where(db.Bot.project_id == project_id,
                                             db.Bot.deleted_at == None, db.Bot.disabled_at == None).order_by(db.Bot.id)).all()  # noqa: E711
    for b in bots:
        if b.owner_user_id is not None and b.owner_user_id != author_id:
            continue  # someone else's personal bot: the author cannot address it
        about = _short(b.instructions, DESCRIPTION_LIMIT)
        entries.append({"id": b.handle, "naam": b.name, "soort": "bot", "rol": about})
        criteria[b.handle] = (f"Het bericht vraagt de bot {b.name} (@{b.handle}) iets te doen, of beantwoordt een "
                              "vraag van die bot" + (f". Taak van de bot: {about}" if about else "."))
        kinds[b.handle] = True
    return entries, criteria, kinds


def _history(session: Session, chat_id: int, names: dict, upto_id: int | None) -> list[dict]:
    q = select(db.Message).where(db.Message.chat_id == chat_id, db.Message.kind == "text")
    if upto_id is not None:
        q = q.where(db.Message.id < upto_id)
    rows = session.exec(q.order_by(db.Message.id.desc()).limit(HISTORY_MESSAGES)).all()
    return [{"afzender": names.get(("bot", m.author_bot_id) if m.author_bot_id else ("user", m.author_user_id), "?"),
             "tekst": _short(m.content, TEXT_LIMIT)} for m in reversed(rows)]


def build_request(session: Session, project: db.Project, chat_id: int, author: db.User, text: str,
                  upto_id: int | None = None):
    """(state, criteria, handle -> is_bot), or None when there is nobody to choose. The history is the chat so
    far, or only what came before message upto_id (app/eval_router.py)."""
    entries, criteria, kinds = _participants(session, project.id, author.id)
    if not criteria:
        return None
    names = {("user", u.id): m.handle for u, m in people.team(session, project.id)}
    names |= {("bot", b.id): b.handle for b in session.exec(select(db.Bot).where(db.Bot.project_id == project.id)).all()}
    state = {"deelnemers": entries, "gespreksgeschiedenis": _history(session, chat_id, names, upto_id),
             "nieuw_bericht": {"afzender": names.get(("user", author.id), author.name or author.email),
                               "tekst": _short(text, TEXT_LIMIT * 2)}}
    return state, criteria | {GENERAL: "Het bericht is aan de hele groep gericht, aan niemand in het bijzonder, "
                                       "of het is onduidelijk wie bedoeld wordt."}, kinds


def decide(answer: decision.Choice, kinds: dict[str, bool]) -> Suggestion | None:
    """The rule: a real participant, sure enough (higher bar for bots), and clearly ahead of number two."""
    if answer.choice == GENERAL or answer.choice not in kinds:
        return None
    is_bot = kinds[answer.choice]
    top = answer.probabilities.get(answer.choice, answer.confidence)
    second = max((p for k, p in answer.probabilities.items() if k != answer.choice), default=0.0)
    threshold = config.ROUTER_THRESHOLD_BOT if is_bot else config.ROUTER_THRESHOLD_HUMAN
    if top < threshold or top - second < config.ROUTER_MARGIN:
        return None
    return Suggestion(answer.choice, round(top, 3), is_bot)


def options(answer: decision.Choice | None, kinds: dict[str, bool], first: bool = False) -> list[Suggestion]:
    """In doubt: the likely recipients to offer the author, most likely first. None when the model mostly thinks
    the message is for everyone. The first message of a chat has no conversation to go on, so the model nearly
    always says "everyone" and nobody would react: there the author always gets the most likely ones, bots first
    when the model gave no answer at all."""
    if answer is None:
        probs = {}
    else:
        probs = answer.probabilities or {answer.choice: answer.confidence}
        if probs.get(GENERAL, 0.0) >= 0.5 and not first:
            return []
    floor = 0.0 if first else SUGGEST_MIN
    found = sorted(((p, h) for h, p in probs.items() if h in kinds and p >= floor), key=lambda x: -x[0])
    if first:
        rest = [h for h in sorted(kinds, key=lambda h: not kinds[h]) if h not in probs]
        found += [(0.0, h) for h in rest]
    return [Suggestion(h, round(p, 3), kinds[h]) for p, h in found[:3]]


async def ask(state: dict, criteria: dict[str, str]) -> decision.Choice:
    return await asyncio.wait_for(
        decision.choose(config.ROUTER_MODEL, state, QUESTION, INSTRUCTIONS, criteria, config.ROUTER_TIMEOUT),
        config.ROUTER_TIMEOUT)


async def suggest(session: Session, project: db.Project, chat_id: int, author: db.User,
                  text: str) -> tuple[Suggestion | None, list[Suggestion]]:
    """(who this message without @ is meant for, or None; in doubt, the options to offer the author). Never raises."""
    if not available() or not project.auto_mention:
        return None, []
    try:
        request = build_request(session, project, chat_id, author, text)
        if request is None:
            return None, []
        state, criteria, kinds = request
    except Exception as e:  # noqa: BLE001 — routing is a nicety; the message always goes
        log.warning("auto-mention overgeslagen in chat %s: %s", chat_id, e or type(e).__name__)
        return None, []
    first = not state["gespreksgeschiedenis"]
    try:
        answer = await ask(state, criteria)
    except Exception as e:  # noqa: BLE001
        log.warning("auto-mention overgeslagen in chat %s: %s", chat_id, e or type(e).__name__)
        return None, (options(None, kinds, first) if first else [])
    hit = decide(answer, kinds)
    return hit, ([] if hit else options(answer, kinds, first))
