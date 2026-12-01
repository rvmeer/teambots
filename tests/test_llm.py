import asyncio
import json

import httpx
import pytest

from app import llm
from tests import mock_llm


@pytest.fixture
def mock_transport(monkeypatch):
    monkeypatch.setenv("TB_LLM_BASE_URL", "http://mock/")
    monkeypatch.setenv("TB_LLM_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_transport", httpx.ASGITransport(app=mock_llm.app))


def test_chat_against_mock(mock_transport):
    msg = asyncio.run(llm.chat("gpt-4o", [{"role": "user", "content": "hoi"}], []))
    assert msg["content"].startswith("ECHO[gpt-4o]: hoi")
    body = mock_llm.SEEN["requests"][-1]
    assert "tools" not in body and body["max_completion_tokens"] == 8192 and "max_tokens" not in body


def test_tool_call_from_mock(mock_transport):
    tools = [{"type": "function", "function": {"name": "run_command", "parameters": {"type": "object"}}}]
    msg = asyncio.run(llm.chat("gpt-4o", [{"role": "user", "content": 'TOOL:{"name":"run_command","arguments":{"command":"ls"}}'}], tools))
    assert msg["tool_calls"][0]["function"]["name"] == "run_command"


def test_model_params_reasoning_has_no_temperature():
    assert llm.model_params("gpt-4o").context_tokens == 128000
    assert llm.model_params("gpt-4o").supports_temperature is True
    assert llm.model_params("o3-mini").supports_temperature is False
    assert llm.model_params("gpt-5").supports_temperature is False
    unknown = llm.model_params("iets-nieuws")
    assert (unknown.context_tokens, unknown.use_max_completion_tokens, unknown.supports_temperature) == (128000, True, False)


def test_list_deployments_filters_non_chat(monkeypatch):
    monkeypatch.delenv("TB_MODELS", raising=False)
    monkeypatch.setattr(llm.config, "FOUNDRY_RESOURCE_ID", "/subscriptions/s/resourceGroups/r/providers/Microsoft.CognitiveServices/accounts/a")
    monkeypatch.setattr(llm, "_bearer", lambda scope: "arm-token")
    llm._models_cache.clear()

    def handler(request: httpx.Request):
        assert request.headers["authorization"] == "Bearer arm-token"
        assert request.url.path.endswith("/accounts/a/deployments")
        return httpx.Response(200, json={"value": [
            {"name": "gpt-4o", "properties": {"model": {"name": "gpt-4o"}, "capabilities": {"chatCompletion": "true"}}},
            {"name": "emb", "properties": {"model": {"name": "text-embedding-3-large"}, "capabilities": {"embeddings": "true"}}},
        ]})
    monkeypatch.setattr(llm, "_transport", httpx.MockTransport(handler))
    assert asyncio.run(llm.list_deployments()) == [llm.ModelInfo("gpt-4o", "gpt-4o")]


def test_login_only_skips_foundry_deployment_discovery(monkeypatch):
    monkeypatch.setattr(llm.config, "LOGIN_ONLY", True)
    monkeypatch.setenv("TB_MODELS", "example-model")
    monkeypatch.setattr(llm, "_bearer", lambda scope: pytest.fail("Foundry auth should not be requested"))
    assert asyncio.run(llm.list_deployments()) == []


def test_models_route(login):
    assert login("a@ict.nl").get("/api/models").json() == [{"name": "gpt-4o", "model": "gpt-4o", "format": "OpenAI"}]


TOOLS = [{"type": "function", "function": {"name": "run_command", "description": "Run it",
                                            "parameters": {"type": "object", "properties": {}}}}]


