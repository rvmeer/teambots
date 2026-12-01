"""GitHub Models (besluit 030): models of the GitHub catalog, run on the GitHub token of the person who addresses
the bot. GitHub's OAuth comes from the mock in test_github; models.github.ai is a mock here."""
import json
import time

import httpx
import pytest


from app import llm
from tests import mock_llm
from tests.helpers import bot_texts, make_bot, messages, setup_project, wait_for
from tests.test_github import _link_github, gh  # noqa: F401

MODELS: dict = {}


def _models_handler(request: httpx.Request) -> httpx.Response:
    MODELS.setdefault("requests", []).append(request)
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer gh-access"):
        return httpx.Response(401, json={"message": "Bad credentials"})
    if request.url.path == "/user":
        return httpx.Response(200, json={"login": "a-ghe"})
    if request.url.path == "/catalog/models":
        if MODELS.get("catalog_status"):
            return httpx.Response(MODELS["catalog_status"], text="<html>")
        return httpx.Response(200, json=[
            {"id": "openai/gpt-4.1", "capabilities": ["streaming", "tool-calling"],
             "supported_output_modalities": ["text"]},
            {"id": "openai/text-embedding-3-small", "capabilities": [], "supported_output_modalities": ["embeddings"]},
            {"id": "microsoft/phi-4", "capabilities": ["streaming"]},  # no tool calling: a bot cannot use it
        ])
    if request.url.path.endswith("/chat/completions"):
        status = MODELS.get("status", 200)
        if status != 200:
            return httpx.Response(status, json={"error": "nope"}, headers=MODELS.get("headers", {}))
        body = json.loads(request.content)
        last = body["messages"][-1]["content"]
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant",
                                                                  "content": f"GH[{body['model']}]: {last}"}}],
                                         "usage": {"prompt_tokens": 3, "completion_tokens": 2}})
    return httpx.Response(404, json={"message": "Not Found"})


@pytest.fixture
def ghm(gh, monkeypatch):
    MODELS.clear()
    monkeypatch.setenv("TB_GITHUB_MODELS", "1")
    monkeypatch.setenv("TB_GITHUB_MODELS_URL", "http://ghm/")
    # GitHub Models answered here; Foundry (project bots) by the scripted mock LLM
    monkeypatch.setenv("TB_LLM_BASE_URL", "http://mock/")
    monkeypatch.setenv("TB_LLM_API_KEY", "test-key")
    foundry = httpx.ASGITransport(app=mock_llm.app)

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "mock":
            r = await foundry.handle_async_request(request)
            await r.aread()
            return httpx.Response(r.status_code, headers=r.headers, content=r.content)
        return _models_handler(request)
    monkeypatch.setattr(llm, "_transport", httpx.MockTransport(handler))
    llm._github_models_cache.clear()  # user ids repeat across fresh databases


def _names(c):
    return [m["name"] for m in c.get("/api/models").json()]


def _personal(c, pid, name="Dev", model="github:openai/gpt-4.1", **kw):
    return make_bot(c, pid, name=name, model=model, personal=True, **kw)


def test_github_models_only_for_people_who_linked_github(login, ghm, monkeypatch):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    _link_github(a)
    assert _names(a) == ["gpt-4o", "github:openai/gpt-4.1"]  # only models with tool calling
    assert {"name": "github:openai/gpt-4.1", "model": "openai/gpt-4.1", "format": "GitHub"} in a.get(
        "/api/models").json()
    assert _names(b) == ["gpt-4o"]
    monkeypatch.setenv("TB_GITHUB_MODELS", "")
    llm._github_models_cache.clear()
    assert _names(a) == ["gpt-4o"]  # off: hidden even for linked people


def test_github_models_only_in_personal_bots(login, ghm):
    """Project bots run on the project's Foundry; a personal bot on a GitHub model of its owner (besluit 031)."""
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    _link_github(a)
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Shared", "model": "github:openai/gpt-4.1"})
    assert r.status_code == 400 and "persoonlijke bot" in r.json()["detail"]
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Mine", "model": "gpt-4o", "personal": True})
    assert r.status_code == 400 and "Claude-model van je eigen account" in r.json()["detail"]
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Code", "model": "github:openai/gpt-4.1",
                                                  "kind": "coding", "personal": True})
    assert r.status_code == 400 and "copilot:" in r.json()["detail"]  # a personal coding bot: Copilot or Claude
    r = b.post(f"/api/projects/{pid}/bots", json={"name": "Other", "model": "github:openai/gpt-4.1",
                                                  "personal": True})
    assert r.status_code == 400 and "GitHub-account" in r.json()["detail"]  # b has no GitHub link
    assert _personal(a, pid)["personal"] is True


def test_a_personal_bot_is_only_for_its_owner(login, ghm):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _link_github(a)
    bot = _personal(a, pid)
    make_bot(b, pid, name="Shared")  # a project bot, for everyone
    assert [x["name"] for x in a.get(f"/api/projects/{pid}/bots").json()] == ["Dev", "Shared"]
    assert [x["name"] for x in b.get(f"/api/projects/{pid}/bots").json()] == ["Shared"]
    assert b.patch(f"/api/bots/{bot['id']}", json={"instructions": "x"}).status_code == 404
    assert b.delete(f"/api/bots/{bot['id']}").status_code == 404

    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})
    wait_for(lambda: any(t.startswith("GH[openai/gpt-4.1]") for t in bot_texts(a, chat)))
    reply = next(m for m in messages(b, chat) if m["author"]["type"] == "bot")
    assert reply["author"]["owner"]["name"] == "a"  # everyone sees whose bot it is
    call = MODELS["requests"][-1]
    assert call.headers["authorization"] == "Bearer gh-access-1"
    assert json.loads(call.content)["max_completion_tokens"] == 8192

    calls = len(MODELS["requests"])
    b.post(f"/api/chats/{chat}/messages", json={"content": "@dev ook hoi"})  # not b's bot: nothing starts
    b.post(f"/api/chats/{chat}/messages", json={"content": "@shared zeg @dev hoi"})  # nor through another bot
    wait_for(lambda: sum(m["author"]["type"] == "bot" and m["kind"] == "text" for m in messages(a, chat)) == 2)
    time.sleep(0.5)
    assert len(MODELS["requests"]) == calls
    assert not [m for m in messages(a, chat) if m["kind"] == "error"]


