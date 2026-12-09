"""An admin closes the AI Foundry for all projects (settings.py): project bots say so instead of running."""
import asyncio

import pytest

from app import llm, settings
from tests.helpers import agent_env, make_bot, messages, setup_project, wait_for  # noqa: F401


def _close(login, on=True):
    admin = login("admin@ict.nl")
    r = admin.put("/api/admin/settings", json={"foundry_blocked": on})
    assert r.status_code == 200 and r.json() == {"foundry_blocked": on}
    settings._cache.clear()


def test_only_an_admin_closes_the_foundry(login):
    a = login("a@ict.nl")
    assert a.put("/api/admin/settings", json={"foundry_blocked": True}).status_code == 403
    assert a.get("/api/admin/settings").status_code == 403
    admin = login("admin@ict.nl")
    assert admin.get("/api/admin/settings").json() == {"foundry_blocked": False}
    _close(login)
    assert admin.get("/api/admin/settings").json() == {"foundry_blocked": True}
    _close(login, False)
    assert not settings.foundry_blocked()


def test_a_project_bot_says_the_foundry_is_closed(login, agent_env):  # noqa: F811
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    _close(login)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hallo"})
    err = wait_for(lambda: [m["content"] for m in messages(a, chat) if m["kind"] == "error"])
    assert "AI Foundry staat tijdelijk dicht" in err[0] and "persoonlijke bots" in err[0]
    with pytest.raises(llm.FoundryBlocked):
        asyncio.run(llm._auth_headers("api-key"))  # every other Foundry call stops here
    _close(login, False)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev nog eens"})
    turns = wait_for(lambda: [t for t in a.get(f"/api/chats/{chat}/turns").json() if t["status"] == "done"])
    assert len(turns) == 1  # open again: the bot runs


def test_a_personal_bot_does_not_use_the_foundry():
    from app import db
    assert settings.uses_foundry(db.Bot(model="gpt-4o", engine=""))
    assert settings.uses_foundry(db.Bot(model="claude-opus-5-5", engine="claude-code", kind="coding"))
    assert not settings.uses_foundry(db.Bot(model="github:openai/gpt-4.1", engine=""))
    assert not settings.uses_foundry(db.Bot(model="copilot:auto", engine="copilot"))
