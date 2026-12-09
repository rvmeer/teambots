"""Logging, traces and metrics with OpenTelemetry, exported to Azure Monitor (Application Insights).

`setup()` runs once at startup. With APPLICATIONINSIGHTS_CONNECTION_STRING set (on the VM, by
scripts/deploy.sh) the Azure Monitor distro sends traces, metrics and the `app.*` logs to Application Insights,
signed in with the VM's managed identity (the resource accepts no ingestion key). Without it (local runs,
tests) nothing leaves the process: the OpenTelemetry API stays a no-op and logs go to stdout only.

What is recorded (see docs/observability.md):
- spans for HTTP requests (FastAPI, also the bridge) and outgoing HTTP calls (httpx: the AI Foundry,
  Azure DevOps, sandboxd), and our own: `turn`, `chat <model>`, `execute_tool <tool>`, `approval <tool>`;
- metrics: turns, turn duration, tokens, tool calls, approvals and the wait for a coding slot;
- ids, names, models, counts and durations. Never chat messages, prompts, tool arguments or tool output, and
  never URL query strings (an OAuth code or state travels in one).

Sampling follows the standard OTEL_TRACES_SAMPLER / OTEL_TRACES_SAMPLER_ARG variables.
"""
import contextvars
import logging
import os
import sys
import time
from contextlib import asynccontextmanager, contextmanager
from urllib.parse import urlsplit, urlunsplit

from opentelemetry import context as otel_context
from opentelemetry import metrics, trace
from opentelemetry.sdk.trace import SpanProcessor
from opentelemetry.trace import Link, SpanKind, Status, StatusCode

SERVICE_NAME = "teambots"
EXCLUDED_URLS = "healthz,/events$"  # the SSE stream stays open as long as a browser tab does
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s [trace=%(trace_id)s] %(message)s"

log = logging.getLogger("app.telemetry")
tracer = trace.get_tracer("teambots")
meter = metrics.get_meter("teambots")

# Instruments on the global proxy meter: they start recording once setup() installs a provider.
turns = meter.create_counter("teambots.turns", unit="{turn}", description="Finished turns by status")
turn_duration = meter.create_histogram("teambots.turn.duration", unit="s",
                                       description="Turn duration from start to end, slot wait included")
slot_wait = meter.create_histogram("teambots.coding.slot_wait", unit="s",
                                   description="How long a coding turn waited for a free slot of its project")
tokens = meter.create_counter("teambots.llm.tokens", unit="{token}", description="Model tokens by type")
tool_calls = meter.create_counter("teambots.tool.calls", unit="{call}", description="Tool calls by tool and outcome")
approvals_open = meter.create_up_down_counter("teambots.approvals.open", unit="{approval}",
                                              description="Approval cards waiting for a person")
approval_wait = meter.create_histogram("teambots.approval.wait", unit="s",
                                       description="How long an approval waited for a decision")

# The turn this code runs for: its ids end up on token and tool metrics without passing them around.
_turn_attrs: contextvars.ContextVar[dict] = contextvars.ContextVar("teambots_turn", default={})

_configured = False
_enabled = False


class _TraceIds(logging.Filter):
    """Puts the current trace id on every log record, so a log line leads to its trace."""

    def filter(self, record: logging.LogRecord) -> bool:
        ctx = trace.get_current_span().get_span_context()
        record.trace_id = format(ctx.trace_id, "032x") if ctx.is_valid else "-"
        return True


_URL_KEYS = ("url.full", "http.url", "http.target", "url.query")


def _without_query(value: str) -> str:
    if value.startswith("/"):  # http.target: path and query
        return value.split("?", 1)[0]
    parts = urlsplit(value)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


class RedactQuery(SpanProcessor):
    """Drops URL query strings (e.g. /auth/callback?code=...&state=...) from spans as they start."""

    def on_start(self, span, parent_context=None) -> None:
        attrs = getattr(span, "attributes", None) or {}
        for key in _URL_KEYS:
            value = attrs.get(key)
            if isinstance(value, str) and ("?" in value or key == "url.query"):
                span.set_attribute(key, "" if key == "url.query" else _without_query(value))


def _logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_TraceIds())
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    root = logging.getLogger()
    if not any(getattr(h, "tb_handler", False) for h in root.handlers):
        handler.tb_handler = True
        root.addHandler(handler)
    root.setLevel(logging.WARNING)
    logging.getLogger("app").setLevel(os.environ.get("TB_LOG_LEVEL", "INFO").upper())


