"""OAuth for /mcp: discovery, registration, authorize with PKCE and consent, token, refresh rotation, revocation."""
import base64
import hashlib
import html
import re
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from sqlmodel import Session, select

from app import db
from tests.helpers import setup_project

MCP = "http://testserver/mcp"
REDIRECT = "https://grok.com/oauth/callback"


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def register(c, redirect_uris=(REDIRECT,), **extra):
    return c.post("/oauth/register", json={"client_name": "Grok", "redirect_uris": list(redirect_uris), **extra})


def authorize_params(client_id, challenge, redirect=REDIRECT, **extra):
    return {"response_type": "code", "client_id": client_id, "redirect_uri": redirect, "code_challenge": challenge,
            "code_challenge_method": "S256", "state": "st4te", "scope": "read", "resource": MCP, **extra}


def consent(user, params, decision="allow"):
    page = user.get("/oauth/authorize?" + urlencode(params), follow_redirects=False)
    assert page.status_code == 200, page.text
    fields = {k: html.unescape(v) for k, v in re.findall(r'name="([a-z_]+)" value="([^"]*)"', page.text)}
    r = user.post("/oauth/authorize", data={**fields, "decision": decision}, follow_redirects=False)
    assert r.status_code == 302, r.text
    return r.headers["location"]


def query(location):
    return {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}


@pytest.fixture
def flow(login, client):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    reg = register(client).json()
    verifier, challenge = pkce()
    loc = consent(a, authorize_params(reg["client_id"], challenge))
    q = query(loc)
    assert loc.startswith(REDIRECT) and q["state"] == "st4te" and q["iss"] == "http://testserver"
    tok = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": q["code"],
                                            "redirect_uri": REDIRECT, "client_id": reg["client_id"],
                                            "code_verifier": verifier, "resource": MCP})
    assert tok.status_code == 200, tok.text
    return {"a": a, "client": client, "pid": pid, "reg": reg, "verifier": verifier, "code": q["code"],
            "tokens": tok.json()}


def rpc(c, token, method="tools/list", params=None):
    return c.post("/mcp", headers={"Authorization": f"Bearer {token}"},
                  json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def test_discovery(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert r.status_code == 401
    header = r.headers["www-authenticate"]
    meta_url = re.search(r'resource_metadata="([^"]+)"', header).group(1)
    prm = client.get(urlsplit(meta_url).path).json()
    assert prm["resource"] == MCP and prm["authorization_servers"] == ["http://testserver"]
    assert client.get("/.well-known/oauth-protected-resource").json() == prm
    asm = client.get("/.well-known/oauth-authorization-server").json()
    assert asm["issuer"] == "http://testserver" and asm["code_challenge_methods_supported"] == ["S256"]
    assert asm["registration_endpoint"].endswith("/oauth/register") and asm["scopes_supported"] == ["read", "write"]


def test_full_flow_gives_a_working_read_token(flow):
    t = flow["tokens"]
    assert t["token_type"] == "Bearer" and t["expires_in"] == 3600 and t["scope"] == "read"
    assert t["access_token"].startswith("tbo_") and t["refresh_token"].startswith("tbr_")
    names = [x["name"] for x in rpc(flow["client"], t["access_token"]).json()["result"]["tools"]]
    assert "projects_list" in names
    res = rpc(flow["client"], t["access_token"], "tools/call", {"name": "projects_list", "arguments": {}})
    assert [p["project_id"] for p in res.json()["result"]["structuredContent"]["projects"]] == [flow["pid"]]
    with Session(db.get_engine()) as s:
        g = s.exec(select(db.OAuthGrant)).one()
        assert t["access_token"] not in (g.access_hash, g.refresh_hash) and g.last_used_at is not None
        audit = s.exec(select(db.McpAudit).where(db.McpAudit.tool == "projects_list")).one()
        assert audit.oauth_grant_id == g.id and audit.api_key_id is None and audit.outcome == "ok"


def test_code_is_single_use_and_replay_revokes(flow):
    c, reg = flow["client"], flow["reg"]
    again = c.post("/oauth/token", data={"grant_type": "authorization_code", "code": flow["code"],
                                         "redirect_uri": REDIRECT, "client_id": reg["client_id"],
                                         "code_verifier": flow["verifier"]})
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    assert rpc(c, flow["tokens"]["access_token"]).status_code == 401


def test_refresh_rotates_and_reuse_revokes(flow):
    c, reg, t = flow["client"], flow["reg"], flow["tokens"]
    new = c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"],
                                       "client_id": reg["client_id"]}).json()
    assert new["refresh_token"] != t["refresh_token"] and new["access_token"] != t["access_token"]
    assert rpc(c, t["access_token"]).status_code == 401  # the old access token is replaced
    assert rpc(c, new["access_token"]).status_code == 200
    reuse = c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"],
                                         "client_id": reg["client_id"]})
    assert reuse.status_code == 400
    assert rpc(c, new["access_token"]).status_code == 401  # stolen refresh token: the whole grant is gone


