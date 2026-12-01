import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlmodel import select

from app import auth, config, db, fleet, gateway, gateway_tokens, identities


@pytest.fixture
def signing(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    monkeypatch.setenv("TB_SECRET_TEAMBOTS_GATEWAY_SIGNING_KEY", pem)
    return key


@pytest.fixture
def gateway_client(tmp_path, monkeypatch, signing):
    registry = tmp_path / "fleet.yaml"
    registry.write_text(json.dumps({"instances": [
        {"org": org, "url": f"https://{org}.example", "instance_id": org, "owner": "ops@example.com",
         "idp": {"issuer": "https://id.example", "client_id": "gateway", "client_secret": "org-client-secret"}}
        for org in ("alpha", "beta")]}))
    monkeypatch.setenv("TEAMBOTS_MODE", "gateway")
    monkeypatch.setenv("TB_FLEET_FILE", str(registry))
    from app.main import create_app
    with TestClient(create_app()) as c:
        c.post("/auth/dev-login", json={"email": "gateway@example.com"})
        uid = c.get("/api/me").json()["id"]
        with db.Session(db.get_engine()) as s:
            for org in ("alpha", "beta"):
                s.add(db.LinkedAccount(user_id=uid, org=org, issuer="https://id.example",
                                       subject=f"{org}-account", email=f"person@{org}.example"))
            s.commit()
        yield c


def test_gateway_assertion_uses_linked_subject_not_primary_account(gateway_client, monkeypatch):
    seen = []

    def upstream(request):
        claims = jwt.decode(request.headers["authorization"][7:], gateway_tokens.signing_key().public_key(),
                            algorithms=["RS256"], audience=request.url.host.split(".")[0], issuer=config.PUBLIC_URL)
        seen.append((request, claims))
        return httpx.Response(200, json=[{"id": 1, "name": "Same number", "description": "", "role": "member", "unread": 0}])

    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(upstream))
    rows = gateway_client.get("/api/projects").json()
    assert {r["id"] for r in rows} == {"alpha:1", "beta:1"}
    assert {claims["sub"] for _, claims in seen} == {"alpha-account", "beta-account"}
    assert all(claims["exp"] - claims["iat"] == 60 and "email" not in claims for _, claims in seen)
    assert all("cookie" not in r.headers for r, _ in seen)


def test_proxy_keeps_instances_separate_and_strips_credentials(gateway_client, monkeypatch):
    seen = []

    def upstream(r):
        seen.append(r)
        if r.url.path == "/api/me":
            return httpx.Response(200, json={"id": 19, "name": "Remote", "email": "remote@example.com", "is_admin": False})
        if r.url.path == "/api/projects/1":
            return httpx.Response(200, json={"id": 1, "chats": [{"id": 2, "project_id": 1}]})
        return httpx.Response(201, json={"project_id": 1, "body": json.loads(r.content)})

    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(upstream))
    r = gateway_client.get("/api/projects/beta:1", headers={"X-Forwarded-Host": "evil.example"})
    assert r.status_code == 200 and r.json()["id"] == "beta:1"
    assert r.json()["chats"][0]["project_id"] == "beta:1" and r.json()["instance_user"]["id"] == 19
    assert seen[0].url.host == "beta.example" and seen[0].url.path == "/api/projects/1"
    assert "cookie" not in seen[0].headers and "x-forwarded-host" not in seen[0].headers
    r = gateway_client.post("/f/alpha/api/chats/2/messages", json={"content": "hello"})
    assert r.status_code == 201 and r.json()["body"] == {"content": "hello"}
    assert r.json()["project_id"] == "alpha:1"
    assert gateway_client.get("/api/projects/1").status_code == 400
    assert gateway_client.get("/f/unknown/api/projects").status_code == 404
    assert gateway_client.get("/f/alpha/auth/dev-login").status_code == 404


def test_unlink_revokes_proxy_access_without_deleting_remote_data(gateway_client):
    assert gateway_client.delete("/api/fleet/alpha").status_code == 200
    assert gateway_client.get("/api/projects/alpha:1").status_code == 403
    assert gateway_client.get("/api/fleet").json()[0]["linked"] is False
    with db.Session(db.get_engine()) as s:
        assert len(s.exec(select(db.LinkedAccount)).all()) == 1


