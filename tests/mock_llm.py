"""A scripted Azure OpenAI deployment (and Anthropic Messages endpoint) for tests and local demos.

User message contains `TOOL:{"name": ..., "arguments": {...}}`  -> answers with that tool call
Last message is a tool result                                   -> "RESULT: <tool output>"
User message contains `SLOW <seconds>`                          -> waits that long first
Anything else                                                   -> "ECHO[<deployment>]: <last user text>"
"""
import asyncio
import base64
import json
import re
import uuid

from fastapi import FastAPI, Header, HTTPException, Request

app = FastAPI()
API_KEY = "test-key"
SEEN: dict = {"requests": []}


@app.post("/openai/deployments/{deployment}/chat/completions")
async def completions(deployment: str, request: Request, api_key: str = Header(default="", alias="api-key")):
    if api_key != API_KEY:
        raise HTTPException(401, "bad key")
    body = await request.json()
    SEEN["requests"] = (SEEN["requests"] + [body])[-50:]
    msgs = body["messages"]
    last = msgs[-1]
    last_user = next((m for m in reversed(msgs) if m["role"] == "user"), {"content": ""})
    text = last_user.get("content") or ""
    if isinstance(text, list):
        text = " ".join(p.get("text", "") for p in text)
    slow = re.search(r"SLOW (\d+(?:\.\d+)?)", text)
    if slow and last["role"] == "user":
        await asyncio.sleep(float(slow.group(1)))
    images = [p["image_url"]["url"] for p in last["content"] if p.get("type") == "image_url"] \
        if isinstance(last["content"], list) else []
    if images:
        header, data = images[-1].split(",", 1)
        msg = {"role": "assistant", "content": f"IMAGE: {header[5:].split(';')[0]} {len(base64.b64decode(data))}"}
    elif last["role"] == "tool":
        msg = {"role": "assistant", "content": f"RESULT: {last['content']}"}
    elif "TOOL:" in text and body.get("tools"):
        call = json.JSONDecoder().raw_decode(text.split("TOOL:", 1)[1].strip())[0]
        msg = {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call_" + uuid.uuid4().hex[:12], "type": "function",
            "function": {"name": call["name"], "arguments": json.dumps(call.get("arguments", {}))}}]}
    else:
        msg = {"role": "assistant", "content": f"ECHO[{deployment}]: {text}"}
    return {"id": "x", "object": "chat.completion", "model": deployment,
            "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}


@app.post("/anthropic/v1/messages")
async def messages(request: Request, api_key: str = Header(default="", alias="x-api-key")):
    """Same script as above in the Anthropic Messages format. A tool call comes with a signed thinking
    block, which the API requires back unchanged in the next request."""
    if api_key != API_KEY:
        raise HTTPException(401, "bad key")
    if request.headers.get("anthropic-version") != "2023-06-01":
        raise HTTPException(400, "anthropic-version missing")
    body = await request.json()
    SEEN["requests"] = (SEEN["requests"] + [body])[-50:]
    last = body["messages"][-1]
    blocks = last["content"] if isinstance(last["content"], list) else [{"type": "text", "text": last["content"]}]
    results = [b for b in blocks if b["type"] == "tool_result"]
    text = " ".join(b.get("text", "") for b in blocks if b["type"] == "text")
    images = [b["source"] for b in blocks if b["type"] == "image"]
    if images:
        src = images[-1]
        content = [{"type": "text", "text": f"IMAGE: {src['media_type']} {len(base64.b64decode(src['data']))}"}]
    elif results:
        content = [{"type": "text", "text": f"RESULT: {results[-1]['content']}"}]
    elif "TOOL:" in text and body.get("tools"):
        call = json.JSONDecoder().raw_decode(text.split("TOOL:", 1)[1].strip())[0]
        content = [{"type": "thinking", "thinking": "", "signature": "sig-mock"},
                   {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:12], "name": call["name"],
                    "input": call.get("arguments", {})}]
    else:
        content = [{"type": "text", "text": f"ECHO[{body['model']}]: {text}"}]
    return {"id": "msg_x", "type": "message", "role": "assistant", "model": body["model"], "content": content,
            "stop_reason": "tool_use" if content[-1]["type"] == "tool_use" else "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1}}


@app.post("/openai/v1/responses")
async def responses(request: Request, api_key: str = Header(default="", alias="api-key")):
    """Same script in the Responses format (OpenAI reasoning models such as Sol). A tool call comes with a
    reasoning item that has to go back unchanged."""
    if api_key != API_KEY:
        raise HTTPException(401, "bad key")
    body = await request.json()
    SEEN["requests"] = (SEEN["requests"] + [body])[-50:]
    last = body["input"][-1]
    if last.get("type") == "function_call_output":
        out = [{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": f"RESULT: {last['output']}"}]}]
    else:
        parts = last["content"] if isinstance(last["content"], list) else [{"type": "input_text", "text": last["content"]}]
        text = " ".join(p.get("text", "") for p in parts if p["type"] == "input_text")
        images = [p["image_url"] for p in parts if p["type"] == "input_image"]
        if images:
            header, data = images[-1].split(",", 1)
            reply = f"IMAGE: {header[5:].split(';')[0]} {len(base64.b64decode(data))}"
            out = [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": reply}]}]
        elif "TOOL:" in text and body.get("tools"):
            call = json.JSONDecoder().raw_decode(text.split("TOOL:", 1)[1].strip())[0]
            out = [{"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "enc-mock"},
                   {"type": "function_call", "id": "fc_1", "call_id": "call_" + uuid.uuid4().hex[:12],
                    "name": call["name"], "arguments": json.dumps(call.get("arguments", {}))}]
        else:
            out = [{"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": f"ECHO[{body['model']}]: {text}"}]}]
    return {"id": "resp_x", "object": "response", "model": body["model"], "output": out,
            "usage": {"input_tokens": 1, "output_tokens": 1}}


DECISION: dict = {"answer": None, "delay": 0.0}  # tests set the next answer of the decision endpoint


@app.post("/providers/microsoft/v1/systemone")
async def systemone(request: Request, api_key: str = Header(default="", alias="api-key")):
    """Microsoft-Decision: answers each choice question with DECISION["answer"] (a dict with choice, confidence,
    probabilities), or with the fallback option at 1.0."""
    if api_key != API_KEY:
        raise HTTPException(401, "bad key")
    body = await request.json()
    SEEN["requests"] = (SEEN["requests"] + [body])[-50:]
    if DECISION["delay"]:
        await asyncio.sleep(DECISION["delay"])
    answers = {}
    for name, q in body["questions"].items():
        options = list(q["criteria"])
        answer = DECISION["answer"] or {"choice": options[-1], "confidence": 1.0, "probabilities": {options[-1]: 1.0}}
        answers[name] = {"type": q["type"], **answer}
    return {"model": body["model"], "answers": answers}