def test_anthropic_chat_uses_messages_api(mock_transport, monkeypatch):
    monkeypatch.setenv("TB_MODELS", "gpt-4o,claude-opus-5-5")
    msg = asyncio.run(llm.chat("claude-opus-5-5", [{"role": "system", "content": "Je bent Dev."},
                                                   {"role": "user", "content": "a: hoi"},
                                                   {"role": "user", "content": "b: ook hoi"}], TOOLS))
    assert msg["content"] == "ECHO[claude-opus-5-5]: a: hoi b: ook hoi"
    assert not msg.get("tool_calls")
    body = mock_llm.SEEN["requests"][-1]
    assert body["system"] == [{"type": "text", "text": "Je bent Dev.", "cache_control": {"type": "ephemeral"}}]
    assert body["max_tokens"] == 8192
    assert body["tools"] == [{"name": "run_command", "description": "Run it",
                              "input_schema": {"type": "object", "properties": {}}}]
    assert [m["role"] for m in body["messages"]] == ["user"]  # consecutive turns of one role are merged


def test_anthropic_tool_call_round_trip(mock_transport, monkeypatch):
    monkeypatch.setenv("TB_MODELS", "claude-opus-5-5")
    history = [{"role": "user", "content": 'TOOL:{"name":"run_command","arguments":{"command":"ls"}}'}]
    reply = asyncio.run(llm.chat("claude-opus-5-5", history, TOOLS))
    call = reply["tool_calls"][0]
    assert call["type"] == "function" and call["function"]["name"] == "run_command"
    assert json.loads(call["function"]["arguments"]) == {"command": "ls"}
    history += [{**reply, "role": "assistant"}, {"role": "tool", "tool_call_id": call["id"], "content": "a.txt"}]
    final = asyncio.run(llm.chat("claude-opus-5-5", history, TOOLS))
    assert final["content"] == "RESULT: a.txt"
    sent = mock_llm.SEEN["requests"][-1]["messages"]
    assert sent[1]["role"] == "assistant" and sent[1]["content"][0] == {"type": "thinking", "thinking": "",
                                                                        "signature": "sig-mock"}
    assert sent[2] == {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call["id"],
                                                    "content": "a.txt", "cache_control": {"type": "ephemeral"}}]}


def test_list_deployments_includes_anthropic(monkeypatch):
    monkeypatch.delenv("TB_MODELS", raising=False)
    monkeypatch.setattr(llm.config, "FOUNDRY_RESOURCE_ID", "/subscriptions/s/resourceGroups/r/providers/Microsoft.CognitiveServices/accounts/a")
    monkeypatch.setattr(llm, "_bearer", lambda scope: "arm-token")
    llm._models_cache.clear()
    monkeypatch.setattr(llm, "_transport", httpx.MockTransport(lambda r: httpx.Response(200, json={"value": [
        {"name": "opus", "properties": {"model": {"name": "claude-opus-5-5", "format": "Anthropic"},
                                        "capabilities": {"chatCompletion": "true"}}}]})))
    assert asyncio.run(llm.list_deployments()) == [llm.ModelInfo("opus", "claude-opus-5-5", "Anthropic")]
    assert llm.model_params("claude-opus-5-5").supports_temperature is False


def test_anthropic_translates_image_parts():
    system, msgs = llm._to_anthropic([
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "t1", "type": "function", "function": {"name": "view_image", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": "afbeelding a.png"},
        {"role": "user", "content": [{"type": "text", "text": "a.png:"},
                                     {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]}])
    assert msgs[1] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "afbeelding a.png"},
        {"type": "text", "text": "a.png:"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}]}


def test_anthropic_caches_up_to_the_newest_message(mock_transport, monkeypatch):
    """Each tool step resends the whole conversation; cache breakpoints keep it off the uncached-token quota."""
    monkeypatch.setenv("TB_MODELS", "claude-opus-5-5")
    asyncio.run(llm.chat("claude-opus-5-5", [{"role": "system", "content": "S"}, {"role": "user", "content": "a"},
                                             {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}],
                         TOOLS))
    msgs = mock_llm.SEEN["requests"][-1]["messages"]
    assert msgs[-1]["content"] == [{"type": "text", "text": "c", "cache_control": {"type": "ephemeral"}}]
    assert msgs[0]["content"] == "a" and msgs[1]["content"] == "b"  # one breakpoint for the conversation


