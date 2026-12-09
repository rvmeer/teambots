import asyncio
import json
import time
import uuid
from types import SimpleNamespace

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import agent, auth, db, federation, gateway, gateway_tokens, identities, tools
from tests.test_gateway import signing  # noqa: F401


@pytest.fixture
def home(tmp_path, monkeypatch, signing):
    registry = tmp_path / "fleet.yaml"
    registry.write_text(json.dumps({"instances": [{
        "org": "peer", "url": "https://peer.example", "instance_id": "peer", "owner": "ops@example.com",
        "idp": {"issuer": "https://id.example", "client_id": "home", "client_secret": "ref"}}]}))
    monkeypatch.setenv("TB_GATEWAY", "on")
    monkeypatch.setenv("TB_FLEET_FILE", str(registry))
    from app.main import create_app
    with TestClient(create_app()) as c:
        c.post("/auth/dev-login", json={"email": "home@example.com"})
        uid = c.get("/api/me").json()["id"]
        with Session(db.get_engine()) as s:
            s.add(db.LinkedAccount(user_id=uid, org="peer", issuer="https://id.example",
                                   subject="peer-user", email="peer@example.com"))
            s.commit()
        yield c


def test_home_keeps_local_projects_and_workers_beside_remote_projects(home, monkeypatch):
    def upstream(request):
        assert request.url.host == "peer.example"
        if request.url.path == "/api/projects":
            return httpx.Response(200, json=[{"id": 1, "name": "Remote", "description": "", "role": "member", "unread": 0}])
        if request.url.path == "/api/me":
            return httpx.Response(200, json={"id": 999, "email": "remote@example.com"})
        return httpx.Response(200, json={"id": 1, "name": "Remote", "chats": [{"id": 1}]})
    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(upstream))
    local = home.post("/api/projects", json={"name": "Local"}).json()
    assert local["id"] == 1
    assert home.get("/api/config").json()["home"] is True
    assert home.get("/api/config").json()["federation_access"] is True
    assert hasattr(home.app.state, "loop")  # normal instance lifespan, not a workerless gateway
    assert [r["id"] for r in home.get("/api/projects").json()] == [1]
    assert [r["id"] for r in home.get("/api/fleet/projects").json()] == [1, "peer:1"]
    assert home.get("/api/projects/1").json()["name"] == "Local"
    assert home.get("/f/peer/api/projects/1").json()["instance_user"]["id"] == 999
    assert home.get("/.well-known/jwks.json").status_code == 200
    assert home.get("/api/fleet/projects", headers={"Authorization": "Bearer x"}).status_code == 403
    assert home.get("/f/peer/api/projects/1", headers={"Authorization": "Bearer x"}).status_code == 403


def test_home_aggregates_local_status_and_open_items(home, monkeypatch):
    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(lambda r: httpx.Response(
        200, json=[] if r.url.path == "/api/projects" else {"questions": []})))
    pid = home.post("/api/projects", json={"name": "Local"}).json()["id"]
    assert home.get("/api/fleet/status").json()["projects"][0]["id"] == pid
    assert home.get("/api/fleet/me/open-items").status_code == 200


@pytest.fixture
def receiver(client, monkeypatch, signing):
    client.post("/auth/dev-login", json={"email": "person@example.com"})
    uid = client.get("/api/me").json()["id"]
    project = client.post("/api/projects", json={"name": "Target"}).json()
    monkeypatch.setenv("TB_TRUSTED_GATEWAYS", json.dumps([
        {"issuer": f"https://{name}.example", "jwks_url": f"https://{name}.example/.well-known/jwks.json"}
        for name in ("home", "other")]))
    monkeypatch.setenv("TB_INSTANCE_ID", "target")
    monkeypatch.setenv("TB_OIDC_PROVIDERS", json.dumps({
        "org": {"issuer": "https://id.example", "client_id": "client", "client_secret": "ref"}}))
    monkeypatch.setattr(gateway_tokens, "_trusted_keys", lambda *_: gateway_tokens.jwks())
    with Session(db.get_engine()) as s:
        identities.attach(s, s.get(db.User, uid), "https://id.example", "person-sub")

    def token(action=None, *, body=None, **changes):
        now = int(time.time())
        claims = {"iss": "https://home.example", "aud": "target", "sub": "person-sub",
                  "account_issuer": "https://id.example", "iat": now, "exp": now + 60}
        if action:
            claims.update(purpose="remote_chat", action=action, project_id=project["id"],
                          chat_id=project["chats"][0]["id"], operation_id=str(uuid.uuid4()), source_bot="Source")
            claims["body_hash"] = federation.action_digest(federation.ChatAction(**body)) if body else ""
        claims.update(changes)
        return {"Authorization": "Bearer " + jwt.encode(
            claims, signing, algorithm="RS256", headers={"kid": gateway_tokens.jwks()["keys"][0]["kid"]})}
    return client, project, token


