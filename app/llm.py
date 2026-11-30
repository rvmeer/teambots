"""Chat on the AI Foundry `tandi-openai` with the VM's managed identity, and the list of chat
deployments from Azure Resource Manager.

The rest of the app speaks the OpenAI chat format. OpenAI deployments get it as is (chat completions).
Two kinds need another API, and `chat` translates both ways: Anthropic (Claude) deployments only offer the
Anthropic Messages API, and Sol models take function tools only through the Responses API. Their replies
carry the raw output in `_blocks` (Claude's signed thinking, Sol's encrypted reasoning): the API wants it
back unchanged after a tool call.

TB_LLM_BASE_URL with TB_LLM_API_KEY points at another server (tests, local demos) using an api-key.
TB_MODELS (comma-separated) replaces the deployment list.
"""
import asyncio
import json
import os
import time
from urllib.parse import quote
from dataclasses import dataclass
from functools import lru_cache

import httpx

from . import config, telemetry, trace, usage

API_VERSION = "2024-10-21"
ANTHROPIC_VERSION = "2023-06-01"
ARM_API_VERSION = "2024-10-01"
MAX_COMPLETION_TOKENS = 8192
MODELS_CACHE_SECONDS = 600
RATE_LIMIT_RETRIES = 4     # on HTTP 429, wait as told and try again this often
RATE_LIMIT_MAX_WAIT = 65   # seconds; the Foundry quota is per minute
_sleep = asyncio.sleep     # replaced in tests
_transport: httpx.AsyncBaseTransport | None = None  # replaced in tests


@dataclass(frozen=True)
class ModelParams:
    context_tokens: int
    use_max_completion_tokens: bool
    supports_temperature: bool


@dataclass(frozen=True)
class ModelInfo:
    name: str   # deployment name, what a bot stores as its model
    model: str  # the underlying model, e.g. gpt-4o
    format: str = "OpenAI"  # or "Anthropic"


# Longest prefix wins. Reasoning models take no temperature.
_PARAMS = [
    ("gpt-4o", ModelParams(128_000, True, True)),
    ("gpt-4.1", ModelParams(1_000_000, True, True)),
    ("gpt-5", ModelParams(400_000, True, False)),
    ("o1", ModelParams(200_000, True, False)),
    ("o3", ModelParams(200_000, True, False)),
    ("o4", ModelParams(200_000, True, False)),
    ("claude", ModelParams(200_000, False, False)),
]
_DEFAULT = ModelParams(128_000, True, False)


def model_params(model_name: str) -> ModelParams:
    matches = [(p, v) for p, v in _PARAMS if model_name.lower().startswith(p)]
    return max(matches, key=lambda m: len(m[0]))[1] if matches else _DEFAULT


@lru_cache(maxsize=1)
def _credential():
    from azure.identity import DefaultAzureCredential
    return DefaultAzureCredential()


def _bearer(scope: str) -> str:
    return _credential().get_token(scope).token


def _client(timeout: float = 180) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=_transport, timeout=timeout)


async def _post(model: str, url: str, body: dict, headers: dict) -> httpx.Response:
    """POST, waiting out rate limits (HTTP 429) as long as the server asks, a few times."""
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        async with _client() as client:
            r = await client.post(url, json=body, headers=headers)
        if r.status_code != 429:
            break
        if attempt == RATE_LIMIT_RETRIES:
            raise RuntimeError(f"model {model} krijgt te veel aanvragen (quotum per minuut van de AI Foundry); "
                               "probeer het over een minuut opnieuw")
        try:
            wait = float(r.headers.get("retry-after", "10"))
        except ValueError:
            wait = 10.0
        await _sleep(min(max(wait, 1.0), RATE_LIMIT_MAX_WAIT))
    if r.status_code >= 400:
        raise RuntimeError(f"model {model} gaf HTTP {r.status_code}: {r.text[:500]}")
    return r


async def _auth_headers(key_header: str) -> dict:
    if os.environ.get("TB_LLM_BASE_URL"):
        return {key_header: os.environ.get("TB_LLM_API_KEY", "")}
    token = await asyncio.to_thread(_bearer, "https://cognitiveservices.azure.com/.default")
    return {"Authorization": f"Bearer {token}"}


async def _info(model: str) -> ModelInfo:
    return next((m for m in await list_deployments() if m.name == model), ModelInfo(model, model))


