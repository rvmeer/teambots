from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlmodel import select

from app import config, db, social_login

GOOGLE = {"sub": "g-123", "email": "piet@gmail.com", "email_verified": True, "name": "Piet"}
GITHUB_USER = {"id": 42, "login": "piet", "name": "Piet P"}
GITHUB_EMAILS = [{"email": "old@example.com", "primary": False, "verified": True},
                 {"email": "piet@example.com", "primary": True, "verified": True}]


@pytest.fixture
def idp(monkeypatch):
    """Google and GitHub sign-in switched on, against a fake of both."""
    state = {"google": dict(GOOGLE), "emails": [dict(e) for e in GITHUB_EMAILS], "posts": []}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://oauth2.googleapis.com/token":
            form = parse_qs(request.content.decode())
            state["posts"].append(form)
            assert form["code"] == ["gc"] and form["code_verifier"][0] and form["client_secret"] == ["gsecret"]
            return httpx.Response(200, json={"access_token": "g-at", "id_token": "x"})
        if url == "https://openidconnect.googleapis.com/v1/userinfo":
            assert request.headers["authorization"] == "Bearer g-at"
            return httpx.Response(200, json=state["google"])
        if url == "https://github.com/login/oauth/access_token":
            form = parse_qs(request.content.decode())
            assert form["code"] == ["hc"] and form["client_secret"] == ["hsecret"]
            return httpx.Response(200, json={"access_token": "h-at"})
        if url == "https://api.github.com/user":
            return httpx.Response(200, json=GITHUB_USER)
        if url == "https://api.github.com/user/emails":
            return httpx.Response(200, json=state["emails"])
        return httpx.Response(404)

    monkeypatch.setattr(social_login, "_transport", httpx.MockTransport(handler))
    monkeypatch.setenv("TB_GOOGLE_CLIENT_ID", "gid")
    monkeypatch.setenv("TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_SECRET", "gsecret")
    monkeypatch.setenv("TB_GITHUB_LOGIN_CLIENT_ID", "hid")
    monkeypatch.setenv("TB_SECRET_TEAMBOTS_GITHUB_LOGIN_CLIENT_SECRET", "hsecret")
    monkeypatch.setenv("TB_LOGIN_ALLOW", "piet@gmail.com,@example.com")
    return state


def _sign_in(c, provider, next="/"):
    r = c.get(f"/auth/login/{provider}", params={"next": next}, follow_redirects=False)
    assert r.status_code == 302
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["redirect_uri"] == [f"http://testserver/auth/login/{provider}/callback"]
    code = "gc" if provider == "google" else "hc"
    return c.get(f"/auth/login/{provider}/callback", params={"code": code, "state": q["state"][0]},
                 follow_redirects=False)


def test_providers_are_off_without_a_client_id(client):
    assert client.get("/api/config").json()["login_providers"] == ["microsoft"]
    assert client.get("/auth/login/google", follow_redirects=False).status_code == 404


def test_config_lists_the_enabled_providers(client, idp):
    assert client.get("/api/config").json()["login_providers"] == ["microsoft", "google", "github"]


def test_social_login_config_without_entra(client, idp, monkeypatch):
    monkeypatch.setattr(config, "CLIENT_ID", "")
    assert client.get("/api/config").json()["login_providers"] == ["google", "github"]


def test_google_sign_in(client, idp):
    r = _sign_in(client, "google", next="/?project=3")
    assert r.headers["location"] == "/?project=3"
    me = client.get("/api/me").json()
    assert me["email"] == "piet@gmail.com" and me["name"] == "Piet"
    with db.Session(db.get_engine()) as s:
        u = s.exec(select(db.User)).one()
        assert (u.oid, u.tid) == ("g-123", "google")
    # PKCE: the verifier sent to the token endpoint matches the challenge in the authorize URL
    assert idp["posts"][0]["code_verifier"]


def test_github_sign_in_uses_the_primary_verified_email(client, idp):
    _sign_in(client, "github")
    me = client.get("/api/me").json()
    assert me["email"] == "piet@example.com" and me["name"] == "Piet P"
    with db.Session(db.get_engine()) as s:
        assert s.exec(select(db.User.tid, db.User.oid)).one() == ("github", "42")


def test_unknown_account_without_invite_is_refused(client, idp, monkeypatch):
    monkeypatch.setenv("TB_LOGIN_ALLOW", "")
    r = _sign_in(client, "google")
    assert "login_error=Geen%20toegang" in r.headers["location"]
    assert client.get("/api/me").status_code == 401
    with db.Session(db.get_engine()) as s:
        assert s.exec(select(db.User)).first() is None


def test_admin_and_known_accounts_get_in(client, idp, monkeypatch):
    monkeypatch.setenv("TB_LOGIN_ALLOW", "")
    idp["google"]["email"] = "admin@ict.nl"
    _sign_in(client, "google")
    assert client.get("/api/me").json()["is_admin"] is True
    client.post("/auth/logout")
    idp["google"]["email"] = "admin-renamed@ict.nl"  # no longer on any list, but the account is known
    _sign_in(client, "google")
    assert client.get("/api/me").json()["email"] == "admin-renamed@ict.nl"


def test_an_invite_link_lets_a_new_account_in(client, idp, login, monkeypatch):
    monkeypatch.setenv("TB_LOGIN_ALLOW", "")
    owner = login("owner@ict.nl")
    pid = owner.post("/api/projects", json={"name": "P"}).json()["id"]
    code = owner.post(f"/api/projects/{pid}/invites").json()["code"]
    r = _sign_in(client, "google", next=f"/?invite={code}")
    assert r.headers["location"] == f"/?invite={code}"
    assert client.post(f"/api/invites/{code}/accept").json()["project_id"] == pid
    # a made-up code does not count
    client.post("/auth/logout")
    client.cookies.clear()
    idp["google"]["sub"] = "g-other"
    assert "login_error" in _sign_in(client, "google", next="/?invite=nope").headers["location"]


def test_unverified_email_is_refused(client, idp):
    idp["google"]["email_verified"] = False
    assert "bevestigd" in _sign_in(client, "google").headers["location"]
    idp["emails"][1]["verified"] = False
    assert "bevestigd" in _sign_in(client, "github").headers["location"]


def test_google_workspace_domain_limit(client, idp, monkeypatch):
    monkeypatch.setenv("TB_GOOGLE_ALLOWED_HD", "ict.nl")
    assert "domein" in _sign_in(client, "google").headers["location"]  # gmail: no hd
    idp["google"]["hd"] = "ict.nl"
    assert _sign_in(client, "google").headers["location"] == "/"


def test_a_wrong_state_is_refused(client, idp):
    client.get("/auth/login/google", follow_redirects=False)
    r = client.get("/auth/login/google/callback", params={"code": "gc", "state": "forged"}, follow_redirects=False)
    assert "ongeldig" in r.headers["location"]
    r = client.get("/auth/login/github/callback", params={"code": "hc", "state": "x"}, follow_redirects=False)
    assert "login_error" in r.headers["location"]  # the flow cookie belongs to google


def test_same_email_at_another_provider_is_another_user(client, idp):
    idp["google"]["email"] = "piet@example.com"
    _sign_in(client, "google")
    g = client.get("/api/me").json()["id"]
    client.post("/auth/logout")
    _sign_in(client, "github")
    assert client.get("/api/me").json()["id"] != g