def setup(*apps) -> bool:
    """Configures logging and, with a connection string, the export to Azure Monitor. Idempotent; the given
    FastAPI apps get request spans when exporting. Returns whether telemetry is exported."""
    global _configured, _enabled
    if not _configured:
        _configured = True
        if "pytest" not in sys.modules:  # pytest captures logs itself
            _logging()
        connection = os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING", "")
        if connection:
            try:
                _azure_monitor(connection)
                _enabled = True
                log.info("telemetry to Azure Monitor enabled")
            except Exception:
                log.exception("could not configure Azure Monitor; continuing without telemetry")
    if _enabled:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        for app in apps:
            if not getattr(app, "_is_instrumented_by_opentelemetry", False):
                FastAPIInstrumentor.instrument_app(app, excluded_urls=EXCLUDED_URLS)
    return _enabled


def _azure_monitor(connection: str) -> None:
    from azure.identity import ManagedIdentityCredential
    from azure.monitor.opentelemetry import configure_azure_monitor
    from opentelemetry.sdk.resources import Resource
    off = {"enabled": False}
    attributes = {"service.name": SERVICE_NAME, "service.namespace": SERVICE_NAME,
                  "service.version": os.environ.get("TB_VERSION", "dev")}
    instance = os.environ.get("TEAMBOTS_INSTANCE", "").strip()
    if instance:
        attributes["service.instance.id"] = instance
    configure_azure_monitor(
        connection_string=connection,
        credential=ManagedIdentityCredential(),  # the VM's; the resource takes no ingestion key
        logger_name="app",
        resource=Resource.create(attributes),
        span_processors=[RedactQuery()],
        # fastapi per app in setup() (with excluded URLs); httpx and the Azure SDK as is; the rest is not used
        # or would only repeat the Azure SDK's own calls.
        instrumentation_options={"fastapi": off, "django": off, "flask": off, "psycopg2": off, "requests": off,
                                 "urllib": off, "urllib3": off},
    )
    for noisy in ("azure.core.pipeline.policies.http_logging_policy", "azure.identity", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def enabled() -> bool:
    return _enabled


# --- our own spans and metrics ---------------------------------------------------------------------------

def turn_attributes(turn, bot, chat, project) -> dict:
    return {"teambots.turn.id": turn.id, "teambots.bot.id": bot.id, "teambots.bot.handle": bot.handle,
            "teambots.bot.kind": bot.kind, "teambots.chat.id": chat.id, "teambots.project.id": project.id,
            "gen_ai.request.model": bot.model}


def bind_turn(attrs: dict) -> None:
    """For code that serves a turn outside its task (the bridge): put the turn on the current span, and on the
    metrics recorded in this request's context."""
    _turn_attrs.set(attrs)
    trace.get_current_span().set_attributes(attrs)


def _metric_attrs() -> dict:
    """The low-cardinality part of the current turn's attributes (no turn or chat id)."""
    a = _turn_attrs.get()
    return {k: a[k] for k in ("teambots.project.id", "teambots.bot.handle", "teambots.bot.kind",
                              "gen_ai.request.model") if k in a}


class TurnRecord:
    """What _run_turn learns while it runs; turn_span() turns it into span attributes and metrics."""

    def __init__(self, span):
        self.span = span
        self.status = "error"

    def slot_waited(self, seconds: float) -> None:
        self.span.set_attribute("teambots.coding.slot_wait_s", round(seconds, 3))
        slot_wait.record(seconds, _metric_attrs())


@contextmanager
def turn_span(attrs: dict):
    """A new trace per turn, linked to the request that started it: a turn outlives that request by far."""
    started_from = trace.get_current_span().get_span_context()
    links = [Link(started_from)] if started_from.is_valid else []
    token = _turn_attrs.set(attrs)
    start = time.monotonic()
    # CONSUMER: a turn handles a queued job; Application Insights lists it under requests (failures included).
    with tracer.start_as_current_span("turn", context=otel_context.Context(), kind=SpanKind.CONSUMER,
                                      attributes=attrs, links=links) as span:
        record = TurnRecord(span)
        log.info("turn %s started: bot %s, chat %s, project %s, model %s", attrs.get("teambots.turn.id"),
                 attrs.get("teambots.bot.handle"), attrs.get("teambots.chat.id"), attrs.get("teambots.project.id"),
                 attrs.get("gen_ai.request.model"))
        try:
            yield record
        finally:
            seconds = time.monotonic() - start
            span.set_attribute("teambots.turn.status", record.status)
            if record.status == "error":
                span.set_status(Status(StatusCode.ERROR, "turn failed"))
            m = {**_metric_attrs(), "teambots.turn.status": record.status}
            turns.add(1, m)
            turn_duration.record(seconds, m)
            log.info("turn %s ended: %s after %.1f s", attrs.get("teambots.turn.id"), record.status, seconds)
            _turn_attrs.reset(token)


@contextmanager
def llm_span(model: str):
    with tracer.start_as_current_span(f"chat {model}", kind=SpanKind.CLIENT, attributes={
            "gen_ai.operation.name": "chat", "gen_ai.request.model": model}) as span:
        yield span


def _int(value) -> int:
    return value if isinstance(value, int) else 0


def record_usage(model: str, usage: dict | None, span=None) -> tuple[int, int, int, int] | None:
    """Token usage of a model reply, in any of the three API shapes (chat completions, Anthropic Messages,
    Responses), on the span and the token metric. Input tokens include cached ones.
    Returns (input, output, cache_read, cache_write), or None without usage."""
    if not isinstance(usage, dict):
        return None
    if "prompt_tokens" in usage:  # chat completions
        inp, out = _int(usage.get("prompt_tokens")), _int(usage.get("completion_tokens"))
        cached = _int((usage.get("prompt_tokens_details") or {}).get("cached_tokens"))
        cache_write = 0
    elif "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage:  # Anthropic
        cached, cache_write = _int(usage.get("cache_read_input_tokens")), _int(usage.get("cache_creation_input_tokens"))
        inp, out = _int(usage.get("input_tokens")) + cached + cache_write, _int(usage.get("output_tokens"))
    else:  # Responses, or Anthropic without caching
        inp, out = _int(usage.get("input_tokens")), _int(usage.get("output_tokens"))
        cached = _int((usage.get("input_tokens_details") or {}).get("cached_tokens"))
        cache_write = 0
    span = span or trace.get_current_span()
    span.set_attributes({"gen_ai.usage.input_tokens": inp, "gen_ai.usage.output_tokens": out,
                         "gen_ai.usage.cache_read.input_tokens": cached,
                         "gen_ai.usage.cache_creation.input_tokens": cache_write})
    base = {**_metric_attrs(), "gen_ai.request.model": model}
    for kind, n in (("input", inp), ("output", out), ("cache_read", cached), ("cache_write", cache_write)):
        if n:
            tokens.add(n, {**base, "gen_ai.token.type": kind})
    return inp, out, cached, cache_write


@asynccontextmanager
async def tool_span(name: str):
    """Yields a dict; set "outcome" (ok, error, denied, ...) before leaving."""
    result = {"outcome": "ok"}
    with tracer.start_as_current_span(f"execute_tool {name}", attributes={
            "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name}) as span:
        try:
            yield result
        except BaseException:
            result["outcome"] = "error"
            raise
        finally:
            span.set_attribute("teambots.tool.outcome", result["outcome"])
            if result["outcome"] == "error":
                span.set_status(Status(StatusCode.ERROR))
            tool_calls.add(1, {**_metric_attrs(), "gen_ai.tool.name": name, "teambots.tool.outcome": result["outcome"]})


@asynccontextmanager
async def approval_span(tool: str, approval_id: int):
    """Yields a dict; set "decision" before leaving."""
    result = {"decision": "cancelled"}
    start = time.monotonic()
    approvals_open.add(1, _metric_attrs())
    with tracer.start_as_current_span(f"approval {tool}", attributes={
            "gen_ai.tool.name": tool, "teambots.approval.id": approval_id}) as span:
        try:
            yield result
        finally:
            seconds = time.monotonic() - start
            approvals_open.add(-1, _metric_attrs())
            span.set_attribute("teambots.approval.decision", result["decision"])
            approval_wait.record(seconds, {**_metric_attrs(), "gen_ai.tool.name": tool,
                                           "teambots.approval.decision": result["decision"]})
            log.info("approval %s for %s: %s after %.1f s", approval_id, tool, result["decision"], seconds)
