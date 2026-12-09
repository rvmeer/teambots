import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlmodel import select

from app import auth, config, db, identities, oidc


@pytest.fixture
def idp(monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    key.update(kid="idp", use="sig", alg="RS256")
    state = {"nonce": "", "email_verified": True}
    monkeypatch.setenv("TB_OIDC_PROVIDERS", json.dumps({
        "keycloak": {"issuer": "https://id.example", "client_id": "client", "client_secret": "oidc-test",
                     "label": "Mijn organisatie"}}))
    monkeypatch.setenv("TB_SECRET_OIDC_TEST", "client-secret")
    monkeypatch.setenv("TB_LOGIN_ALLOW", "@example.com")

    def handler(request):
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json={"issuer": "https://id.example",
                "authorization_endpoint": "https://id.example/authorize", "token_endpoint": "https://id.example/token",
                "jwks_uri": "https://id.example/keys", "token_endpoint_auth_methods_supported": ["client_secret_post"]})
        if request.url.path == "/keys":
            return httpx.Response(200, json={"keys": [key]})
        assert request.url.path == "/token"
        body = parse_qs(request.content.decode())
        assert body["client_secret"] == ["client-secret"]
        assert body["code_verifier"][0]
        now = int(time.time())
        claims = {"iss": "https://id.example", "sub": "stable-subject", "aud": "client", "iat": now, "exp": now + 60,
                  "email": "person@example.com", "name": "Person", "email_verified": state["email_verified"],
                  "nonce": state["nonce"]}
        claims.update(state.get("claims", {}))
        return httpx.Response(200, json={"id_token": jwt.encode(claims, private, algorithm="RS256", headers={"kid": "idp"})})

    monkeypatch.setattr(oidc, "_transport", httpx.MockTransport(handler))
    return state


def start(c, state, path="/auth/oidc/keycloak"):
    r = c.get(path, follow_redirects=False)
    assert r.status_code == 302, r.text
    params = parse_qs(urlsplit(r.headers["location"]).query)
    assert params["code_challenge_method"] == ["S256"]
    state["nonce"] = params["nonce"][0]
    return params