def test_shared_item_links_return_to_gateway_after_login(gateway_client, monkeypatch):
    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(
        lambda r: httpx.Response(307, headers={"location": "/?project=1&chat=2&focus_action=q-1"})))
    path = "/f/alpha/projects/1/actions/q-1"
    r = gateway_client.get(path, follow_redirects=False)
    assert r.headers["location"] == "/?project=alpha:1&chat=2&focus_action=q-1"
    gateway_client.post("/auth/logout")
    r = gateway_client.get(path, follow_redirects=False)
    from urllib.parse import parse_qs, urlsplit
    assert r.status_code == 302 and parse_qs(urlsplit(r.headers["location"]).query)["fleet_item"] == [path]


def test_changed_provider_requires_relink_for_creation_and_shared_items(gateway_client):
    with db.Session(db.get_engine()) as s:
        account = s.exec(select(db.LinkedAccount).where(db.LinkedAccount.org == "alpha")).one()
        account.issuer = "https://previous.example"
        s.add(account)
        s.commit()
    assert gateway_client.post("/api/projects", json={"org": "alpha", "name": "New"}).status_code == 403
    assert gateway_client.get("/f/alpha/projects/1/actions/q-1").status_code == 403


def test_unreachable_instance_does_not_break_other_projects(gateway_client, monkeypatch):
    state = {"unavailable": False, "denied": False}

    def upstream(r):
        if r.url.host == "alpha.example" and state["unavailable"]:
            raise httpx.ConnectError("offline")
        if r.url.host == "alpha.example" and state["denied"]:
            return httpx.Response(403)
        return httpx.Response(200, json=[{"id": 1, "name": "P", "description": "", "role": "member", "unread": 0}])

    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(upstream))
    assert len(gateway_client.get("/api/projects").json()) == 2
    state["unavailable"] = True
    rows = gateway_client.get("/api/projects").json()
    assert rows[0]["id"] == "alpha:1" and rows[0]["reachable"] is False and rows[1]["reachable"] is True
    state.update(unavailable=False, denied=True)
    assert [r["id"] for r in gateway_client.get("/api/projects").json()] == ["beta:1"]


def test_aggregation_qualifies_links_and_reports_failure(gateway_client, monkeypatch):
    def upstream(r):
        if r.url.host == "beta.example":
            return httpx.Response(503)
        return httpx.Response(200, json={"generated_at": "now", "questions": [
            {"id": "q-1", "project_id": 1, "url": "/projects/1/actions/q-1"}], "approvals": []})

    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(upstream))
    r = gateway_client.get("/api/v1/me/open-items").json()
    assert r["questions"][0]["project_id"] == "alpha:1"
    assert r["questions"][0]["url"] == "/f/alpha/projects/1/actions/q-1"
    assert r["errors"][0]["org"] == "beta"


def test_joint_project_status_counts_actions_and_busy_bots(gateway_client, monkeypatch):
    def upstream(r):
        if r.url.path == "/api/projects":
            return httpx.Response(200, json=[{"id": 1, "name": "P", "description": "", "role": "member",
                                             "unread": 0, "last_used_at": "2026-11-30T12:00:00Z"}])
        return httpx.Response(200, json={"open_actions": [{"type": "bot_task"}, {"type": "question"}],
                                        "pending_approvals": [{"id": "apr-1"}]})

    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(upstream))
    rows = gateway_client.get("/api/fleet/status").json()["projects"]
    assert {p["id"] for p in rows} == {"alpha:1", "beta:1"}
    assert all(p["open_actions"] == 2 and p["busy_bots"] == 1 and p["pending_approvals"] == 1 for p in rows)


def test_proxy_streams_events_and_files(gateway_client, monkeypatch):
    class Chunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"type":"message","chat_id":2}\n\n'
            yield b": ping\n\n"

    def upstream(r):
        if r.url.path.endswith("/events"):
            return httpx.Response(200, headers={"content-type": "text/event-stream", "set-cookie": "evil=x"},
                                  stream=Chunks())
        return httpx.Response(206, content=b"\x00\x01file", headers={
            "content-type": "application/octet-stream", "content-range": "bytes 0-5/6"})

    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(upstream))
    r = gateway_client.get("/api/projects/alpha:1/events")
    assert r.text.endswith(": ping\n\n") and "set-cookie" not in r.headers
    r = gateway_client.get("/api/projects/beta:1/files/file")
    assert r.status_code == 206 and r.content == b"\x00\x01file" and r.headers["content-range"] == "bytes 0-5/6"


