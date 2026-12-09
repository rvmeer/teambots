"""Chat on the AI Foundry `tandi-openai` with the VM's managed identity, and the list of chat
deployments from Azure Resource Manager.

The rest of the app speaks the OpenAI chat format. OpenAI deployments get it as is (chat completions).
Two kinds need another API, and `chat` translates both ways: Anthropic (Claude) deployments only offer the
Anthropic Messages API, and Sol models take function tools only through the Responses API. Their replies
carry the raw output in `_blocks` (Claude's signed thinking, Sol's encrypted reasoning): the API wants it
back unchanged after a tool call.

TB_LLM_BASE_URL with TB_LLM_API_KEY points at another server (tests, local demos) using an api-key.
TB_MODELS (comma-separated) replaces the deployment list.

GitHub Models (TB_GITHUB_MODELS=1, besluit 030): models named `github:<publisher>/<model>` (github.com) or
`github:<host>/<publisher>/<model>` (a GHE host from TB_GITHUB_HOSTS) run on the GitHub token of the person who
addressed the bot, so their own Copilot/GitHub Models plan decides access and pays; with the project's
`github_models_org` that organisation pays. They only show up for people who linked that host, and only with the
tool calling a bot needs. TB_GITHUB_MODELS_URL replaces https://models.github.ai/ (tests).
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
GITHUB_PREFIX = "github:"
FOUNDRY_QUOTA = "quotum per minuut van de AI Foundry"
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
    if model_name.startswith(GITHUB_PREFIX):  # github:openai/gpt-4.1: the part after the publisher counts
        model_name = model_name.rsplit("/", 1)[-1]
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


class ModelAccessError(RuntimeError):
    """The person who addressed the bot cannot use this model (GitHub not linked, no access)."""


class FoundryBlocked(ModelAccessError):
    """An admin closed the AI Foundry for all projects (settings.foundry_blocked)."""

    def __init__(self):
        from .settings import FOUNDRY_BLOCKED_TEXT
        super().__init__(FOUNDRY_BLOCKED_TEXT)


async def _post(model: str, url: str, body: dict, headers: dict, quota: str = FOUNDRY_QUOTA) -> httpx.Response:
    """POST, waiting out rate limits (HTTP 429) as long as the server asks, a few times. A quota other than
    the Foundry's may ask for hours (a daily limit): then it gives up at once."""
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        async with _client() as client:
            r = await client.post(url, json=body, headers=headers)
        if r.status_code != 429:
            break
        try:
            wait = float(r.headers.get("retry-after", "10"))
        except ValueError:
            wait = 10.0
        long_wait = quota != FOUNDRY_QUOTA and wait > RATE_LIMIT_MAX_WAIT
        if attempt == RATE_LIMIT_RETRIES or long_wait:
            later = "later" if long_wait else "over een minuut"
            raise RuntimeError(f"model {model} krijgt te veel aanvragen ({quota}); probeer het {later} opnieuw")
        await _sleep(min(max(wait, 1.0), RATE_LIMIT_MAX_WAIT))
    if r.status_code >= 400:
        raise RuntimeError(f"model {model} gaf HTTP {r.status_code}: {r.text[:500]}")
    return r


async def _auth_headers(key_header: str) -> dict:
    """The credentials of the AI Foundry: every call to it gets them here, so a closed Foundry stops here."""
    from . import settings
    if settings.foundry_blocked():
        raise FoundryBlocked()
    if os.environ.get("TB_LLM_BASE_URL"):
        return {key_header: os.environ.get("TB_LLM_API_KEY", "")}
    token = await asyncio.to_thread(_bearer, "https://cognitiveservices.azure.com/.default")
    return {"Authorization": f"Bearer {token}"}


async def _info(model: str) -> ModelInfo:
    return next((m for m in await list_deployments() if m.name == model), ModelInfo(model, model))


def _uses_responses(info: ModelInfo) -> bool:
    return info.format == "OpenAI" and info.model.endswith("-sol")


async def chat(model: str, messages: list[dict], tools: list[dict], user_id: int | None = None,
               github_org: str | None = None) -> dict:
    """One model call, in a `chat <model>` span with its token usage (never the messages themselves).
    user_id: the person who addressed the bot; GitHub models run on their token (billed to github_org if set)."""
    started, api, reply, error = time.monotonic(), "openai", None, ""
    usage.last_counted.set(None)
    try:
        with telemetry.llm_span(model) as span:
            if model.startswith(GITHUB_PREFIX):
                host, model_id = parse_github_model(model)
                span.set_attributes({"gen_ai.system": "github", "gen_ai.response.model": model_id,
                                     "teambots.github.host": host})
                api, reply = "github", await _chat_github(model, messages, tools, user_id, github_org)
                return reply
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


def github_enabled() -> bool:
    return os.environ.get("TB_GITHUB_MODELS") == "1"


def github_hosts() -> dict[str, str]:
    """GitHub host -> its GitHub Models base URL (github_auth.hosts: github.com and TB_GITHUB_HOSTS)."""
    from . import github_auth
    return {h: c["models_url"] for h, c in github_auth.hosts().items()}


