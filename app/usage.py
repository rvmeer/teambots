"""Model use per project, bot and turn, with an estimated cost: the data behind the project overview.

Chat bots and OpenCode: tokens of every model call times the list price below. Claude Code: its own total per run
(total_cost_usd), so the bridge does not count those calls again. Calls outside a turn (the router) are not
counted. Prices are public list prices in USD per million tokens, an estimate: the invoice of the AI Foundry is
leading.
"""
import contextvars
import logging

from sqlmodel import Session

from . import db, telemetry

log = logging.getLogger(__name__)

# (input, output, cache read, cache write) of the latest model call in this context, for its trace (llm.chat).
last_counted: contextvars.ContextVar[tuple | None] = contextvars.ContextVar("teambots_last_usage", default=None)

# (input, output, cache read) in USD per million tokens. Longest prefix of the model name wins; cache writes cost
# 1.25x input (Anthropic). A model without a price gets cost None ("onbekend") but its tokens are still counted.
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-fable-5-2": (8.0, 40.0, 0.20),
    "claude-fable": (10.0, 50.0, 1.0),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-opus": (5.0, 25.0, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-sonnet-5": (2.0, 10.0, 0.20),
    "claude-sonnet": (3.0, 15.0, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-haiku": (1.0, 5.0, 0.10),
    "gpt-4o-mini": (0.15, 0.60, 0.075),
    "gpt-4o": (2.50, 10.0, 1.25),
    "gpt-4.1-nano": (0.10, 0.40, 0.025),
    "gpt-4.1-mini": (0.40, 1.60, 0.10),
    "gpt-4.1": (2.0, 8.0, 0.50),
    "gpt-5-nano": (0.05, 0.40, 0.005),
    "gpt-5-mini": (0.25, 2.0, 0.025),
    "gpt-5": (1.25, 10.0, 0.125),
    "o3": (2.0, 8.0, 0.50),
    "o4-mini": (1.10, 4.40, 0.275),
}


def price(model: str) -> tuple[float, float, float] | None:
    name = model.lower()
    matches = [p for p in PRICES if name.startswith(p)]
    return PRICES[max(matches, key=len)] if matches else None


def estimate(model: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0) -> float | None:
    p = price(model)
    if p is None:
        return None
    fresh = max(inp - cache_read - cache_write, 0)
    return (fresh * p[0] + cache_write * p[0] * 1.25 + cache_read * p[2] + out * p[1]) / 1_000_000


def _save(row: db.Usage) -> None:
    try:
        with Session(db.get_engine()) as session:
            session.add(row)
            session.commit()
    except Exception:  # never let bookkeeping break a turn
        log.exception("could not store model usage")


def record(model: str, usage: dict | None, span=None, cost_usd: float | None = None) -> None:
    """Telemetry as before, and a Usage row for the current turn (if any). cost_usd: a total the caller already
    knows (Claude Code); otherwise estimated from the tokens."""
    counted = telemetry.record_usage(model, usage, span)
    last_counted.set(counted)
    attrs = telemetry._turn_attrs.get()
    project_id = attrs.get("teambots.project.id")
    if project_id is None or (counted is None and cost_usd is None):
        return
    inp, out, cache_read, cache_write = counted or (0, 0, 0, 0)
    if cost_usd is None:
        cost_usd = estimate(model, inp, out, cache_read, cache_write)
    _save(db.Usage(project_id=project_id, bot_id=attrs.get("teambots.bot.id"), turn_id=attrs.get("teambots.turn.id"),
                   model=model, input_tokens=inp, output_tokens=out, cache_read_tokens=cache_read,
                   cache_write_tokens=cache_write, cost_usd=cost_usd))
