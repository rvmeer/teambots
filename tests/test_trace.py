"""Traceability (app/trace.py): model calls, tool calls and turn metadata are stored, masked and wiped in time."""
import json
import time
from datetime import timedelta

from sqlmodel import Session, select

from app import db, trace
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401


def _post(c, chat, text):
    r = c.post(f"/api/chats/{chat}/messages", json={"content": text})
    assert r.status_code == 200, r.text
    return r.json()


def _done(c, chat, n=1):
    return wait_for(lambda: (lambda ts: ts if len(ts) >= n and all(t["status"] in ("done", "error", "stopped")
                                                                     for t in ts) else None)(
        c.get(f"/api/chats/{chat}/turns").json()))


def _rows(model, **where):
    with Session(db.get_engine()) as s:
        q = select(model)
        for k, v in where.items():
            q = q.where(getattr(model, k) == v)
        return s.exec(q.order_by(model.id)).all()


def test_chat_turn_stores_model_calls_tool_call_and_turn_metadata(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, instructions="wees kort")
    _post(a, chat, "@dev " + tool("list_files", path="."))
    wait_for(lambda: bot_texts(a, chat))
    turn_id = _done(a, chat)[0]["id"]
    turn = _rows(db.Turn, id=turn_id)[0]
    assert turn.model == "gpt-4o" and turn.instructions_hash == trace.sha256("wees kort")
    assert turn.agents_md_hash and turn.error == "" and turn.parent_turn_id is None

    calls = _rows(db.LlmCall, turn_id=turn_id)
    assert len(calls) == 2 and all(c.model == "gpt-4o" and c.content_expires_at for c in calls)
    assert calls[0].input_tokens == 1 and calls[0].system_sha == calls[1].system_sha and calls[0].tools_sha
    with Session(db.get_engine()) as s:
        assert "wees kort" in s.get(db.PromptBlob, calls[0].system_sha).content
        first, second = (trace.request_messages(s, c) for c in calls)
    assert "list_files" in first[-1]["content"]
    # The second call stores only what is new after the first one, yet reads back whole.
    assert calls[1].base_call_id == calls[0].id and calls[1].base_count == len(first)
    assert len(trace.unpack(calls[1].request)["messages"]) == 2
    assert second[:len(first)] == first and second[-1]["role"] == "tool"
    assert trace.unpack(calls[0].response)["tool_calls"][0]["function"]["name"] == "list_files"

    (tc,) = _rows(db.ToolCall, turn_id=turn_id)
    step = next(m for m in messages(a, chat) if m["kind"] == "step")
    assert tc.tool == "list_files" and tc.args == {"path": "."} and tc.status == "ok"
    assert tc.message_id == step["id"] and tc.output == step["meta"]["output"]
    assert tc.output_sha256 == trace.sha256(tc.output) and tc.output_chars == len(tc.output)


def test_denied_tool_call_is_recorded_with_its_approval(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("run_command", command="echo nee"))
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"), None))
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "deny"})
    turn_id = _done(a, chat)[0]["id"]
    (tc,) = _rows(db.ToolCall, turn_id=turn_id)
    assert tc.status == "denied" and tc.approval_id == card["meta"]["approval_id"] and "Geweigerd" in tc.output


def test_stopped_while_waiting_for_approval(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("run_command", command="echo stop"))
    wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"), None))
    turn_id = a.get(f"/api/chats/{chat}/turns").json()[0]["id"]
    assert a.post(f"/api/turns/{turn_id}/stop").status_code == 200
    _done(a, chat)
    (tc,) = wait_for(lambda: _rows(db.ToolCall, turn_id=turn_id))
    assert tc.status == "stopped" and tc.tool == "run_command"


def test_failed_tool_is_an_error(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("view_image", path="uploads/a.txt"))
    turn_id = _done(a, chat)[0]["id"]
    (tc,) = _rows(db.ToolCall, turn_id=turn_id)
    assert tc.status == "error" and tc.output.startswith("fout:")


def test_bot_started_by_bot_knows_its_parent_turn(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, "Dev")
    make_bot(a, pid, "Ops")
    _post(a, chat, "@dev zeg @ops")  # the echo names @ops, which starts Ops
    turns = _done(a, chat, 2)
    with Session(db.get_engine()) as s:
        rows = [s.get(db.Turn, t["id"]) for t in turns]
    first = min(rows, key=lambda t: t.id)
    assert first.parent_turn_id is None
    assert any(t.parent_turn_id == first.id for t in rows if t.id != first.id)