def test_new_project_is_created_only_in_selected_org(gateway_client, monkeypatch):
    seen = []

    def upstream(r):
        seen.append(r)
        return httpx.Response(200, json={"id": 7, "name": json.loads(r.content)["name"]})

    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(upstream))
    r = gateway_client.post("/api/projects", json={"org": "beta", "name": "New"})
    assert r.json()["id"] == "beta:7" and seen[0].url.host == "beta.example"


def test_websocket_relays_binary_and_closes_upstream(gateway_client, monkeypatch):
    import websockets
    from queue import Queue
    received = Queue()
    closed = []

    class Upstream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            import asyncio
            while received.empty():
                await asyncio.sleep(.001)
            data = received.get()
            return data

        async def send(self, data):
            received.put(data)

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def connect(url, **kwargs):
        assert url == "wss://alpha.example/api/projects/1/screen/ws"
        assert kwargs["origin"] == "https://alpha.example"
        assert kwargs["additional_headers"]["Authorization"].startswith("Bearer ")
        try:
            yield Upstream()
        finally:
            closed.append(True)

    monkeypatch.setattr(websockets, "connect", connect)
    with gateway_client.websocket_connect("/api/projects/alpha:1/screen/ws",
                                         headers={"origin": config.PUBLIC_URL}) as ws:
        ws.send_bytes(b"\x00vnc")
        assert ws.receive_bytes() == b"\x00vnc"
    assert closed
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with gateway_client.websocket_connect("/api/projects/alpha:1/screen/ws",
                                             headers={"origin": "https://evil.example"}):
            pass


def test_gateway_has_no_local_project_workers_or_admin(gateway_client):
    assert gateway_client.get("/api/config").json()["gateway"] is True
    assert gateway_client.get("/api/admin/projects").status_code == 404
    with db.Session(db.get_engine()) as s:
        assert s.exec(select(db.Project)).all() == []


def test_gateway_entra_login_does_not_request_or_store_devops_tokens(gateway_client, monkeypatch):
    from tests.test_auth import FakeMsal
    requested = []

    class LoginMsal(FakeMsal):
        def initiate_auth_code_flow(self, scopes, redirect_uri):
            requested.extend(scopes)
            return super().initiate_auth_code_flow(scopes, redirect_uri)

    monkeypatch.setattr(auth, "_msal", lambda: LoginMsal())
    assert gateway_client.get("/auth/azure-devops/link").status_code == 404
    gateway_client.get("/auth/login", follow_redirects=False)
    gateway_client.get("/auth/callback?state=s1&code=c", follow_redirects=False)
    assert requested == ["email"]
    with db.Session(db.get_engine()) as s:
        assert s.exec(select(db.UserToken)).all() == []


def test_link_flow_is_bound_to_signed_in_user_and_rejects_bad_state(gateway_client, monkeypatch):
    from app import oidc
    captured = {}

    def start(provider, callback, flow):
        captured.update(flow)
        from fastapi.responses import RedirectResponse
        return RedirectResponse("https://id.example/authorize", status_code=302)

    monkeypatch.setattr(oidc, "start", start)
    assert gateway_client.get("/auth/fleet/alpha", follow_redirects=False).status_code == 302
    assert captured["key"] == "fleet:alpha" and captured["user"] == gateway_client.get("/api/me").json()["id"]
    r = gateway_client.get("/auth/fleet/alpha/callback?state=forged&code=c", follow_redirects=False)
    assert "fleet_error=" in r.headers["location"]


def test_link_callback_saves_only_validated_identity(gateway_client, monkeypatch):
    from app import oidc
    uid = gateway_client.get("/api/me").json()["id"]
    monkeypatch.setattr(oidc, "read_flow", lambda *_: {"user": uid})
    monkeypatch.setattr(oidc, "finish", lambda *_, **__: {"sub": "new-verified-account", "email": "new@example.com",
                                                  "name": "New"})
    r = gateway_client.get("/auth/fleet/alpha/callback?state=s&code=c", follow_redirects=False)
    assert r.headers["location"] == "/"
    with db.Session(db.get_engine()) as s:
        row = s.exec(select(db.LinkedAccount).where(db.LinkedAccount.org == "alpha")).one()
        assert row.subject == "new-verified-account" and row.email == "new@example.com"
    monkeypatch.setattr(oidc, "read_flow", lambda *_: {"user": uid + 1})
    r = gateway_client.get("/auth/fleet/alpha/callback?state=s&code=c", follow_redirects=False)
    assert "fleet_error=" in r.headers["location"]