def grant(c, issuer="https://home.example", enabled=True):
    assert c.put("/api/federation/access", json={"issuer": issuer, "enabled": enabled}).status_code == 200


def test_trust_is_per_issuer_and_user_can_revoke_without_changing_direct_login(receiver):
    c, _, token = receiver
    assert c.get("/api/me", headers=token()).status_code == 403
    grant(c)
    assert c.get("/api/me", headers=token()).status_code == 200
    assert c.get("/api/me", headers=token(iss="https://other.example")).status_code == 403
    assert c.get("/api/me", headers=token(iss="https://evil.example")).status_code == 401
    assert c.get("/api/me", headers=token(aud="different-instance")).status_code == 401
    assert c.get("/api/me", headers=token(aud=["target", "different-instance"])).status_code == 401
    assert c.put("/api/federation/access", headers=token(), json={
        "issuer": "https://other.example", "enabled": True}).status_code == 403
    grant(c, enabled=False)
    assert c.get("/api/me", headers=token()).status_code == 403
    assert c.get("/api/me").status_code == 200


def test_remote_post_starts_target_bot_as_local_person_with_attribution_and_replay_guard(receiver, monkeypatch):
    c, p, token = receiver
    grant(c)
    monkeypatch.setattr(agent, "_schedule", lambda *_: None)
    bot = c.post(f"/api/projects/{p['id']}/bots", json={"name": "Helper", "model": "gpt-4o"}).json()
    body = {"action": "remote_post_chat", "project_id": p["id"], "chat_id": p["chats"][0]["id"],
            "text": "@helper kijk even"}
    headers = token(body["action"], body=body)
    response = c.post("/api/federation/chat", json=body, headers=headers)
    assert response.status_code == 200 and "1 botbeurt" in response.json()["result"]
    assert c.post("/api/federation/chat", json=body, headers=headers).status_code == 409
    uid = c.get("/api/me").json()["id"]
    with Session(db.get_engine()) as s:
        turn = s.exec(select(db.Turn)).one()
        assert turn.bot_id == bot["id"] and turn.requested_by == uid
        message = s.get(db.Message, turn.trigger_message_id)
        assert message.author_user_id == uid and message.meta["source_bot"] == "Source"
        audit = s.exec(select(db.FederationAudit)).one()
        assert audit.direction == "in" and audit.outcome == "ok"
    assert c.get("/api/me", headers=headers).status_code == 403
    assert c.get(f"/api/chats/{body['chat_id']}/messages", headers=headers).status_code == 403
    assert c.post("/api/federation/chat", json={**body, "chat_id": 999}, headers=headers).status_code == 403
    assert c.post("/api/federation/chat", json={**body, "text": "Ander bericht"}, headers=headers).status_code == 403


def test_remote_read_only_text_and_denies_another_project(receiver):
    c, p, token = receiver
    grant(c)
    cid = p["chats"][0]["id"]
    c.post(f"/api/chats/{cid}/messages", json={"content": "Leesbaar besluit"})
    with Session(db.get_engine()) as s:
        s.add(db.Message(chat_id=cid, kind="step", content="secret tool output"))
        outsider = db.Project(name="Other", owner_id=999)
        s.add(outsider)
        s.commit()
        outsider_id = outsider.id
    body = {"action": "remote_read_chat", "project_id": p["id"], "chat_id": cid}
    r = c.post("/api/federation/chat", json=body, headers=token("remote_read_chat", body=body))
    assert r.status_code == 200 and "Leesbaar besluit" in r.json()["result"]
    assert "secret tool output" not in r.text
    body["project_id"] = outsider_id
    r = c.post("/api/federation/chat", json=body, headers=token("remote_read_chat", body=body, project_id=outsider_id))
    assert r.status_code == 404
    assert c.get("/api/federation/audit").json()[0]["outcome"] == "denied:404"
    assert c.post("/api/federation/chat", json=body).status_code == 403


