"""Telemetry: the spans and metrics of a turn, and that no chat content or query string ends up in them."""
import pytest
from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import telemetry
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401

SECRET = "GEHEIME-CHATINHOUD-42"

_spans = InMemorySpanExporter()
_metrics = InMemoryMetricReader()


@pytest.fixture(scope="module", autouse=True)
def providers():
    """The global providers can be set once per process; the app's proxy tracer and meter pick them up."""
    tp = TracerProvider()
    tp.add_span_processor(telemetry.RedactQuery())
    tp.add_span_processor(SimpleSpanProcessor(_spans))
    trace.set_tracer_provider(tp)
    metrics.set_meter_provider(MeterProvider(metric_readers=[_metrics]))
    yield


@pytest.fixture(autouse=True)
def clear():
    _spans.clear()
    yield


def _metric_points(name):
    data = _metrics.get_metrics_data()
    return [p for rm in (data.resource_metrics if data else []) for sm in rm.scope_metrics for m in sm.metrics
            if m.name == name for p in m.data.data_points]


def _post(c, chat, text):
    r = c.post(f"/api/chats/{chat}/messages", json={"content": text})
    assert r.status_code == 200, r.text


def test_turn_with_a_tool_call_and_approval(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, f"@dev {SECRET} " + tool("write_file", path="x.txt", content=SECRET))
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"
                                  and m["meta"]["status"] == "pending"), None))
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_once"})
    wait_for(lambda: bot_texts(a, chat))
    spans = wait_for(lambda: (s := _spans.get_finished_spans()) and any(x.name == "turn" for x in s) and s)
    by_name = {s.name: s for s in spans}

    turn = by_name["turn"]
    assert turn.attributes["teambots.project.id"] == pid
    assert turn.attributes["teambots.bot.handle"] == "dev"
    assert turn.attributes["teambots.turn.status"] == "done"
    assert turn.parent is None and turn.links  # its own trace, linked to the request that started it

    llm_spans = [s for s in spans if s.name == "chat gpt-4o"]
    assert len(llm_spans) == 2  # the tool call, then the answer
    assert all(s.context.trace_id == turn.context.trace_id for s in llm_spans)
    assert llm_spans[0].attributes["gen_ai.usage.input_tokens"] == 1

    tool_span = by_name["execute_tool write_file"]
    assert tool_span.attributes["teambots.tool.outcome"] == "ok"
    approval = by_name["approval write_file"]
    assert approval.attributes["teambots.approval.decision"] == "allow_once"

    for s in spans:  # ids and counts only: no message, prompt, tool argument or output
        for value in s.attributes.values():
            assert SECRET not in str(value), (s.name, value)
        for event in s.events:
            assert SECRET not in str(event.attributes)

    turns = [p for p in _metric_points("teambots.turns") if p.attributes.get("teambots.project.id") == pid]
    assert turns and turns[0].attributes["teambots.turn.status"] == "done"
    tokens = [p for p in _metric_points("teambots.llm.tokens") if p.attributes.get("teambots.project.id") == pid]
    assert {p.attributes["gen_ai.token.type"] for p in tokens} == {"input", "output"}
    calls = [p for p in _metric_points("teambots.tool.calls") if p.attributes.get("teambots.project.id") == pid]
    assert calls[0].attributes["gen_ai.tool.name"] == "write_file"


def test_query_strings_are_dropped():
    tracer = trace.get_tracer("test")
    with tracer.start_as_current_span("GET", attributes={
            "url.full": "https://x/auth/callback?code=abc&state=def", "http.target": "/auth/callback?code=abc",
            "url.query": "code=abc", "url.path": "/auth/callback"}):
        pass
    attrs = _spans.get_finished_spans()[-1].attributes
    assert attrs["url.full"] == "https://x/auth/callback"
    assert attrs["http.target"] == "/auth/callback"
    assert attrs["url.query"] == ""
    assert "abc" not in str(dict(attrs))


@pytest.mark.parametrize("usage, expected", [
    ({"prompt_tokens": 10, "completion_tokens": 3, "prompt_tokens_details": {"cached_tokens": 4}}, (10, 3, 4, 0)),
    ({"input_tokens": 2, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 8},
     (110, 5, 100, 8)),
    ({"input_tokens": 7, "output_tokens": 1, "input_tokens_details": {"cached_tokens": 2}}, (7, 1, 2, 0)),
])
def test_usage_in_every_api_shape(usage, expected):
    with trace.get_tracer("test").start_as_current_span("chat m") as span:
        telemetry.record_usage("m", usage)
    a = _spans.get_finished_spans()[-1].attributes
    assert (a["gen_ai.usage.input_tokens"], a["gen_ai.usage.output_tokens"], a["gen_ai.usage.cache_read.input_tokens"],
            a["gen_ai.usage.cache_creation.input_tokens"]) == expected
    assert span is not None


def test_no_connection_string_exports_nothing(monkeypatch):
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    assert telemetry.setup() is False and not telemetry.enabled()


@pytest.mark.parametrize("instance", ["org-alpha", ""])
def test_azure_resource_has_instance_without_changing_privacy(monkeypatch, instance):
    from azure.monitor import opentelemetry
    captured = {}
    monkeypatch.setattr(opentelemetry, "configure_azure_monitor", lambda **kwargs: captured.update(kwargs))
    monkeypatch.setenv("TEAMBOTS_INSTANCE", instance)
    monkeypatch.setenv("TB_VERSION", "revision-test")
    telemetry._azure_monitor("test-connection")
    attrs = captured["resource"].attributes
    assert attrs["service.name"] == "teambots"
    assert attrs["service.version"] == "revision-test"
    if instance:
        assert attrs["service.instance.id"] == instance
    else:
        assert attrs.get("service.instance.id") != ""
    assert len(captured["span_processors"]) == 1
    assert isinstance(captured["span_processors"][0], telemetry.RedactQuery)
    assert captured["logger_name"] == "app"
