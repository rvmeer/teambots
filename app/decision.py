"""Microsoft-Decision on the AI Foundry `tandi-openai`: answers choice questions about a state with a probability
per option, without generating text.

    POST {FOUNDRY_ENDPOINT}/providers/microsoft/v1/systemone
    {"model": <deployment>, "state": {...}, "questions": {<name>: {"type": "choice", "instructions", "criteria"}}}
 -> {"answers": {<name>: {"type": "choice", "choice", "confidence", "probabilities": {option: p}}}}

Same credential as llm.py (managed identity, or TB_LLM_BASE_URL with an api-key in tests). One attempt with a short
timeout and no waiting out rate limits: callers use the answer only when it comes quickly.
"""
import os
from dataclasses import dataclass, field

import httpx

from . import config, llm

PATH = "/providers/microsoft/v1/systemone"


@dataclass(frozen=True)
class Choice:
    choice: str
    confidence: float
    probabilities: dict[str, float] = field(default_factory=dict)


async def choose(model: str, state: dict, name: str, instructions: str, criteria: dict[str, str],
                 timeout: float) -> Choice:
    """Ask one choice question. Raises on any error or on an answer that is not one of the options."""
    base = (os.environ.get("TB_LLM_BASE_URL") or config.FOUNDRY_ENDPOINT).rstrip("/")
    body = {"model": model, "state": state,
            "questions": {name: {"type": "choice", "instructions": instructions, "criteria": criteria}}}
    headers = await llm._auth_headers("api-key")
    async with httpx.AsyncClient(transport=llm._transport, timeout=timeout) as client:
        r = await client.post(base + PATH, json=body, headers=headers)
    if r.status_code >= 400:
        raise RuntimeError(f"model {model} gaf HTTP {r.status_code}: {r.text[:300]}")
    answer = (r.json().get("answers") or {}).get(name) or {}
    choice = answer.get("choice")
    if answer.get("type") != "choice" or choice not in criteria:
        raise ValueError(f"model {model} gaf geen geldige keuze: {str(answer)[:300]}")
    probs = {k: float(v) for k, v in (answer.get("probabilities") or {}).items() if k in criteria}
    confidence = float(answer.get("confidence", probs.get(choice, 0.0)))
    return Choice(choice, confidence, probs)
