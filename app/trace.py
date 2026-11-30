"""Traceability: what a turn did, so we can find back later why something went right or wrong
(docs/decisions/029-herleidbaarheid.md).

Per turn: every model call (LlmCall, with the full request and response) and every tool call (ToolCall, with its
arguments, output and outcome). Content is masked for project secrets before it is stored and wiped after
config.TRACE_DAYS (purge_expired); what remains is metadata: model, tokens, duration, status, hashes.

Storage stays small in two ways: texts that repeat in every call (system prompt, tool definitions) are stored once
as a PromptBlob, and a call stores only the messages after the part it shares with the previous call of its
conversation (base_call_id, base_count). Recording never breaks a turn: errors are logged and swallowed.
"""
import gzip
import hashlib
import json
import logging
import threading
import time
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from . import config, db, project_secrets, telemetry

log = logging.getLogger(__name__)

OUTPUT_LIMIT = 100_000      # characters of a tool output kept on its ToolCall
RESPONSE_LIMIT = 2_000_000  # bytes of a streamed model response read for the trace
INLINE_DATA_LIMIT = 512     # longer base64 / data: URLs (images) are replaced by their size
_MAX_CONVERSATIONS = 8      # conversations remembered per turn for delta storage (Claude Code runs sub-agents)

_lock = threading.Lock()
# turn id -> [(conversation key, call id, message hashes)], newest last; for storing only the new messages.
_previous: dict[int, list[tuple[str, int, list[str]]]] = {}


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def pack(value: Any) -> bytes:
    return gzip.compress(_json(value).encode("utf-8", "surrogatepass"))


def unpack(data: Optional[bytes]) -> Any:
    return None if data is None else json.loads(gzip.decompress(data).decode("utf-8", "surrogatepass"))


def expires_at():
    return db.now() + timedelta(days=config.TRACE_DAYS)