@pytest.mark.parametrize("change", ["disabled", "issuer", "audience", "expired", "future", "long", "unknown", "signature"])
def test_instance_rejects_invalid_assertions(client, monkeypatch, signing, change):
    now = int(time.time())
    with db.Session(db.get_engine()) as s:
        user = auth._upsert_user(s, "local-sub", "https://id.example", "local@example.com", "Local")
        identities.attach(s, user, "https://id.example", "local-sub")
    monkeypatch.setenv("TEAMBOTS_GATEWAY_TRUST", "on")
    monkeypatch.setenv("TB_GATEWAY_ISSUER", "https://gateway.example")
    monkeypatch.setenv("TB_GATEWAY_JWKS_URL", "https://gateway.example/.well-known/jwks.json")
    monkeypatch.setenv("TB_INSTANCE_ID", "alpha")
    monkeypatch.setattr(gateway_tokens, "_trusted_keys", lambda *_: gateway_tokens.jwks())
    claims = {"iss": "https://gateway.example", "sub": "local-sub", "account_issuer": "https://id.example",
              "aud": "alpha", "iat": now, "exp": now + 60}
    if change == "disabled":
        monkeypatch.setenv("TEAMBOTS_GATEWAY_TRUST", "off")
    if change == "issuer":
        claims["iss"] = "https://evil.example"
    if change == "audience":
        claims["aud"] = "beta"
    if change == "expired":
        claims.update(iat=now - 100, exp=now - 40)
    if change == "future":
        claims.update(iat=now + 50, exp=now + 110)
    if change == "long":
        claims["exp"] = now + 3600
    if change == "unknown":
        claims["sub"] = "someone-else"
    if change == "signature":
        signing = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = jwt.encode(claims, signing, algorithm="RS256", headers={"kid": gateway_tokens.jwks()["keys"][0]["kid"]})
    r = client.get("/api/me", headers={"Authorization": "Bearer " + token})
    assert r.status_code in (401, 403), r.text


def test_instance_assertion_retains_local_permissions_and_direct_login(login, monkeypatch, signing):
    c = login("local@example.com")
    uid = c.get("/api/me").json()["id"]
    with db.Session(db.get_engine()) as s:
        user = s.get(db.User, uid)
        identities.attach(s, user, "https://id.example", "local-sub")
    monkeypatch.setenv("TEAMBOTS_GATEWAY_TRUST", "on")
    monkeypatch.setenv("TB_GATEWAY_ISSUER", config.PUBLIC_URL)
    monkeypatch.setenv("TB_GATEWAY_JWKS_URL", "https://gateway.example/.well-known/jwks.json")
    monkeypatch.setenv("TB_INSTANCE_ID", "alpha")
    monkeypatch.setenv("TB_OIDC_PROVIDERS", json.dumps({
        "org": {"issuer": "https://id.example", "client_id": "client", "client_secret": "secret-reference"}}))
    monkeypatch.setattr(gateway_tokens, "_trusted_keys", lambda *_: gateway_tokens.jwks())
    a = db.LinkedAccount(user_id=999, org="alpha", issuer="https://id.example", subject="local-sub",
                         email="admin@ict.nl")
    token = gateway_tokens.issue(a, "alpha")
    r = c.get("/api/me", headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200 and r.json()["id"] == uid and r.json()["is_admin"] is False
    assert c.get("/api/me").status_code == 200
    assert c.get("/api/projects/999", headers={"Authorization": "Bearer " + token}).status_code == 404


def test_fleet_rejects_non_https_and_duplicate_organizations(tmp_path, monkeypatch):
    path = tmp_path / "fleet.yaml"
    monkeypatch.setenv("TB_FLEET_FILE", str(path))
    row = {"org": "a", "url": "http://localhost", "instance_id": "a", "owner": "owner",
           "idp": {"issuer": "https://id.example", "client_id": "c", "client_secret": "ref"}}
    path.write_text(json.dumps({"instances": [row]}))
    with pytest.raises(ValueError):
        fleet.load()
    row["url"] = "https://a.example"
    path.write_text(json.dumps({"instances": [row, row]}))
    with pytest.raises(ValueError, match="uniek"):
        fleet.load()
    path.write_text(json.dumps({"instances": [row, {**row, "org": "b", "instance_id": "b"}]}))
    with pytest.raises(ValueError, match="uniek"):
        fleet.load()
    path.write_text("instances: []\ninstances: []\n")
    with pytest.raises(ValueError, match="unieke"):
        fleet.load()