def test_the_project_can_pay_through_an_organisation(login, ghm):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _link_github(a)
    _personal(a, pid)
    assert a.patch(f"/api/projects/{pid}", json={"github_models_org": "ict"}).json()["github_models"] == {
        "available": True, "org": "ict"}
    assert b.patch(f"/api/projects/{pid}", json={"github_models_org": "x"}).status_code == 403  # owner only
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})
    wait_for(lambda: any(t.startswith("GH[openai/gpt-4.1]") for t in bot_texts(a, chat)))
    assert MODELS["requests"][-1].url.path == "/orgs/ict/inference/chat/completions"


@pytest.mark.parametrize("status,headers,expected", [
    (403, {}, "geen toegang tot openai/gpt-4.1"),
    (429, {"retry-after": "86400"}, "limiet van je GitHub-abonnement"),  # a daily limit: no waiting for it
])
def test_refusals_from_github_models(login, ghm, status, headers, expected):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _link_github(a)
    _personal(a, pid)
    MODELS.update(status=status, headers=headers)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})
    errors = wait_for(lambda: [m["content"] for m in messages(a, chat) if m["kind"] == "error"])
    assert expected in errors[0]


def test_model_params_of_a_github_model():
    assert llm.model_params("github:openai/gpt-4.1").context_tokens == 1_000_000
    assert llm.model_params("github:anthropic/claude-sonnet-4").use_max_completion_tokens is False


def _ghe(monkeypatch):
    """acme.ghe.com: API and Models both answered by the Models mock; github.com stays the test_github mock."""
    from app import github_auth
    from tests.test_github import _handler as github_handler
    monkeypatch.setenv("TB_GITHUB_HOSTS", '{"acme.ghe.com": {"api_url": "http://ghe-api/", '
                                          '"models_url": "http://ghe-models/"}}')
    monkeypatch.setattr(github_auth, "_transport", httpx.MockTransport(
        lambda r: _models_handler(r) if r.url.host.startswith("ghe-") else github_handler(r)))


def test_link_a_ghe_host_with_a_pasted_token(login, ghm, monkeypatch):
    """A GHE host with data residency has no GitHub App: the person pastes a token (UserToken.host)."""
    _ghe(monkeypatch)
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    assert a.get("/api/github/hosts").json() == [{"host": "acme.ghe.com", "linked": False, "account": "",
                                                  "token_url": "https://acme.ghe.com/settings/personal-access-tokens/new"}]
    r = a.put("/api/github/hosts/acme.ghe.com/token", json={"token": "wrong"})
    assert r.status_code == 400 and "accepteert dit token niet" in r.json()["detail"]
    assert a.put("/api/github/hosts/elsewhere.ghe.com/token", json={"token": "x"}).status_code == 404
    r = a.put("/api/github/hosts/acme.ghe.com/token", json={"token": "gh-access-ghe"}).json()
    assert (r["linked"], r["account"], r["models"]) == (True, "a-ghe", True) and "gh-access-ghe" not in str(r)
    # linked on acme.ghe.com but not on github.com: only the acme models
    assert [n for n in _names(a) if n.startswith("github:")] == ["github:acme.ghe.com/openai/gpt-4.1"]
    assert _names(b) == ["gpt-4o"]
    _personal(a, pid, model="github:acme.ghe.com/openai/gpt-4.1")
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})
    wait_for(lambda: any(t.startswith("GH[openai/gpt-4.1]") for t in bot_texts(a, chat)))
    call = MODELS["requests"][-1]
    assert call.url.host == "ghe-models" and call.headers["authorization"] == "Bearer gh-access-ghe"

    MODELS.update(status=401)  # the token expired or was revoked: dropped, the person pastes a new one
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev nog eens"})
    errors = wait_for(lambda: [m["content"] for m in messages(a, chat)
                               if m["kind"] == "error" and "verlopen" in m["content"]])
    assert "verlopen of ingetrokken" in errors[0] and "plak een nieuw token" in errors[0]
    assert a.get("/api/github/hosts").json()[0]["linked"] is False


def test_a_token_without_models_access_is_kept_with_a_warning(login, ghm, monkeypatch):
    _ghe(monkeypatch)
    (a,), _, _ = setup_project(login, "a@ict.nl")
    MODELS["catalog_status"] = 403  # Models off for the enterprise (as on ictgroup.ghe.com, 28-11)
    r = a.put("/api/github/hosts/acme.ghe.com/token", json={"token": "gh-access-ghe"}).json()
    assert (r["linked"], r["models"], r["models_status"]) == (True, False, 403)
    assert a.delete("/api/github/hosts/acme.ghe.com/token").json()["linked"] is False


def test_parse_github_model():
    assert llm.parse_github_model("github:openai/gpt-4.1") == ("github.com", "openai/gpt-4.1")
    assert llm.parse_github_model("github:x.ghe.com/openai/gpt-4.1") == ("x.ghe.com", "openai/gpt-4.1")
