"""GitHub Models (besluit 025): models of the GitHub catalog, run on the GitHub token of the person who addresses
the bot. GitHub's OAuth comes from the mock in test_github; models.github.ai is a mock here."""
import json

import httpx
import pytest

from sqlmodel import Session, select

from app import db, llm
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
    monkeypatch.setattr(llm, "_transport", httpx.MockTransport(_models_handler))
    llm._github_models_cache.clear()  # user ids repeat across fresh databases


def _names(c):
    return [m["name"] for m in c.get("/api/models").json()]


def test_github_models_only_for_people_who_linked_github(login, ghm, monkeypatch):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    _link_github(a)
    assert _names(a) == ["gpt-4o", "github:openai/gpt-4.1"]  # only models with tool calling
    assert {"name": "github:openai/gpt-4.1", "model": "openai/gpt-4.1", "format": "GitHub"} in a.get(
        "/api/models").json()
    assert _names(b) == ["gpt-4o"]
    assert make_bot(a, pid, model="github:openai/gpt-4.1")["model"] == "github:openai/gpt-4.1"
    r = b.post(f"/api/projects/{pid}/bots", json={"name": "Other", "model": "github:openai/gpt-4.1"})
    assert r.status_code == 400 and "GitHub-account" in r.json()["detail"]
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Code", "model": "github:openai/gpt-4.1",
                                                  "kind": "coding"})
    assert r.status_code == 400  # Claude Code needs a Foundry Claude model
    monkeypatch.setenv("TB_GITHUB_MODELS", "")
    llm._github_models_cache.clear()
    assert _names(a) == ["gpt-4o"]  # off: hidden even for linked people


def test_bot_runs_on_the_token_of_the_person_who_addresses_it(login, ghm, monkeypatch):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _link_github(a)
    make_bot(a, pid, model="github:openai/gpt-4.1")
    assert a.patch(f"/api/projects/{pid}", json={"github_models_org": "ict"}).json()["github_models"] == {
        "available": True, "org": "ict"}
    assert b.patch(f"/api/projects/{pid}", json={"github_models_org": "x"}).status_code == 403  # owner only
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})
    wait_for(lambda: any(t.startswith("GH[openai/gpt-4.1]") for t in bot_texts(a, chat)))
    call = MODELS["requests"][-1]
    assert call.url.path == "/orgs/ict/inference/chat/completions"
    assert call.headers["authorization"] == "Bearer gh-access-1"
    assert json.loads(call.content)["max_completion_tokens"] == 8192

    b.post(f"/api/chats/{chat}/messages", json={"content": "@dev ook hoi"})  # b has no GitHub link
    errors = wait_for(lambda: [m["content"] for m in messages(b, chat) if m["kind"] == "error"])
    assert "koppel GitHub" in errors[0]


@pytest.mark.parametrize("status,headers,expected", [
    (403, {}, "geen toegang tot openai/gpt-4.1"),
    (429, {"retry-after": "86400"}, "limiet van je GitHub-abonnement"),  # a daily limit: no waiting for it
])
def test_refusals_from_github_models(login, ghm, status, headers, expected):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _link_github(a)
    make_bot(a, pid, model="github:openai/gpt-4.1")
    MODELS.update(status=status, headers=headers)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})
    errors = wait_for(lambda: [m["content"] for m in messages(a, chat) if m["kind"] == "error"])
    assert expected in errors[0]


def test_model_params_of_a_github_model():
    assert llm.model_params("github:openai/gpt-4.1").context_tokens == 1_000_000
    assert llm.model_params("github:anthropic/claude-sonnet-4").use_max_completion_tokens is False


def test_fallback_model_for_people_without_access(login, ghm):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _link_github(a)
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "Dev", "model": "github:openai/gpt-4.1",
                                                  "fallback_model": "github:openai/gpt-4.1"})
    assert r.status_code == 400  # the fallback must be a Foundry deployment
    bot = make_bot(a, pid, model="github:openai/gpt-4.1", fallback_model="gpt-4o")
    assert bot["fallback_model"] == "gpt-4o"
    b.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})  # b has no GitHub link
    wait_for(lambda: any(m["kind"] == "step" and "verder met gpt-4o" in m["content"] for m in messages(b, chat)))
    assert not [m for m in messages(b, chat) if m["kind"] == "error"]
    # a Foundry model needs no fallback: switching to one clears it
    assert a.patch(f"/api/bots/{bot['id']}", json={"model": "gpt-4o"}).json()["fallback_model"] == ""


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
    make_bot(a, pid, model="github:acme.ghe.com/openai/gpt-4.1")
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})
    wait_for(lambda: any(t.startswith("GH[openai/gpt-4.1]") for t in bot_texts(a, chat)))
    call = MODELS["requests"][-1]
    assert call.url.host == "ghe-models" and call.headers["authorization"] == "Bearer gh-access-ghe"

    b.post(f"/api/chats/{chat}/messages", json={"content": "@dev ook hoi"})  # b pasted no token
    errors = wait_for(lambda: [m["content"] for m in messages(b, chat) if m["kind"] == "error"])
    assert "plak een token van acme.ghe.com" in errors[0]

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
