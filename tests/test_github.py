"""GitHub as a second source-control provider: linking a person's account (OAuth through the GitHub App),
linking a project to repos, and what the bot tools do with it. GitHub itself is a mock (httpx.MockTransport)."""
import asyncio
import base64
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlmodel import Session

from app import db, github_auth
from app.scm import github
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401

SEEN: dict = {}


def _handler(request: httpx.Request) -> httpx.Response:
    url, path = request.url, request.url.path
    SEEN.setdefault("requests", []).append((request.method, path, dict(url.params)))
    if path == "/login/oauth/access_token":
        form = parse_qs(request.content.decode())
        SEEN.setdefault("token", []).append({k: v[0] for k, v in form.items()})
        assert form["client_secret"] == ["gh-secret"]
        if form.get("grant_type") == ["refresh_token"]:
            if form["refresh_token"][0] != "refresh-1":
                return httpx.Response(200, json={"error": "bad_refresh_token"})
            return httpx.Response(200, json={"access_token": "gh-access-2", "expires_in": 28800,
                                             "refresh_token": "refresh-2"})
        if form["code"] != ["good-code"]:
            return httpx.Response(200, json={"error": "bad_verification_code"})
        return httpx.Response(200, json={"access_token": "gh-access-1", "expires_in": 28800,
                                         "refresh_token": "refresh-1"})
    if not request.headers.get("authorization", "").startswith("Bearer gh-access"):
        return httpx.Response(401, json={"message": "Bad credentials"})
    if path == "/user":
        return httpx.Response(200, json={"login": "koen-gh"})
    if request.headers["authorization"] == "Bearer gh-access-revoked":
        return httpx.Response(401, json={"message": "Bad credentials"})
    if path == "/user/installations":
        return httpx.Response(200, json={"installations": [{"id": 7, "account": {"login": "Koen"}},
                                                          {"id": 8, "account": {"login": "someone-else"}}]})
    if path == "/user/installations/7/repositories":
        return httpx.Response(200, json={"repositories": [{"name": "TestRepo"}, {"name": "other"}]})
    if path == "/repos/koen/TestRepo/pulls":
        return httpx.Response(201 if request.method == "POST" else 200,
                              json={"method": request.method, "body": json.loads(request.content or b"null")})
    return httpx.Response(404, json={"message": "Not Found"})


@pytest.fixture
def gh(monkeypatch):
    SEEN.clear()
    transport = httpx.MockTransport(_handler)
    monkeypatch.setenv("TB_GITHUB_CLIENT_ID", "gh-client")
    monkeypatch.setenv("TB_GITHUB_APP_SLUG", "teambots-test")
    monkeypatch.setenv("TB_SECRET_TEAMBOTS_GITHUB_CLIENT_SECRET", "gh-secret")
    monkeypatch.setenv("TB_GITHUB_OAUTH_URL", "http://gh/")
    monkeypatch.setenv("TB_GITHUB_API_URL", "http://gh-api/")
    monkeypatch.setattr(github_auth, "_transport", transport)
    monkeypatch.setattr(github, "_transport", transport)
    github_auth._cache.clear()
    yield


def _link_github(c):
    """Runs the OAuth round trip in the test client; returns the final redirect location."""
    r = c.get("/auth/github/login", params={"next": "/?project=1&view=settings"}, follow_redirects=False)
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["client_id"] == ["gh-client"] and q["redirect_uri"] == ["http://testserver/auth/github/callback"]
    r = c.get("/auth/github/callback", params={"code": "good-code", "state": q["state"][0]}, follow_redirects=False)
    assert r.status_code == 302
    return r.headers["location"]


def _providers(c):
    return {p["name"]: p for p in c.get("/api/scm/providers").json()}


def test_github_is_hidden_until_the_app_is_registered(login, monkeypatch):
    monkeypatch.delenv("TB_GITHUB_CLIENT_ID", raising=False)
    github_auth._settings.clear()
    c = login("a@ict.nl")
    assert set(_providers(c)) == {"azure-devops"}