def _uses_responses(info: ModelInfo) -> bool:
    return info.format == "OpenAI" and info.model.endswith("-sol")


async def chat(model: str, messages: list[dict], tools: list[dict]) -> dict:
    """One model call, in a `chat <model>` span with its token usage (never the messages themselves)."""
    started, api, reply, error = time.monotonic(), "openai", None, ""
    usage.last_counted.set(None)
    try:
        with telemetry.llm_span(model) as span:
            base = (os.environ.get("TB_LLM_BASE_URL") or config.FOUNDRY_ENDPOINT).rstrip("/")
            info = await _info(model)
            span.set_attributes({"gen_ai.system": "anthropic" if info.format == "Anthropic" else "openai",
                                 "gen_ai.response.model": info.model})
            if info.format == "Anthropic":
                api, reply = "anthropic", await _chat_anthropic(base, model, messages, tools)
            elif _uses_responses(info):
                api, reply = "responses", await _chat_responses(base, model, messages, tools)
            else:
                reply = await _chat_completions(base, model, messages, tools)
            return reply
    except asyncio.CancelledError:
        error = "gestopt"
        raise
    except Exception as e:
        error = str(e)
        raise
    finally:  # the trace of the turn (trace.py): the whole call, also when it failed or was stopped
        system = "\n\n".join(m["content"] for m in messages
                              if m.get("role") == "system" and isinstance(m.get("content"), str))
        await asyncio.to_thread(
            trace.record_llm_call, model=model, api=api, system=system, response=reply, started=started,
            messages=[m for m in messages if m.get("role") != "system"], tools=tools, error=error,
            tokens=usage.last_counted.get(), **dict(zip(("turn_id", "project_id"), trace.current_turn())))


async def _chat_completions(base: str, model: str, messages: list[dict], tools: list[dict]) -> dict:
    headers = await _auth_headers("api-key")
    body: dict = {"messages": messages}
    if tools:
        body["tools"] = tools
    key = "max_completion_tokens" if model_params(model).use_max_completion_tokens else "max_tokens"
    body[key] = MAX_COMPLETION_TOKENS
    url = f"{base}/openai/deployments/{quote(model, safe='')}/chat/completions?api-version={API_VERSION}"
    r = await _post(model, url, body, headers)
    data = r.json()
    usage.record(model, data.get("usage"))
    return data["choices"][0]["message"]


def _anthropic_part(part: dict) -> dict:
    if part["type"] == "image_url":  # only data URLs: data:<media type>;base64,<data>
        header, data = part["image_url"]["url"].split(",", 1)
        return {"type": "image", "source": {"type": "base64", "media_type": header[5:].split(";")[0], "data": data}}
    return {"type": "text", "text": part["text"]}


def _to_anthropic(messages: list[dict]) -> tuple[str, list[dict]]:
    system, out = [], []
    for m in messages:
        if m["role"] == "system":
            system.append(m["content"])
            continue
        if m["role"] == "tool":
            role, blocks = "user", [{"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}]
        elif m["role"] == "assistant" and m.get("_blocks"):
            role, blocks = "assistant", m["_blocks"]
        elif isinstance(m.get("content"), list):
            role, blocks = m["role"], [_anthropic_part(p) for p in m["content"]]
        else:
            role = m["role"]
            blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
            blocks += [{"type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                        "input": json.loads(c["function"].get("arguments") or "{}")} for c in m.get("tool_calls") or []]
        if out and out[-1]["role"] == role:  # the API wants alternating roles
            out[-1]["content"] += blocks
        else:
            out.append({"role": role, "content": list(blocks)})
    for m in out:  # a single text block reads (and caches) the same as a plain string
        if len(m["content"]) == 1 and m["content"][0]["type"] == "text":
            m["content"] = m["content"][0]["text"]
    return "\n\n".join(system), out


async def _chat_anthropic(base: str, model: str, messages: list[dict], tools: list[dict]) -> dict:
    system, msgs = _to_anthropic(messages)
    # Two cache breakpoints: tools + system, and the conversation up to the newest message. The next step of a
    # turn then reads all of it from the cache, and only the new part counts against the uncached-token quota.
    cache = {"type": "ephemeral"}
    if msgs:
        last = msgs[-1]
        if isinstance(last["content"], str):
            last["content"] = [{"type": "text", "text": last["content"]}]
        if last["content"]:
            last["content"][-1] = {**last["content"][-1], "cache_control": cache}
    body: dict = {"model": model, "max_tokens": MAX_COMPLETION_TOKENS, "messages": msgs}
    if system:
        body["system"] = [{"type": "text", "text": system, "cache_control": cache}]
    if tools:
        body["tools"] = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                          "input_schema": t["function"].get("parameters") or {"type": "object"}} for t in tools]
    headers = await _auth_headers("x-api-key") | {"anthropic-version": ANTHROPIC_VERSION}
    r = await _post(model, f"{base}/anthropic/v1/messages", body, headers)
    data = r.json()
    usage.record(model, data.get("usage"))
    blocks = data["content"]
    text = "\n\n".join(b["text"] for b in blocks if b["type"] == "text")
    calls = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b["input"])}}
             for b in blocks if b["type"] == "tool_use"]
    return {"role": "assistant", "content": text or None, "tool_calls": calls or None, "_blocks": blocks}