def test_oidc_sign_in_records_issuer_subject_and_keeps_memberships(client, idp):
    q = start(client, idp)
    assert q["redirect_uri"] == ["http://testserver/auth/oidc/keycloak/callback"]
    r = client.get("/auth/oidc/keycloak/callback", params={"state": q["state"][0], "code": "ok"},
                   follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"
    uid = client.get("/api/me").json()["id"]
    pid = client.post("/api/projects", json={"name": "Existing"}).json()["id"]
    client.post("/auth/logout")
    q = start(client, idp)
    client.get("/auth/oidc/keycloak/callback", params={"state": q["state"][0], "code": "new"}, follow_redirects=False)
    assert client.get("/api/me").json()["id"] == uid
    assert client.get("/api/projects").json()[0]["id"] == pid
    with db.Session(db.get_engine()) as s:
        identity = s.exec(select(db.FederatedIdentity)).one()
        assert identity.issuer == "https://id.example" and identity.subject == "stable-subject"


@pytest.mark.parametrize("change", ["state", "nonce", "issuer", "audience", "expired", "verified",
                                  "invalid-email", "cookie", "admission"])
def test_oidc_rejects_invalid_flow_and_claims(client, idp, monkeypatch, change):
    q = start(client, idp)
    if change == "state":
        q["state"] = ["forged"]
    elif change == "nonce":
        idp["nonce"] = "other"
    elif change == "issuer":
        idp["claims"] = {"iss": "https://evil.example"}
    elif change == "audience":
        idp["claims"] = {"aud": "other"}
    elif change == "expired":
        idp["claims"] = {"exp": int(time.time()) - 10}
    elif change == "verified":
        idp["email_verified"] = False
    elif change == "invalid-email":
        idp["claims"] = {"email": 123}
    elif change == "cookie":
        client.cookies.set(oidc.COOKIE, "forged", domain="testserver.local", path="/")
    else:
        monkeypatch.setenv("TB_LOGIN_ALLOW", "")
    r = client.get("/auth/oidc/keycloak/callback", params={"state": q["state"][0], "code": "ok"},
                   follow_redirects=False)
    assert "login_error=" in r.headers["location"]
    assert client.get("/api/me").status_code == 401
    with db.Session(db.get_engine()) as s:
        assert s.exec(select(db.User)).first() is None


def test_verified_entra_callback_adds_identity_without_changing_user(client, monkeypatch):
    from tests.test_auth import FakeMsal

    class VerifiedMsal(FakeMsal):
        def acquire_token_by_auth_code_flow(self, flow, params):
            result = super().acquire_token_by_auth_code_flow(flow, params)
            result["id_token_claims"].update(iss="https://login.microsoftonline.com/t1/v2.0", sub="pairwise-sub")
            return result

    with db.Session(db.get_engine()) as s:
        user = auth._upsert_user(s, "o1", "t1", "old@example.com", "Existing")
        uid = user.id
        s.add(db.Project(name="Existing", owner_id=uid))
        s.commit()
    monkeypatch.setattr(auth, "_msal", lambda: VerifiedMsal())
    client.get("/auth/login", follow_redirects=False)
    client.get("/auth/callback?state=s1&code=c", follow_redirects=False)
    with db.Session(db.get_engine()) as s:
        assert identities.find(s, "https://login.microsoftonline.com/t1/v2.0", "pairwise-sub").id == uid
        assert len(s.exec(select(db.User)).all()) == 1 and s.exec(select(db.Project)).one().owner_id == uid


def test_generic_oidc_does_not_merge_accounts_by_email(client, idp):
    with db.Session(db.get_engine()) as s:
        other = auth._upsert_user(s, "different", "google", "person@example.com", "Other provider")
        other_id = other.id
    q = start(client, idp)
    client.get("/auth/oidc/keycloak/callback", params={"state": q["state"][0], "code": "c"}, follow_redirects=False)
    assert client.get("/api/me").json()["id"] != other_id


def test_fleet_identity_does_not_require_email_that_it_cannot_authorize(client, idp):
    q = start(client, idp)
    idp["claims"] = {"email": None, "email_verified": False}
    from fastapi import Request
    request = Request({"type": "http", "method": "GET", "path": "/callback",
                       "query_string": b"code=ok", "headers": []})
    claims = oidc.finish(oidc.providers()["keycloak"], q["redirect_uri"][0], request,
                         {"nonce": idp["nonce"], "verifier": "pkce"},
                         require_verified_email=False)
    assert claims["sub"] == "stable-subject" and claims["email"] == ""


def test_link_devops_retains_primary_identity_and_its_projects(login, monkeypatch):
    from tests.test_auth import FakeMsal
    c = login("person@example.com")
    uid = c.get("/api/me").json()["id"]
    pid = c.post("/api/projects", json={"name": "Primary account project"}).json()["id"]
    monkeypatch.setattr(auth, "_msal", lambda: FakeMsal())
    c.get("/auth/azure-devops/link", follow_redirects=False)
    c.get("/auth/callback?state=s1&code=c", follow_redirects=False)
    assert c.get("/api/me").json()["id"] == uid
    assert c.get("/api/projects").json()[0]["id"] == pid
    with db.Session(db.get_engine()) as s:
        assert s.exec(select(db.UserToken)).one().user_id == uid
        assert len(s.exec(select(db.User)).all()) == 1


def test_devops_link_callback_rejects_changed_login(client, monkeypatch):
    from tests.test_auth import FakeMsal
    client.post("/auth/dev-login", json={"email": "first@example.com"})
    monkeypatch.setattr(auth, "_msal", lambda: FakeMsal())
    client.get("/auth/azure-devops/link", follow_redirects=False)
    client.post("/auth/dev-login", json={"email": "second@example.com"})
    r = client.get("/auth/callback?state=s1&code=c", follow_redirects=False)
    assert "login_error=" in r.headers["location"]
    with db.Session(db.get_engine()) as s:
        assert s.exec(select(db.UserToken)).all() == []


def test_private_generic_login_rechecks_known_account_admission(client, idp, monkeypatch):
    monkeypatch.setenv("TEAMBOTS_PROFILE", "private")
    monkeypatch.setenv("TB_PRIVATE_OWNER", "owner@example.com")
    with db.Session(db.get_engine()) as s:
        user = auth._upsert_user(s, "stable-subject", "https://id.example", "person@example.com", "Former member")
        identities.attach(s, user, "https://id.example", "stable-subject")
    q = start(client, idp)
    r = client.get("/auth/oidc/keycloak/callback", params={"state": q["state"][0], "code": "c"},
                   follow_redirects=False)
    assert "login_error=" in r.headers["location"]
    assert client.get("/api/me").status_code == 401


def test_private_entra_login_does_not_bypass_invitation(client, monkeypatch):
    from tests.test_auth import FakeMsal
    monkeypatch.setenv("TEAMBOTS_PROFILE", "private")
    monkeypatch.setenv("TB_PRIVATE_OWNER", "owner@example.com")
    monkeypatch.setenv("TB_LOGIN_ALLOW", "*")
    monkeypatch.setattr(auth, "_msal", lambda: FakeMsal())
    client.get("/auth/login", follow_redirects=False)
    r = client.get("/auth/callback?state=s1&code=c", follow_redirects=False)
    assert "login_error=" in r.headers["location"]
    with db.Session(db.get_engine()) as s:
        assert s.exec(select(db.User)).first() is None


def test_github_fleet_identity_uses_verified_primary_email(client, monkeypatch):
    monkeypatch.setenv("TB_SECRET_GH_OIDC_TEST", "secret")
    p = oidc.Provider("https://github.com", "client", "gh-oidc-test", type="github")
    verified = [True]

    def handler(request):
        if request.url.path.endswith("/access_token"):
            return httpx.Response(200, json={"access_token": "gh-access"})
        if request.url.path == "/user":
            return httpx.Response(200, json={"id": 42, "login": "person"})
        return httpx.Response(200, json=[{"primary": True, "verified": verified[0], "email": "person@example.com"}])

    monkeypatch.setattr(oidc, "_transport", httpx.MockTransport(handler))
    from starlette.requests import Request
    req = Request({"type": "http", "query_string": b"code=c", "headers": []})
    identity = oidc.finish(p, "https://gateway.example/callback", req, {"verifier": "pkce"})
    assert identity["sub"] == "42" and identity["email"] == "person@example.com"
    verified[0] = False
    with pytest.raises(ValueError, match="bevestigd"):
        oidc.finish(p, "https://gateway.example/callback", req, {"verifier": "pkce"})


@pytest.fixture
def msa(monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    key.update(kid="msa", use="sig", alg="RS256")
    state = {"nonce": "", "tid": oidc.MS_CONSUMER_TID}
    monkeypatch.setenv("TB_OIDC_PROVIDERS", json.dumps({
        "outlook": {"issuer": oidc.MS_CONSUMER, "client_id": "client", "client_secret": "oidc-test",
                    "type": "microsoft-consumer"}}))
    monkeypatch.setenv("TB_SECRET_OIDC_TEST", "client-secret")
    monkeypatch.setenv("TB_LOGIN_ALLOW", "@outlook.com")

    def handler(request):
        if request.url.path.endswith("/keys"):
            return httpx.Response(200, json={"keys": [key]})
        assert request.url.path.endswith("/consumers/oauth2/v2.0/token")
        now = int(time.time())
        claims = {"iss": oidc.MS_CONSUMER, "sub": "pairwise", "aud": "client", "iat": now, "exp": now + 60,
                  "email": "me@outlook.com", "tid": state["tid"], "nonce": state["nonce"]}
        return httpx.Response(200, json={"id_token": jwt.encode(claims, private, algorithm="RS256", headers={"kid": "msa"})})

    monkeypatch.setattr(oidc, "_transport", httpx.MockTransport(handler))
    return state


@pytest.mark.parametrize("tid,ok", [(oidc.MS_CONSUMER_TID, True), ("other-tenant", False)])
def test_microsoft_consumer_login_needs_consumer_tenant(client, msa, tid, ok):
    msa["tid"] = tid
    q = start(client, msa, "/auth/oidc/outlook")
    assert q["scope"] == ["openid email profile"]
    r = client.get("/auth/oidc/outlook/callback", params={"state": q["state"][0], "code": "ok"},
                   follow_redirects=False)
    assert ("login_error=" not in r.headers["location"]) is ok
    assert (client.get("/api/me").status_code == 200) is ok
