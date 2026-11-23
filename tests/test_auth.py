import pytest
from sqlmodel import select

from app import auth, db
from app.secrets import decrypt


class FakeMsal:
    def __init__(self, refresh_result=None):
        self.refresh_result = refresh_result or {}
        self.refresh_calls = []

    def initiate_auth_code_flow(self, scopes, redirect_uri):
        self.login_scopes = scopes
        assert redirect_uri == "http://testserver/auth/callback"
        return {"auth_uri": "https://login.example/authorize?state=s1", "state": "s1"}

    redeemed = False

    def acquire_token_by_auth_code_flow(self, flow, params):
        assert flow["state"] == params["state"] == "s1"
        if self.redeemed:  # a code works once
            return {"error": "invalid_grant", "error_description": "AADSTS54005: OAuth2 Authorization code was "
                                                                    "already redeemed"}
        self.redeemed = True
        return {"id_token_claims": {"oid": "o1", "tid": "t1", "preferred_username": "A@ict.nl", "name": "A"},
                "refresh_token": "rt1", "access_token": "at1", "expires_in": 3600}

    def acquire_token_by_refresh_token(self, refresh_token, scopes):
        self.refresh_calls.append(refresh_token)
        self.refresh_scopes = scopes
        return self.refresh_result


def test_me_requires_login(client):
    assert client.get("/api/me").status_code == 401


def test_dev_login_then_me(login):
    c = login("b@ict.nl", "B")
    me = c.get("/api/me").json()
    assert me["email"] == "b@ict.nl" and me["name"] == "B" and me["is_admin"] is False


def test_callback_stores_encrypted_refresh_token(client, monkeypatch):
    monkeypatch.setattr(auth, "_msal", lambda: FakeMsal())
    r = client.get("/auth/login", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"].startswith("https://login.example/")
    r = client.get("/auth/callback?code=c1&state=s1", follow_redirects=False)
    assert r.status_code in (302, 303, 307)
    assert client.get("/api/me").json()["email"] == "a@ict.nl"
    with db.Session(db.get_engine()) as s:
        tok = s.exec(select(db.UserToken)).one()
        assert tok.provider == "azure-devops"
        assert tok.refresh_token_enc != "rt1" and decrypt(tok.refresh_token_enc) == "rt1"
        assert "rt1" not in s.exec(select(db.LoginSession)).one().token_hash


def test_get_devops_token_without_token_raises_relogin(login):
    c = login("c@ict.nl")
    uid = c.get("/api/me").json()["id"]
    with pytest.raises(auth.ReloginRequired):
        auth.get_devops_token(uid)


def test_get_devops_token_refreshes_and_rotates(client, monkeypatch):
    fake = FakeMsal()
    monkeypatch.setattr(auth, "_msal", lambda: fake)
    client.get("/auth/login", follow_redirects=False)
    client.get("/auth/callback?code=c1&state=s1", follow_redirects=False)
    uid = client.get("/api/me").json()["id"]
    fake.refresh_result = {"access_token": "at2", "refresh_token": "rt2", "expires_in": 3600}
    auth._token_cache.clear()  # the callback cached at1; force a refresh
    assert auth.get_devops_token(uid) == "at2"
    with db.Session(db.get_engine()) as s:
        assert decrypt(s.exec(select(db.UserToken)).one().refresh_token_enc) == "rt2"
    fake.refresh_result = {"error": "invalid_grant"}
    auth._token_cache.clear()
    with pytest.raises(auth.ReloginRequired):
        auth.get_devops_token(uid)


def test_logout_invalidates_session(login):
    c = login("d@ict.nl")
    assert c.post("/auth/logout").status_code == 200
    assert c.get("/api/me").status_code == 401


def test_auth_rate_limit(client):
    codes = [client.post("/auth/dev-login", json={"email": f"x{i}@ict.nl"}).status_code for i in range(12)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


def test_openapi_disabled(client):
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/healthz").text.strip('"') == "ok"


DEVOPS = "499b84ac-1321-427f-aa17-267ca6975798"
EXPECTED_DEVOPS_SCOPES = {f"{DEVOPS}/user_impersonation"}


def test_devops_scopes_match_app_registration(client, monkeypatch):
    fake = FakeMsal()
    monkeypatch.setattr(auth, "_msal", lambda: fake)
    client.get("/auth/login", follow_redirects=False)
    assert set(fake.login_scopes) == {"email"} | EXPECTED_DEVOPS_SCOPES
    client.get("/auth/callback?code=c1&state=s1", follow_redirects=False)
    uid = client.get("/api/me").json()["id"]
    auth._token_cache.clear()
    fake.refresh_result = {"access_token": "at2", "expires_in": 3600}
    auth.get_devops_token(uid)
    assert set(fake.refresh_scopes) == EXPECTED_DEVOPS_SCOPES


def _lost_first_response(client, monkeypatch):
    """Sign in, but the browser drops the callback's response: it keeps its flow cookie, gets no session."""
    fake = FakeMsal()
    monkeypatch.setattr(auth, "_msal", lambda: fake)
    client.get("/auth/login?next=/%3Finvite%3Dabc", follow_redirects=False)
    flow = client.cookies.get(auth.FLOW_COOKIE)
    assert client.get("/auth/callback?code=c1&state=s1", follow_redirects=False).status_code == 302
    client.cookies.clear()
    return flow


def test_repeated_callback_from_same_browser_signs_in(client, monkeypatch):
    flow = _lost_first_response(client, monkeypatch)
    client.cookies.set(auth.FLOW_COOKIE, flow)
    r = client.get("/auth/callback?code=c1&state=s1", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/?invite=abc"
    assert client.get("/api/me").json()["email"] == "a@ict.nl"


def test_repeated_callback_without_flow_cookie_is_refused(client, monkeypatch):
    _lost_first_response(client, monkeypatch)
    r = client.get("/auth/callback?code=c1&state=s1", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("/?login_error=")
    assert client.get("/api/me").status_code == 401


def test_failed_sign_in_returns_to_sign_in_screen(client, monkeypatch):
    fake = FakeMsal()
    fake.redeemed = True
    monkeypatch.setattr(auth, "_msal", lambda: fake)
    client.get("/auth/login", follow_redirects=False)
    r = client.get("/auth/callback?code=c9&state=s1", follow_redirects=False)
    assert r.status_code == 302 and "AADSTS54005" in r.headers["location"]
    assert r.headers["location"].startswith("/?login_error=")
    cancelled = client.get("/auth/callback?error=access_denied&error_description=User+cancelled",
                           follow_redirects=False)
    assert cancelled.status_code == 302 and cancelled.headers["location"].startswith("/?login_error=")