def test_expired_access_token(flow):
    with Session(db.get_engine()) as s:
        g = s.exec(select(db.OAuthGrant)).one()
        g.access_expires_at = db.now() - timedelta(seconds=1)
        s.add(g)
        s.commit()
    assert rpc(flow["client"], flow["tokens"]["access_token"]).status_code == 401


def test_revoke_endpoint_and_grant_management(flow):
    c, a, t = flow["client"], flow["a"], flow["tokens"]
    grants = a.get("/api/me/oauth-grants").json()
    assert grants[0]["client"] == "Grok" and grants[0]["redirect_hosts"] == ["grok.com"] \
        and grants[0]["status"] == "active"
    assert c.get("/api/me/oauth-grants", headers={"Authorization": f"Bearer {t['access_token']}"}).status_code == 401
    assert a.delete(f"/api/me/oauth-grants/{grants[0]['id']}").json()["status"] == "revoked"
    assert rpc(c, t["access_token"]).status_code == 401
    assert c.post("/oauth/revoke", data={"token": "tbo_unknown"}).status_code == 200


def test_revoke_by_token(flow):
    c, t = flow["client"], flow["tokens"]
    assert c.post("/oauth/revoke", data={"token": t["refresh_token"]}).status_code == 200
    assert rpc(c, t["access_token"]).status_code == 401


def test_wrong_verifier_redirect_or_resource(login, client):
    (a,), _, _ = setup_project(login, "a@ict.nl")
    reg = register(client, redirect_uris=[REDIRECT, "https://x.ai/cb"]).json()
    verifier, challenge = pkce()
    code = query(consent(a, authorize_params(reg["client_id"], challenge)))["code"]
    base = {"grant_type": "authorization_code", "code": code, "client_id": reg["client_id"]}
    assert client.post("/oauth/token", data={**base, "redirect_uri": REDIRECT, "code_verifier": pkce()[0]}) \
        .json()["error"] == "invalid_grant"
    assert client.post("/oauth/token", data={**base, "redirect_uri": "https://x.ai/cb", "code_verifier": verifier}) \
        .json()["error"] == "invalid_grant"
    assert client.post("/oauth/token", data={**base, "redirect_uri": REDIRECT, "code_verifier": verifier,
                                             "resource": "https://evil.example/mcp"}).json()["error"] == "invalid_target"
    ok = client.post("/oauth/token", data={**base, "redirect_uri": REDIRECT, "code_verifier": verifier})
    assert ok.status_code == 200