def strip_inline_data(value: Any) -> Any:
    """Images travel as base64 inside the messages; the trace keeps only their size."""
    if isinstance(value, dict):
        if value.get("type") == "base64" and isinstance(value.get("data"), str) \
                and len(value["data"]) > INLINE_DATA_LIMIT:
            return {**value, "data": f"[{len(value['data'])} tekens base64]"}
        return {k: strip_inline_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [strip_inline_data(v) for v in value]
    if isinstance(value, str) and value.startswith("data:") and len(value) > INLINE_DATA_LIMIT:
        return value.split(",", 1)[0] + f",[{len(value)} tekens]"
    return value


def current_turn() -> tuple[Optional[int], Optional[int]]:
    """(turn id, project id) of the turn this code runs for, from the telemetry context (turn_span, bind_turn)."""
    attrs = telemetry._turn_attrs.get()
    return attrs.get("teambots.turn.id"), attrs.get("teambots.project.id")


def _blob(text: str) -> str:
    """Store a repeating text once; returns its sha256 ("" for no text)."""
    if not text:
        return ""
    digest = sha256(text)
    with Session(db.get_engine()) as session:
        if session.get(db.PromptBlob, digest) is not None:
            return digest
        session.add(db.PromptBlob(sha256=digest, content=text))
        try:
            session.commit()
        except IntegrityError:  # another call stored it just now
            session.rollback()
    return digest


def _delta(turn_id: int, key: str, messages: list) -> tuple[Optional[int], int, list[str]]:
    """The previous call of this conversation and how many leading messages this call shares with it."""
    hashes = [sha256(_json(m)) for m in messages]
    with _lock:
        for conv, call_id, before in reversed(_previous.get(turn_id, [])):
            if conv != key:
                continue
            n = 0
            for a, b in zip(before, hashes):
                if a != b:
                    break
                n += 1
            return (call_id, n, hashes) if n else (None, 0, hashes)
    return None, 0, hashes


def _remember(turn_id: int, key: str, call_id: int, hashes: list[str]) -> None:
    with _lock:
        convs = [c for c in _previous.get(turn_id, []) if c[0] != key] + [(key, call_id, hashes)]
        _previous[turn_id] = convs[-_MAX_CONVERSATIONS:]


def forget(turn_id: int) -> None:
    """The turn ended: its conversations are not continued any more."""
    with _lock:
        _previous.pop(turn_id, None)


def record_llm_call(*, model: str, api: str, system: str, messages: list, tools: Any = None, params: Any = None,
                    response: Any = None, started: float, error: str = "",
                    tokens: Optional[tuple] = None, turn_id: Optional[int] = None,
                    project_id: Optional[int] = None) -> Optional[int]:
    """Store one model call of the current turn (or the given one); returns its id. Calls outside a turn (the
    router) are not stored."""
    if turn_id is None or project_id is None:
        turn_id, project_id = current_turn()
    if turn_id is None or project_id is None:
        return None
    try:
        with Session(db.get_engine()) as session:
            def clean(v):
                return project_secrets.mask(session, project_id, strip_inline_data(v))
            system = clean(system or "")
            system_sha = _blob(system)
            tools_sha = _blob(_json(clean(tools))) if tools else ""
            messages = clean(messages or [])
            first = sha256(_json(messages[0])) if messages else ""
            key = f"{system_sha}:{first}"
            base_id, base_count, hashes = _delta(turn_id, key, messages)
            request = {"messages": messages[base_count:]}
            if params:
                request["params"] = clean(params)
            inp, out = (tokens or (0, 0))[:2]
            row = db.LlmCall(turn_id=turn_id, model=model, api=api, system_sha=system_sha, tools_sha=tools_sha,
                             base_call_id=base_id, base_count=base_count, message_count=len(messages),
                             request=pack(request), response=None if response is None else pack(clean(response)),
                             input_tokens=inp or 0, output_tokens=out or 0,
                             duration_ms=int((time.monotonic() - started) * 1000), error=(error or "")[:2000],
                             content_expires_at=expires_at())
            session.add(row)
            session.commit()
            session.refresh(row)
            _remember(turn_id, key, row.id, hashes)
            return row.id
    except Exception:
        log.exception("could not store a model call for turn %s", turn_id)
        return None


def request_messages(session: Session, call: db.LlmCall) -> Optional[list]:
    """The whole message list of a call, put together from its base calls; None when content was wiped."""
    parts, row, need = [], call, None
    while row is not None:
        data = unpack(row.request)
        if data is None:
            return None
        msgs = data.get("messages") or []
        parts.append(msgs if need is None else msgs[:max(need - row.base_count, 0)])
        if not row.base_count or row.base_call_id is None:
            break
        need = row.base_count if need is None else min(need, row.base_count)
        row = session.get(db.LlmCall, row.base_call_id)
    if row is None:
        return None
    return [m for part in reversed(parts) for m in part]


# --- tool calls ---

def _output_fields(output: Any) -> dict:
    text = output if isinstance(output, str) else str(output)
    return {"output": text[:OUTPUT_LIMIT], "output_sha256": sha256(text), "output_chars": len(text)}


def start_tool_call(session: Session, turn_id: int, project_id: int, tool: str, args: dict,
                    tool_use_id: str = "", message_id: Optional[int] = None) -> Optional[db.ToolCall]:
    try:
        row = db.ToolCall(turn_id=turn_id, tool=tool or "", tool_use_id=tool_use_id or "",
                          args=project_secrets.mask(session, project_id, strip_inline_data(args or {})),
                          message_id=message_id, content_expires_at=expires_at())
        session.add(row)
        session.commit()
        session.refresh(row)
        return row
    except Exception:
        log.exception("could not store a tool call for turn %s", turn_id)
        session.rollback()
        return None


def finish_tool_call(session: Session, row: Optional[db.ToolCall], project_id: int, status: str, output: Any = "",
                     approval_id: Optional[int] = None, message_id: Optional[int] = None) -> None:
    if row is None:
        return
    try:
        if isinstance(output, str):
            output = project_secrets.mask(session, project_id, output)
        if row.content_expires_at is not None:
            for k, v in _output_fields(output).items():
                setattr(row, k, v)
        row.status = status
        row.duration_ms = int((db.naive_utc(db.now()) - db.naive_utc(row.started_at)).total_seconds() * 1000)
        if approval_id is not None:
            row.approval_id = approval_id
        if message_id is not None:
            row.message_id = message_id
        session.add(row)
        session.commit()
    except Exception:
        log.exception("could not finish tool call %s", row.id)
        session.rollback()


def record_tool_call(session: Session, turn_id: int, project_id: int, tool: str, args: dict, status: str,
                     output: Any = "", started_at=None, approval_id: Optional[int] = None,
                     message_id: Optional[int] = None) -> None:
    """A tool call that already ended (chat bots record it in one go)."""
    row = start_tool_call(session, turn_id, project_id, tool, args, message_id=message_id)
    if row is not None and started_at is not None:
        row.started_at = started_at
    finish_tool_call(session, row, project_id, status, output, approval_id=approval_id)


def tool_status(output: Any) -> str:
    """ok or error, the way tools.execute reports a failure."""
    return "error" if isinstance(output, str) and output.startswith(("fout:", "onbekende tool:")) else "ok"


# --- the turn itself ---

def start_turn(session: Session, turn: db.Turn, bot: db.Bot, project: db.Project) -> None:
    """What the bot runs with: model, versions of its instructions and AGENTS.md, and its trace in App Insights."""
    turn.model = bot.model or ""
    turn.instructions_hash = sha256(bot.instructions or "")
    turn.agents_md_hash = sha256(project.agents_md or "")
    ctx = telemetry.trace.get_current_span().get_span_context()
    if ctx.is_valid:
        turn.otel_trace_id = format(ctx.trace_id, "032x")
    session.add(turn)


# --- the streamed response of the bridge ---

def openai_stream(raw: bytes) -> tuple[Any, tuple[int, int]]:
    """Keep OpenAI stream events, including tool/reasoning deltas, and the final reported usage."""
    text = raw.decode("utf-8", "replace")
    try:
        response = json.loads(text)
        events = [response]
    except ValueError:
        events = []
        for line in text.splitlines():
            if line.startswith("data:"):
                try:
                    events.append(json.loads(line[5:].strip()))
                except ValueError:
                    continue
        response = {"events": events}
    tokens = (0, 0)
    for event in events:
        data = event.get("response") or event
        u = data.get("usage")
        if u:
            response["usage"] = u
            tokens = (int(u.get("input_tokens", u.get("prompt_tokens")) or 0),
                      int(u.get("output_tokens", u.get("completion_tokens")) or 0))
    return response, tokens

def anthropic_stream(raw: bytes) -> tuple[Any, tuple[int, int]]:
    """A streamed Anthropic Messages response (SSE) put back together as one message, with (input, output) tokens.
    A plain JSON response is returned as is."""
    text = raw.decode("utf-8", "replace")
    try:
        data = json.loads(text)
        u = data.get("usage") or {}
        return data, (_input_tokens(u), int(u.get("output_tokens") or 0))
    except ValueError:
        pass
    message: dict = {"content": []}
    blocks: dict[int, dict] = {}
    partial: dict[int, str] = {}
    usage_in, usage_out = 0, 0
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        try:
            ev = json.loads(line[5:].strip())
        except ValueError:
            continue
        kind = ev.get("type")
        if kind == "message_start":
            msg = ev.get("message") or {}
            message.update({k: msg[k] for k in ("id", "model", "role") if k in msg})
            usage_in = _input_tokens(msg.get("usage") or {})
            message["usage"] = dict(msg.get("usage") or {})
        elif kind == "content_block_start":
            blocks[ev.get("index", 0)] = dict(ev.get("content_block") or {})
        elif kind == "content_block_delta":
            block, d = blocks.setdefault(ev.get("index", 0), {}), ev.get("delta") or {}
            if d.get("type") == "text_delta":
                block["text"] = block.get("text", "") + d.get("text", "")
            elif d.get("type") == "thinking_delta":
                block["thinking"] = block.get("thinking", "") + d.get("thinking", "")
            elif d.get("type") == "input_json_delta":
                partial[ev.get("index", 0)] = partial.get(ev.get("index", 0), "") + d.get("partial_json", "")
        elif kind == "message_delta":
            message["stop_reason"] = (ev.get("delta") or {}).get("stop_reason")
            usage_out = int((ev.get("usage") or {}).get("output_tokens") or usage_out)
            message.setdefault("usage", {}).update(ev.get("usage") or {})
        elif kind == "error":
            message["error"] = ev.get("error")
    for i, js in partial.items():
        try:
            blocks[i]["input"] = json.loads(js)
        except (ValueError, KeyError):
            blocks.setdefault(i, {})["input"] = js
    for block in blocks.values():
        block.pop("signature", None)
    message["content"] = [blocks[i] for i in sorted(blocks)]
    return message, (usage_in, usage_out)


def _input_tokens(u: dict) -> int:
    return sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def anthropic_request(body: dict) -> tuple[str, list, Any, dict]:
    """(system text, messages, tools, other parameters) of an Anthropic Messages request."""
    system = body.get("system") or ""
    if isinstance(system, list):
        system = "\n\n".join(b.get("text", "") for b in system if isinstance(b, dict))
    params = {k: v for k, v in body.items() if k not in ("system", "messages", "tools")}
    return system, body.get("messages") or [], body.get("tools"), params


# --- retention ---

def purge_expired() -> int:
    """Wipe the content of model and tool calls older than TRACE_DAYS, and repeating texts nobody uses any more.
    Metadata stays. Returns how many rows were wiped."""
    cutoff = db.now()
    n = 0
    with Session(db.get_engine()) as session:
        n += session.exec(update(db.LlmCall).where(db.LlmCall.content_expires_at != None,  # noqa: E711
                                                   db.LlmCall.content_expires_at < cutoff)
                          .values(request=None, response=None, content_expires_at=None)).rowcount or 0
        n += session.exec(update(db.ToolCall).where(db.ToolCall.content_expires_at != None,  # noqa: E711
                                                    db.ToolCall.content_expires_at < cutoff)
                          .values(args={}, output="", content_expires_at=None)).rowcount or 0
        live = select(db.LlmCall.system_sha).where(db.LlmCall.content_expires_at != None)  # noqa: E711
        live_tools = select(db.LlmCall.tools_sha).where(db.LlmCall.content_expires_at != None)  # noqa: E711
        for blob in session.exec(select(db.PromptBlob).where(db.PromptBlob.sha256.not_in(live),
                                                             db.PromptBlob.sha256.not_in(live_tools))).all():
            session.delete(blob)
        session.commit()
    return n
