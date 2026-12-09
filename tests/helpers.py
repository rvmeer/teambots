import time

import httpx
import pytest

from app import llm
from tests import mock_llm


@pytest.fixture
def agent_env(monkeypatch):
    """Bots talk to the scripted mock deployment."""
    monkeypatch.setenv("TB_LLM_BASE_URL", "http://mock/")
    monkeypatch.setenv("TB_LLM_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_transport", httpx.ASGITransport(app=mock_llm.app))


def wait_for(fn, timeout=10.0, interval=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition not met in time")


def setup_project(login, *emails):
    """Owner = first email; the others join through an invite. Returns (clients, project id, chat id)."""
    clients = [login(e) for e in emails]
    owner = clients[0]
    p = owner.post("/api/projects", json={"name": "P"}).json()
    code = owner.post(f"/api/projects/{p['id']}/invites").json()["code"]
    for c in clients[1:]:
        c.post(f"/api/invites/{code}/accept")
    return clients, p["id"], p["chats"][0]["id"]


def make_bot(c, pid, name="Dev", **kw):
    r = c.post(f"/api/projects/{pid}/bots", json={"name": name, "model": "gpt-4o"} | kw)
    assert r.status_code == 200, r.text
    return r.json()


def messages(c, chat_id):
    return c.get(f"/api/chats/{chat_id}/messages").json()


def bot_texts(c, chat_id):
    return [m["content"] for m in messages(c, chat_id) if m["author"]["type"] == "bot" and m["kind"] == "text"]


def tool(name, /, **arguments):
    import json
    return "TOOL:" + json.dumps({"name": name, "arguments": arguments})