def _to_responses(messages: list[dict]) -> tuple[str, list[dict]]:
    system, items = [], []
    for m in messages:
        if m["role"] == "system":
            system.append(m["content"])
        elif m["role"] == "tool":
            items.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": m["content"]})
        elif m["role"] == "assistant" and m.get("_blocks"):
            items += m["_blocks"]
        elif isinstance(m.get("content"), list):
            items.append({"role": m["role"], "content": [
                {"type": "input_image", "image_url": p["image_url"]["url"]} if p["type"] == "image_url"
                else {"type": "input_text", "text": p["text"]} for p in m["content"]]})
        else:
            if m.get("content"):
                items.append({"role": m["role"], "content": m["content"]})
            items += [{"type": "function_call", "call_id": c["id"], "name": c["function"]["name"],
                       "arguments": c["function"].get("arguments") or "{}"} for c in m.get("tool_calls") or []]
    return "\n\n".join(system), items


async def _chat_responses(base: str, model: str, messages: list[dict], tools: list[dict]) -> dict:
    instructions, items = _to_responses(messages)
    body: dict = {"model": model, "input": items, "max_output_tokens": MAX_COMPLETION_TOKENS, "store": False,
                  "include": ["reasoning.encrypted_content"]}  # stateless: reasoning travels with the request
    if instructions:
        body["instructions"] = instructions
    if tools:
        body["tools"] = [{"type": "function", "name": t["function"]["name"],
                          "description": t["function"].get("description", ""),
                          "parameters": t["function"].get("parameters") or {"type": "object"}} for t in tools]
    r = await _post(model, f"{base}/openai/v1/responses", body, await _auth_headers("api-key"))
    data = r.json()
    usage.record(model, data.get("usage"))
    output = data.get("output") or []
    text = "\n\n".join(c.get("text", "") for o in output if o.get("type") == "message"
                        for c in o.get("content") or [] if c.get("type") == "output_text")
    calls = [{"id": o["call_id"], "type": "function", "function": {"name": o["name"], "arguments": o["arguments"]}}
             for o in output if o.get("type") == "function_call"]
    return {"role": "assistant", "content": text or None, "tool_calls": calls or None, "_blocks": output}


_models_cache: dict[str, tuple[float, list[ModelInfo]]] = {}


async def list_deployments() -> list[ModelInfo]:
    override = os.environ.get("TB_MODELS")
    if override:
        return [ModelInfo(m, m, "Anthropic" if m.startswith("claude") else "OpenAI")
                for m in (x.strip() for x in override.split(",")) if m]
    cached = _models_cache.get("all")
    if cached and time.monotonic() - cached[0] < MODELS_CACHE_SECONDS:
        return cached[1]
    token = await asyncio.to_thread(_bearer, "https://management.azure.com/.default")
    url = f"https://management.azure.com{config.FOUNDRY_RESOURCE_ID}/deployments?api-version={ARM_API_VERSION}"
    async with _client(30) as client:
        r = await client.get(url, headers={"Authorization": f"Bearer {token}"})
    r.raise_for_status()
    models = [ModelInfo(d["name"], d.get("properties", {}).get("model", {}).get("name", d["name"]),
                        d.get("properties", {}).get("model", {}).get("format", "OpenAI"))
              for d in r.json().get("value", [])
              if d.get("properties", {}).get("capabilities", {}).get("chatCompletion") == "true"]
    _models_cache["all"] = (time.monotonic(), models)
    return models