def test_a_person_links_their_github_account(login, gh):
    c = login("a@ict.nl")
    assert _providers(c)["github"]["linked"] is False and _providers(c)["github"]["account"] == ""
    assert _providers(c)["github"]["install_url"] == "http://gh/apps/teambots-test/installations/new"
    assert _link_github(c) == "/?project=1&view=settings"
    assert _providers(c)["github"]["linked"] is True
    assert _providers(c)["github"]["account"] == "koen-gh"  # the login GET /user gave, shown as "Gekoppeld als"
    uid = c.get("/api/me").json()["id"]
    assert github_auth.get_token(uid) == "gh-access-1"
    github_auth._cache.clear()  # expired: the refresh token gives a new one, and rotates
    assert github_auth.get_token(uid) == "gh-access-2"
    github_auth._cache.clear()
    with pytest.raises(github_auth.ReloginRequired):  # refresh-1 was used up
        github_auth.get_token(uid)
    assert c.delete("/api/scm/github/link").status_code == 200
    assert _providers(c)["github"]["linked"] is False


def test_oauth_app_credentials_show_configuration_error_instead_of_gateway_failure(login, gh, monkeypatch):
    c = login("a@ict.nl")
    _link_github(c)

    def handler(request):
        if request.url.path == "/user/installations":
            return httpx.Response(403, json={
                "message": "You must authenticate with an access token authorized to a GitHub App "
                           "in order to list installations"})
        return _handler(request)

    monkeypatch.setattr(github, "_transport", httpx.MockTransport(handler))
    for path in ("/api/scm/github/accounts", "/api/scm/projects?provider=github&org=koen"):
        response = c.get(path)
        assert response.status_code == 409
        assert "GitHub OAuth App" in response.json()["detail"]
        assert "GitHub App-client-id" in response.json()["detail"]
        assert "X-TeamBots-Down" not in response.headers
    assert c.get("/api/me").status_code == 200


def test_callback_refuses_a_wrong_state(login, gh):
    c = login("a@ict.nl")
    c.get("/auth/github/login", follow_redirects=False)
    r = c.get("/auth/github/callback", params={"code": "good-code", "state": "forged"}, follow_redirects=False)
    assert "github_error=verlopen" in r.headers["location"]
    assert _providers(c)["github"]["linked"] is False


def test_link_a_project_to_github_repos(login, gh):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    put = lambda project, org="koen": a.put(f"/api/projects/{pid}/scm",  # noqa: E731
                                            json={"provider": "github", "org": org, "project": project})
    assert put("TestRepo").status_code == 401  # account not linked yet
    _link_github(a)
    assert a.get("/api/scm/projects", params={"provider": "github", "org": "koen"}).json() == ["other", "TestRepo"]
    r = a.get("/api/scm/projects", params={"provider": "github", "org": "nobody"})
    assert r.status_code == 409 and "niet geïnstalleerd op nobody" in r.json()["detail"]  # UI: "Installeer de App"
    assert put("Missing").status_code == 400
    assert put("").status_code == 400
    assert put("testrepo, TestRepo").status_code == 200  # names as GitHub has them, without duplicates
    assert a.get(f"/api/projects/{pid}").json()["scm"] == {"provider": "github", "label": "GitHub", "org": "koen",
                                                           "project": "TestRepo"}


def test_provider_only_reaches_linked_repos():
    p = github.GitHubProvider()
    assert p.clone_url("koen", "TestRepo,other", "testrepo") == "https://github.com/koen/TestRepo.git"
    with pytest.raises(ValueError):
        p.clone_url("koen", "TestRepo", "secret-repo")
    with pytest.raises(ValueError):
        p.clone_url("koen/../x", "TestRepo", "TestRepo")
    prompt = p.prompt("koen", "TestRepo,other")
    assert "`TestRepo`, `other`" in prompt and "DevOps" not in prompt


def test_git_header_is_basic_with_the_persons_token(login, gh):
    c = login("a@ict.nl")
    _link_github(c)
    uid = c.get("/api/me").json()["id"]
    header = asyncio.run(github.GitHubProvider().git_auth_header(uid))
    assert header == "Authorization: Basic " + base64.b64encode(b"x-access-token:gh-access-1").decode()


