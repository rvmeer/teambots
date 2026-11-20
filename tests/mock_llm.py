"""A scripted Azure OpenAI deployment for tests and local demos.

User message contains `TOOL:{"name": ..., "arguments": {...}}`  -> answers with that tool call
Last message is a tool result                                   -> "RESULT: <tool output>"
User message contains `SLOW <seconds>`                          -> waits that long first
Anything else                                                   -> "ECHO[<deployment>]: <last user text>"
"""
import asyncio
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
    slow = re.search(r"SLOW (\d+(?:\.\d+)?)", text)
    if slow and last["role"] == "user":
        await asyncio.sleep(float(slow.group(1)))
    if last["role"] == "tool":
        msg = {"role": "assistant", "content": f"RESULT: {last['content']}"}
    elif "TOOL:" in text and body.get("tools"):
        call = json.loads(text.split("TOOL:", 1)[1].strip())
        msg = {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call_" + uuid.uuid4().hex[:12], "type": "function",
            "function": {"name": call["name"], "arguments": json.dumps(call.get("arguments", {}))}}]}
    else:
        msg = {"role": "assistant", "content": f"ECHO[{deployment}]: {text}"}
    return {"id": "x", "object": "chat.completion", "model": deployment,
            "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
