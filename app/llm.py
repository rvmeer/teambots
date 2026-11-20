"""Chat completions on the AI Foundry `tandi-openai` (Azure OpenAI API) with the VM's managed
identity, and the list of chat deployments from Azure Resource Manager.

TB_LLM_BASE_URL with TB_LLM_API_KEY points at another server (tests, local demos) using an api-key.
TB_MODELS (comma-separated) replaces the deployment list.
"""
import asyncio
import os
import time
from urllib.parse import quote
from dataclasses import dataclass
from functools import lru_cache

import httpx

from . import config

API_VERSION = "2024-10-21"
ARM_API_VERSION = "2024-10-01"
MAX_COMPLETION_TOKENS = 8192
MODELS_CACHE_SECONDS = 600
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


# Longest prefix wins. Reasoning models take no temperature.
_PARAMS = [
    ("gpt-4o", ModelParams(128_000, True, True)),
    ("gpt-4.1", ModelParams(1_000_000, True, True)),
    ("gpt-5", ModelParams(400_000, True, False)),
    ("o1", ModelParams(200_000, True, False)),
    ("o3", ModelParams(200_000, True, False)),
    ("o4", ModelParams(200_000, True, False)),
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


async def chat(model: str, messages: list[dict], tools: list[dict]) -> dict:
    base = os.environ.get("TB_LLM_BASE_URL") or config.FOUNDRY_ENDPOINT
    if os.environ.get("TB_LLM_BASE_URL"):
        headers = {"api-key": os.environ.get("TB_LLM_API_KEY", "")}
    else:
        token = await asyncio.to_thread(_bearer, "https://cognitiveservices.azure.com/.default")
        headers = {"Authorization": f"Bearer {token}"}
    body: dict = {"messages": messages}
    if tools:
        body["tools"] = tools
    key = "max_completion_tokens" if model_params(model).use_max_completion_tokens else "max_tokens"
    body[key] = MAX_COMPLETION_TOKENS
    url = f"{base.rstrip('/')}/openai/deployments/{quote(model, safe='')}/chat/completions?api-version={API_VERSION}"
    async with _client() as client:
        r = await client.post(url, json=body, headers=headers)
    if r.status_code >= 400:
        raise RuntimeError(f"model {model} gaf HTTP {r.status_code}: {r.text[:500]}")
    return r.json()["choices"][0]["message"]


_models_cache: dict[str, tuple[float, list[ModelInfo]]] = {}


async def list_deployments() -> list[ModelInfo]:
    override = os.environ.get("TB_MODELS")
    if override:
        return [ModelInfo(m.strip(), m.strip()) for m in override.split(",") if m.strip()]
    cached = _models_cache.get("all")
    if cached and time.monotonic() - cached[0] < MODELS_CACHE_SECONDS:
        return cached[1]
    token = await asyncio.to_thread(_bearer, "https://management.azure.com/.default")
    url = f"https://management.azure.com{config.FOUNDRY_RESOURCE_ID}/deployments?api-version={ARM_API_VERSION}"
    async with _client(30) as client:
        r = await client.get(url, headers={"Authorization": f"Bearer {token}"})
    r.raise_for_status()
    models = [ModelInfo(d["name"], d.get("properties", {}).get("model", {}).get("name", d["name"]))
              for d in r.json().get("value", [])
              if d.get("properties", {}).get("capabilities", {}).get("chatCompletion") == "true"]
    _models_cache["all"] = (time.monotonic(), models)
    return models