def _github_project(pid):
    with Session(db.get_engine()) as s:
        p = s.get(db.Project, pid)
        p.scm_provider, p.scm_org, p.scm_project = "github", "koen", "TestRepo"
        s.add(p)
        s.commit()


def test_bot_calls_the_github_api_as_the_person(login, gh, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _link_github(a)
    _github_project(pid)
    make_bot(a, pid)  # on by default: the project has a repo link
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "scm_api", method="POST", path="repos/koen/TestRepo/pulls", body={"title": "x"})})
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"), None))
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_once"})
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert "HTTP 201" in reply and '"title":"x"' in reply.replace(' ', '')


def test_missing_github_link_asks_to_link(login, gh, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _github_project(pid)
    make_bot(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "scm_api", method="GET", path="repos/koen/TestRepo/pulls")})
    wait_for(lambda: bot_texts(a, chat))
    card = next(m for m in messages(a, chat) if m["kind"] == "relogin")
    assert card["meta"]["login"] == "/auth/github/login" and "GitHub" in card["content"]


def test_project_settings_warn_when_the_link_stopped_working(login, gh):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert a.get(f"/api/projects/{pid}/scm/check").json() == {"ok": None}  # not linked
    _github_project(pid)
    assert a.get(f"/api/projects/{pid}/scm/check").json() == {"ok": None, "relogin": True}
    _link_github(a)
    assert a.get(f"/api/projects/{pid}/scm/check").json() == {"ok": True}
    with Session(db.get_engine()) as s:  # the repo was taken out of the app's selection on GitHub
        p = s.get(db.Project, pid)
        p.scm_project = "TestRepo,removed"
        s.add(p)
        s.commit()
    r = a.get(f"/api/projects/{pid}/scm/check").json()
    assert r["ok"] is False and "removed" in r["message"]


def test_refusals_say_what_is_missing(login, gh, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _link_github(a)
    _github_project(pid)
    make_bot(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "scm_api", method="GET", path="repos/koen/TestRepo/issues")})
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert "HTTP 404" in reply and "@koen-gh heeft geen toegang tot koen/TestRepo" in reply and "SSO" in reply


def test_denied_recognises_git_and_api_refusals():
    p = github.GitHubProvider()
    assert p.denied(404) == 404 and p.denied(403) == 403 and p.denied(200) == 0
    assert p.denied(0, "remote: Repository not found.\nfatal: repository 'https://github.com/koen/x.git/'") == 404
    assert p.denied(0, "remote: Permission to koen/x.git denied to pawan-v.\nfatal: ... error: 403") == 403
    assert p.denied(0, "fatal: couldn't find remote ref nope") == 0


def test_a_revoked_token_asks_to_link_again(login, gh, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _link_github(a)
    _github_project(pid)
    uid = a.get("/api/me").json()["id"]
    github_auth._cache[(uid, "github.com")] = ("gh-access-revoked", 9e12)
    make_bot(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "scm_api", method="GET", path="repos/koen/TestRepo/pulls")})
    wait_for(lambda: bot_texts(a, chat))
    assert any(m["kind"] == "relogin" for m in messages(a, chat))
    assert (uid, "github.com") not in github_auth._cache


def test_settings_list_the_accounts_where_the_app_is_installed(login, gh):
    c = login("a@ict.nl")
    assert c.get("/api/scm/github/accounts").status_code == 401  # account not linked yet
    _link_github(c)
    assert c.get("/api/scm/github/accounts").json() == ["Koen", "someone-else"]


def test_long_github_answers_are_read_in_full(login, gh, monkeypatch):
    c = login("a@ict.nl")
    _link_github(c)
    monkeypatch.setattr(github, "RESPONSE_LIMIT", 20)  # a real repo list is far over the limit for bots
    assert c.get("/api/scm/projects", params={"provider": "github", "org": "koen"}).json() == ["other", "TestRepo"]