@pytest.mark.parametrize("model", ["gpt-4o", "claude-opus-5-5"])
def test_rate_limit_waits_and_retries(monkeypatch, model):
    monkeypatch.setenv("TB_LLM_BASE_URL", "http://mock/")
    monkeypatch.setenv("TB_MODELS", "gpt-4o,claude-opus-5-5")
    waits, calls = [], []

    async def fake_sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(llm, "_sleep", fake_sleep)

    def handler(request: httpx.Request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "7"}, json={"error": {"message": "Rate limit"}})
        if "anthropic" in request.url.path:
            return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}]})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
    monkeypatch.setattr(llm, "_transport", httpx.MockTransport(handler))
    assert asyncio.run(llm.chat(model, [{"role": "user", "content": "hoi"}], []))["content"] == "ok"
    assert waits == [7] and len(calls) == 2


def test_rate_limit_gives_up_with_a_clear_message(monkeypatch):
    monkeypatch.setenv("TB_LLM_BASE_URL", "http://mock/")
    monkeypatch.setenv("TB_MODELS", "claude-opus-5-5")
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(llm, "_sleep", fake_sleep)
    monkeypatch.setattr(llm, "_transport", httpx.MockTransport(
        lambda r: httpx.Response(429, headers={"retry-after": "500"}, json={})))
    with pytest.raises(RuntimeError, match="te veel aanvragen"):
        asyncio.run(llm.chat("claude-opus-5-5", [{"role": "user", "content": "hoi"}], []))
    assert len(waits) == llm.RATE_LIMIT_RETRIES and max(waits) == llm.RATE_LIMIT_MAX_WAIT


def test_sol_uses_the_responses_api(mock_transport, monkeypatch):
    """Sol takes function tools only through the Responses API."""
    monkeypatch.setenv("TB_MODELS", "gpt-4o,gpt-6.2-sol")
    history = [{"role": "system", "content": "Je bent Dev."},
               {"role": "user", "content": 'TOOL:{"name":"run_command","arguments":{"command":"ls"}}'}]
    reply = asyncio.run(llm.chat("gpt-6.2-sol", history, TOOLS))
    body = mock_llm.SEEN["requests"][-1]
    assert body["model"] == "gpt-6.2-sol" and body["instructions"] == "Je bent Dev." and body["store"] is False
    assert body["include"] == ["reasoning.encrypted_content"]
    assert body["tools"] == [{"type": "function", "name": "run_command", "description": "Run it",
                              "parameters": {"type": "object", "properties": {}}}]
    call = reply["tool_calls"][0]
    assert call["function"]["name"] == "run_command" and json.loads(call["function"]["arguments"]) == {"command": "ls"}
    history += [{"role": "assistant", "content": reply["content"], "tool_calls": reply["tool_calls"],
                 "_blocks": reply["_blocks"]},
                {"role": "tool", "tool_call_id": call["id"], "content": "a.txt"}]
    final = asyncio.run(llm.chat("gpt-6.2-sol", history, TOOLS))
    assert final["content"] == "RESULT: a.txt" and not final.get("tool_calls")
    sent = mock_llm.SEEN["requests"][-1]["input"]
    assert sent[1]["type"] == "reasoning" and sent[1]["encrypted_content"] == "enc-mock"  # passed back unchanged
    assert sent[2]["type"] == "function_call" and sent[3] == {"type": "function_call_output", "call_id": call["id"],
                                                               "output": "a.txt"}


def test_responses_translates_images_and_plain_turns():
    instructions, items = llm._to_responses([
        {"role": "system", "content": "S"}, {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b"},
        {"role": "user", "content": [{"type": "text", "text": "x.png:"},
                                     {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]}])
    assert instructions == "S"
    assert items == [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
                     {"role": "user", "content": [{"type": "input_text", "text": "x.png:"},
                                                  {"type": "input_image", "image_url": "data:image/png;base64,QUJD"}]}]