def test_remote_discovery_is_personal_and_tokens_cannot_change_action(receiver):
    c, p, token = receiver
    grant(c)
    body = {"action": "remote_list_projects", "project_id": 0}
    headers = token(body["action"], body=body, project_id=0, chat_id=None)
    r = c.post("/api/federation/chat", json=body, headers=headers)
    assert r.status_code == 200 and json.loads(r.json()["result"])[0]["id"] == p["id"]
    body = {"action": "remote_list_chats", "project_id": p["id"]}
    headers = token(body["action"], body=body, chat_id=None)
    r = c.post("/api/federation/chat", json=body, headers=headers)
    assert r.status_code == 200 and "algemeen" in r.json()["result"]
    assert c.post("/api/federation/chat", json={**body, "action": "remote_post_chat",
                  "chat_id": p["chats"][0]["id"], "text": "niet toegestaan"}, headers=headers).status_code == 403


@pytest.mark.parametrize("value", ['{}', '[{"issuer":"https://home.example"}]',
                                  '[{"issuer":"http://home.example","jwks_url":"https://home.example/keys"}]'])
def test_invalid_trust_configuration_fails_explicitly(monkeypatch, value):
    monkeypatch.setenv("TB_TRUSTED_GATEWAYS", value)
    with pytest.raises(ValueError):
        gateway_tokens.trusted_gateways()


@pytest.mark.parametrize("fails", [False, True])
def test_remote_tools_require_exact_once_approval_even_for_voice_autoapprove_and_disabled_approvals(home, monkeypatch, fails):
    monkeypatch.setattr("app.config.APPROVALS", False)
    uid = home.get("/api/me").json()["id"]
    project = home.post("/api/projects", json={"name": "Local"}).json()
    with Session(db.get_engine()) as s:
        bot = db.Bot(project_id=project["id"], name="Source", handle="source", model="gpt-4o", auto_approve=True)
        s.add(bot)
        s.commit()
        turn = db.Turn(bot_id=bot.id, chat_id=project["chats"][0]["id"], requested_by=uid)
        s.add(turn)
        s.commit()
        ctx = SimpleNamespace(turn=turn, bot=bot, requester=s.get(db.User, uid))
        args = {"org": "peer", "project_id": 7, "chat_id": 8, "text": "Samenvatting"}
        assert tools.needs_approval(s, bot, turn.chat_id, "remote_post_chat", args, uid, voice=True)
        assert not tools.can_always_allow("remote_post_chat", args)
        assert "goedkeuring" in asyncio.run(federation.execute(ctx, "remote_post_chat", args))
        s.add(db.Approval(turn_id=turn.id, tool="remote_post_chat", args=args, status="allow_once", decided_by=uid))
        s.commit()
        seen = []

        def upstream(r):
            claims = jwt.decode(r.headers["authorization"][7:], options={"verify_signature": False})
            assert claims["sub"] == "peer-user" and claims["purpose"] == "remote_chat"
            assert claims["action"] == "remote_post_chat" and claims["chat_id"] == 8
            seen.append(json.loads(r.content))
            if fails:
                raise httpx.ReadTimeout("response lost", request=r)
            return httpx.Response(200, json={"result": "Geplaatst"})
        monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(upstream))
        assert "goedkeuring" in asyncio.run(federation.execute(ctx, "remote_post_chat", {**args, "text": "Anders"}))
        result = asyncio.run(federation.execute(ctx, "remote_post_chat", args))
        assert ("controleer de doelchat/audit" in result) if fails else result == "Geplaatst"
        assert "al gebruikt" in asyncio.run(federation.execute(ctx, "remote_post_chat", args))
        assert len(seen) == 1
        assert s.exec(select(db.FederationAudit)).one().outcome == ("error" if fails else "ok")