def test_project_secrets_are_masked_in_the_trace(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    a.put(f"/api/projects/{pid}/secrets/svc", json={"entries": [{"key": "TOKEN", "value": "supergeheim-123"}]})
    make_bot(a, pid)
    _post(a, chat, "@dev het wachtwoord is supergeheim-123")
    turn_id = _done(a, chat)[0]["id"]
    (call,) = _rows(db.LlmCall, turn_id=turn_id)
    stored = json.dumps(trace.unpack(call.request)) + json.dumps(trace.unpack(call.response))
    assert "supergeheim-123" not in stored and "[geheim]" in stored


def test_purge_wipes_content_but_keeps_metadata(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev " + tool("list_files", path="."))
    turn_id = _done(a, chat)[0]["id"]
    assert trace.purge_expired() == 0  # nothing old enough yet
    with Session(db.get_engine()) as s:
        for model in (db.LlmCall, db.ToolCall):
            for row in s.exec(select(model).where(model.turn_id == turn_id)):
                row.content_expires_at = db.now() - timedelta(minutes=1)
                s.add(row)
        s.commit()
    assert trace.purge_expired() == 3
    calls, (tc,) = _rows(db.LlmCall, turn_id=turn_id), _rows(db.ToolCall, turn_id=turn_id)
    assert all(c.request is None and c.response is None and c.system_sha and c.model for c in calls)
    assert tc.output == "" and tc.args == {} and tc.status == "ok" and tc.output_sha256
    with Session(db.get_engine()) as s:
        assert s.exec(select(db.PromptBlob)).all() == []
    with Session(db.get_engine()) as s:
        assert trace.request_messages(s, calls[1]) is None


def test_strip_inline_data_keeps_size_only():
    img = "data:image/png;base64," + "A" * 2000
    out = trace.strip_inline_data([{"type": "image_url", "image_url": {"url": img}},
                                   {"type": "image", "source": {"type": "base64", "data": "B" * 2000}}, "kort"])
    assert out[0]["image_url"]["url"].startswith("data:image/png;base64,[") and "AAAA" not in json.dumps(out)
    assert out[1]["source"]["data"] == "[2000 tekens base64]" and out[2] == "kort"


def test_anthropic_stream_is_put_back_together():
    events = [
        {"type": "message_start", "message": {"id": "m1", "model": "claude", "role": "assistant",
                                              "usage": {"input_tokens": 3, "cache_read_input_tokens": 10}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hm"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig"}},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Hal"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "lo"}},
        {"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "t1", "name": "Bash",
                                                                      "input": {}}},
        {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '{"comm'}},
        {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta",
                                                              "partial_json": 'and": "ls"}'}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 7}},
    ]
    raw = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
    msg, tokens = trace.anthropic_stream(raw)
    assert tokens == (13, 7) and msg["stop_reason"] == "tool_use"
    assert msg["content"] == [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "Hallo"},
                              {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]


def test_bridge_call_is_traced_as_a_delta(login, agent_env):
    """Claude Code's calls through the bridge: the same storage, keyed to the bridge token's turn."""
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _post(a, chat, "@dev hoi")
    turn_id = _done(a, chat)[0]["id"]
    body = {"model": "claude", "system": [{"type": "text", "text": "Je bent Claude Code"}], "max_tokens": 10,
            "messages": [{"role": "user", "content": "doe iets"}], "tools": [{"name": "Bash"}]}
    t0 = time.monotonic()
    from app import bridge
    before = len(_rows(db.LlmCall, turn_id=turn_id))
    bridge._trace_call(turn_id, "claude", body, b'{"content": [{"type": "text", "text": "ok"}], "usage": '
                       b'{"input_tokens": 5, "output_tokens": 2}}', 200, t0, "")
    body2 = {**body, "messages": body["messages"] + [{"role": "assistant", "content": "ok"},
                                                     {"role": "user", "content": "verder"}]}
    bridge._trace_call(turn_id, "claude", body2, b"", 500, t0, "")
    calls = _rows(db.LlmCall, turn_id=turn_id)[before:]
    assert [c.api for c in calls] == ["anthropic", "anthropic"] and calls[0].input_tokens == 5
    assert calls[1].base_call_id == calls[0].id and calls[1].base_count == 1 and calls[1].error.startswith("HTTP 500")
    assert trace.unpack(calls[0].request)["params"] == {"model": "claude", "max_tokens": 10}
    with Session(db.get_engine()) as s:
        assert s.get(db.PromptBlob, calls[0].system_sha).content == "Je bent Claude Code"
        assert [m["content"] for m in trace.request_messages(s, calls[1])] == ["doe iets", "ok", "verder"]