def parse_github_model(model: str) -> tuple[str, str]:
    """github:openai/gpt-4.1 -> (github.com, openai/gpt-4.1); github:x.ghe.com/openai/gpt-4.1 -> (x.ghe.com, ...)."""
    rest = model[len(GITHUB_PREFIX):]
    first, _, tail = rest.partition("/")
    return (first, tail) if "." in first and tail else ("github.com", rest)


def github_model_name(host: str, model_id: str) -> str:
    return GITHUB_PREFIX + (model_id if host == "github.com" else f"{host}/{model_id}")


async def _github_token(user_id: int | None, host: str) -> str:
    from . import github_auth
    from .auth import ReloginRequired
    if user_id is None:
        raise ModelAccessError("een GitHub-model draait op het GitHub-account van wie de bot aanspreekt; "
                               "die is hier niet bekend")
    try:
        return await asyncio.to_thread(github_auth.get_token, user_id, host)
    except ReloginRequired:
        where = "GitHub" if host == "github.com" else host
        how = ("koppel GitHub in de projectinstellingen (Koppel GitHub)" if host == "github.com" else
               f"plak een token van {host} in de projectinstellingen (GitHub-modellen)")
        raise ModelAccessError(f"deze bot gebruikt een GitHub-model en draait op je eigen {where}-account: "
                               f"{how} en probeer het opnieuw") from None


def _github_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


async def _chat_github(model: str, messages: list[dict], tools: list[dict], user_id: int | None,
                       org: str | None) -> dict:
    from . import github_auth
    host, model_id = parse_github_model(model)
    base = github_hosts().get(host)
    if not base:
        raise ModelAccessError(f"GitHub-host {host} is op deze server niet ingesteld (TB_GITHUB_HOSTS)")
    token = await _github_token(user_id, host)
    body: dict = {"model": model_id, "messages": [{k: v for k, v in m.items() if not k.startswith("_")}
                                                  for m in messages]}
    if tools:
        body["tools"] = tools
    key = "max_completion_tokens" if model_params(model).use_max_completion_tokens else "max_tokens"
    body[key] = MAX_COMPLETION_TOKENS
    path = f"/orgs/{quote(org, safe='')}/inference" if org else "/inference"
    try:
        r = await _post(model, f"{base}{path}/chat/completions", body, _github_headers(token),
                        quota="limiet van je GitHub-abonnement" if not org else f"limiet van GitHub-organisatie {org}")
    except RuntimeError as e:
        msg = str(e)
        if "HTTP 401" in msg:
            github_auth.forget(user_id, host)
            if host != "github.com":
                raise ModelAccessError(f"je token voor {host} is verlopen of ingetrokken: plak een nieuw token in "
                                       "de projectinstellingen (GitHub-modellen)") from None
            raise ModelAccessError("GitHub accepteert je koppeling niet meer: koppel GitHub opnieuw in de "
                                   "projectinstellingen") from None
        if "HTTP 403" in msg:
            via = f" via organisatie {org}" if org else ""
            raise ModelAccessError(f"je GitHub-account heeft geen toegang tot {model_id}{via} (GitHub Copilot of "
                                   "GitHub Models nodig, en Models-toestemming voor de TeamBots-app)") from None
        raise
    data = r.json()
    telemetry.record_usage(model, data.get("usage"))
    return data["choices"][0]["message"]


_github_models_cache: dict[tuple[int, str], tuple[float, list[ModelInfo]]] = {}


async def _github_catalog(user_id: int, host: str, base: str) -> list[ModelInfo]:
    cached = _github_models_cache.get((user_id, host))
    if cached and time.monotonic() - cached[0] < MODELS_CACHE_SECONDS:
        return cached[1]
    try:
        token = await _github_token(user_id, host)
        async with _client(30) as client:
            r = await client.get(f"{base}/catalog/models", headers=_github_headers(token))
        r.raise_for_status()
        models = [ModelInfo(github_model_name(host, m["id"]), m["id"], "GitHub") for m in r.json()
                  if "tool-calling" in (m.get("capabilities") or [])
                  and "text" in (m.get("supported_output_modalities") or ["text"])]
    except Exception:
        return []  # not cached: a later look may work
    _github_models_cache[(user_id, host)] = (time.monotonic(), models)
    return models


async def github_models(user_id: int) -> list[ModelInfo]:
    """The GitHub catalog models with tool calling this person can use, per linked host; [] when off or not linked."""
    from . import github_auth
    if not github_enabled():
        return []
    hosts = github_hosts()
    linked = await asyncio.to_thread(github_auth.linked_hosts, user_id)
    return [m for h in linked if h in hosts for m in await _github_catalog(user_id, h, hosts[h])]


async def models_for(user_id: int | None) -> list[ModelInfo]:
    """The Foundry deployments, plus the GitHub models of this person and the Copilot CLI and own-subscription Claude
    models (personal bots)."""
    from . import claude_personal, copilot
    if user_id is None:
        return await list_deployments()
    return (await list_deployments() + await github_models(user_id)
            + [ModelInfo(m, m[len(copilot.PREFIX):], "Copilot") for m in copilot.models()]
            + [ModelInfo(m, claude_personal.model_name(m), "Claude") for m in claude_personal.models()])


_models_cache: dict[str, tuple[float, list[ModelInfo]]] = {}


async def list_deployments() -> list[ModelInfo]:
    if config.LOGIN_ONLY:
        return []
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