def test_authorize_checks(login, client):
    (a,), _, _ = setup_project(login, "a@ict.nl")
    reg = register(client).json()
    _, challenge = pkce()
    # Unknown client or unregistered redirect: an error page here, never a redirect to that address.
    for params in (authorize_params("tbc_nope", challenge),
                   authorize_params(reg["client_id"], challenge, redirect="https://grok.com/other")):
        r = a.get("/oauth/authorize?" + urlencode(params), follow_redirects=False)
        assert r.status_code == 400 and "location" not in r.headers
    # Bad PKCE, resource or scope: back to the (verified) client with an error.
    for extra, error in (({"code_challenge_method": "plain"}, "invalid_request"),
                         ({"resource": "https://evil.example/mcp"}, "invalid_target"),
                         ({"scope": "admin"}, "invalid_scope")):
        r = a.get("/oauth/authorize?" + urlencode(authorize_params(reg["client_id"], challenge, **extra)),
                  follow_redirects=False)
        assert r.status_code == 302 and query(r.headers["location"])["error"] == error
    # Signed out: through the login, and back here afterwards.
    r = client.get("/oauth/authorize?" + urlencode(authorize_params(reg["client_id"], challenge)),
                   follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("/auth/login?next=%2Foauth%2Fauthorize")
    page = a.get("/oauth/authorize?" + urlencode(authorize_params(reg["client_id"], challenge)))
    assert page.headers["x-frame-options"] == "DENY" and "Grok" in page.text and "grok.com" in page.text


def test_deny_and_tampered_consent(login, client):
    (a,), _, _ = setup_project(login, "a@ict.nl")
    reg = register(client).json()
    _, challenge = pkce()
    assert query(consent(a, authorize_params(reg["client_id"], challenge), "deny"))["error"] == "access_denied"
    page = a.get("/oauth/authorize?" + urlencode(authorize_params(reg["client_id"], challenge)))
    fields = {k: html.unescape(v) for k, v in re.findall(r'name="([a-z_]+)" value="([^"]*)"', page.text)}
    fields["code_challenge"] = pkce()[1]  # swapped after consent was shown
    r = a.post("/oauth/authorize", data={**fields, "decision": "allow"}, follow_redirects=False)
    assert r.status_code == 400 and "location" not in r.headers


@pytest.mark.parametrize("uris", [["https://evil.example/cb"], ["http://grok.com/cb"], ["https://grok.com.evil.io/cb"],
                                  ["https://grok.com/cb#frag"], [], ["https://grok.com/cb"] * 6, "https://grok.com"])
def test_register_rejects_bad_redirects(client, uris):
    r = client.post("/oauth/register", json={"client_name": "x", "redirect_uris": uris})
    assert r.status_code == 400 and r.json()["error"] in ("invalid_redirect_uri", "invalid_client_metadata")


def test_register_allowlist(client, monkeypatch):
    assert register(client, redirect_uris=["https://api.x.ai/cb", "http://localhost:6274/oauth/callback"]) \
        .status_code == 201
    assert register(client, token_endpoint_auth_method="client_secret_basic").status_code == 400
    monkeypatch.setenv("TB_OAUTH_REDIRECT_ALLOWLIST", "grok.com")
    assert register(client, redirect_uris=["http://localhost:6274/cb"]).status_code == 400


def test_unapproved_clients_expire(client):
    reg = register(client).json()
    with Session(db.get_engine()) as s:
        c = s.exec(select(db.OAuthClient)).one()
        c.created_at = db.now() - timedelta(hours=25)
        s.add(c)
        s.commit()
    r = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": "tbr_x",
                                          "client_id": reg["client_id"]})
    assert r.status_code == 401 and r.json()["error"] == "invalid_client"
    register(client)  # cleans up the stale one
    with Session(db.get_engine()) as s:
        assert len(s.exec(select(db.OAuthClient)).all()) == 1


def test_register_is_rate_limited(client):
    codes = [register(client).status_code for _ in range(11)]
    assert codes[:10] == [201] * 10 and codes[10] == 429


def test_api_key_still_works(login, client):
    (a,), _, _ = setup_project(login, "a@ict.nl")
    key = a.post("/api/me/api-keys", json={"name": "k"}).json()["key"]
    assert rpc(client, key).status_code == 200


def test_write_scope_posts_as_the_person_with_the_client_label(login, client):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    reg = register(client).json()
    verifier, challenge = pkce()
    page = a.get("/oauth/authorize?" + urlencode(authorize_params(reg["client_id"], challenge, scope="read write")))
    assert "Berichten plaatsen" in page.text
    code = query(consent(a, authorize_params(reg["client_id"], challenge, scope="read write")))["code"]
    tok = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                                            "client_id": reg["client_id"], "code_verifier": verifier}).json()
    assert tok["scope"] == "write"
    names = [t["name"] for t in rpc(client, tok["access_token"]).json()["result"]["tools"]]
    assert "chat_post" in names and "projects_list" in names
    res = rpc(client, tok["access_token"], "tools/call", {"name": "chat_post", "arguments": {
        "project_id": pid, "chat_id": chat, "content": "Hallo vanuit de auto"}}).json()["result"]
    assert not res["isError"], res
    msgs = a.get(f"/api/chats/{chat}/messages").json()
    assert msgs[-1]["content"] == "Hallo vanuit de auto" and msgs[-1]["author"]["id"] == a.get("/api/me").json()["id"]
    assert msgs[-1]["meta"]["via"]["client"] == "Grok" and msgs[-1]["meta"]["via"]["credential"] == "oauth"


def test_read_grant_can_not_post(flow):
    c, t = flow["client"], flow["tokens"]
    assert "chat_post" not in [x["name"] for x in rpc(c, t["access_token"]).json()["result"]["tools"]]
    res = rpc(c, t["access_token"], "tools/call", {"name": "chat_post", "arguments": {
        "project_id": flow["pid"], "chat_id": 1, "content": "x"}}).json()["result"]
    assert res["isError"] and "scope read" in res["content"][0]["text"]
