"""OAuth 2.1 for the MCP server, so assistants such as Grok can connect as a person without a pasted key.

TeamBots is the authorization server for /mcp only; who you are still comes from the normal Microsoft (Entra) login.
What the MCP specification (2025-06-18) asks for, and nothing more:

- Discovery: /mcp without a valid token answers 401 with `WWW-Authenticate: Bearer resource_metadata=...`;
  /.well-known/oauth-protected-resource (RFC 9728) names this server, /.well-known/oauth-authorization-server
  (RFC 8414) its endpoints.
- /oauth/register (RFC 7591): a client registers itself. Public clients only (no secret, PKCE instead). Redirect URIs
  must be https on a host in TB_OAUTH_REDIRECT_ALLOWLIST (default grok.com, x.ai) or http on localhost/127.0.0.1 when
  `localhost` is in that list (MCP Inspector). A client that never gets consent is removed after a day.
- /oauth/authorize: authorization code with PKCE S256 only; the redirect URI must equal a registered one exactly;
  `resource` (RFC 8707), when given, must be this server's /mcp. Signed out, it goes through the login first. Then a
  consent page (rendered here, not in app/static) shows the client, where it sends you back, and the scope.
- /oauth/token: code -> access token (1 hour) + refresh token (30 days); a refresh rotates both. A refresh token or
  code used twice revokes the grant (it was stolen or replayed).
- /oauth/revoke (RFC 7009).

Tokens (`tbo_` access, `tbr_` refresh) are stored only as HMAC with the same Key Vault pepper as the API keys. The scope asked for is granted
(`read`, or `write` which includes read and lets the client post messages as the person). A grant then passes the same checks in server.py as an API key: scope per tool,
project membership, rate limit, audit, redaction. People see and revoke their grants at /api/me/oauth-grants.
"""
import base64
import hashlib
import hmac
import html
import os
import re
import secrets
import time
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlmodel import Session, select

from .. import config, db
from ..auth import current_user, signed_in_user
from . import keys

router = APIRouter()

ACCESS_SECONDS = 3600
REFRESH_DAYS = 30
CODE_SECONDS = 600
CONSENT_SECONDS = 600
UNAPPROVED_HOURS = 24
SCOPES = ("read", "write")  # write: post messages (chat_post); includes read
MAX_REDIRECTS = 5
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
PAGE_HEADERS = {**NO_STORE, "X-Frame-Options": "DENY", "Content-Security-Policy":
                "default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https: http://localhost:* "
                "http://127.0.0.1:*; frame-ancestors 'none'", "Referrer-Policy": "no-referrer"}


def issuer() -> str:
    return config.PUBLIC_URL.rstrip("/")


def resource_url() -> str:
    return issuer() + "/mcp"


def resource_metadata_url() -> str:
    return issuer() + "/.well-known/oauth-protected-resource/mcp"


def challenge_header(error: str = "invalid_token") -> str:
    return (f'Bearer realm="teambots-mcp", error="{error}", resource_metadata="{resource_metadata_url()}", '
            f'scope="{" ".join(SCOPES)}"')


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _limit(request: Request, what: str, per_minute: int) -> None:
    from .server import limiter
    if not limiter.allow(f"oauth-{what}:{_ip(request)}", per_minute):
        raise _OAuthError("slow_down" if what == "token" else "too_many_requests", "Te veel verzoeken", 429)


class _OAuthError(Exception):
    def __init__(self, error: str, description: str, status: int = 400):
        self.error, self.description, self.status = error, description, status

    def response(self) -> JSONResponse:
        headers = {**NO_STORE, **({"Retry-After": "60"} if self.status == 429 else {})}
        return JSONResponse({"error": self.error, "error_description": self.description}, status_code=self.status,
                            headers=headers)


def _new(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def _now_naive():
    return db.naive_utc(db.now())


# ---------------------------------------------------------------- discovery

def protected_resource() -> dict:
    return {"resource": resource_url(), "authorization_servers": [issuer()], "scopes_supported": list(SCOPES),
            "bearer_methods_supported": ["header"], "resource_name": "TeamBots"}


@router.get("/.well-known/oauth-protected-resource", include_in_schema=False)
@router.get("/.well-known/oauth-protected-resource/mcp", include_in_schema=False)
def protected_resource_metadata():
    return JSONResponse(protected_resource())


@router.get("/.well-known/oauth-authorization-server", include_in_schema=False)
@router.get("/.well-known/oauth-authorization-server/mcp", include_in_schema=False)
def authorization_server_metadata():
    base = issuer()
    return JSONResponse({
        "issuer": base, "authorization_endpoint": base + "/oauth/authorize", "token_endpoint": base + "/oauth/token",
        "registration_endpoint": base + "/oauth/register", "revocation_endpoint": base + "/oauth/revoke",
        "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"], "scopes_supported": list(SCOPES),
        "authorization_response_iss_parameter_supported": True, "service_documentation": base + "/llms.txt"})


# ---------------------------------------------------------------- registration

def redirect_allowlist() -> list[str]:
    raw = os.environ.get("TB_OAUTH_REDIRECT_ALLOWLIST", "grok.com,x.ai,localhost")
    return [d.strip().lower().lstrip(".") for d in raw.split(",") if d.strip()]


def redirect_allowed(uri: str) -> bool:
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.fragment or parts.username or parts.password or not host or len(uri) > 500:
        return False
    allow = redirect_allowlist()
    if host in ("localhost", "127.0.0.1"):
        return "localhost" in allow and parts.scheme in ("http", "https")
    return parts.scheme == "https" and any(host == d or host.endswith("." + d) for d in allow if d != "localhost")


def _cleanup(session: Session) -> None:
    cutoff = db.now() - timedelta(hours=UNAPPROVED_HOURS)
    for c in session.exec(select(db.OAuthClient).where(db.OAuthClient.approved_at == None,  # noqa: E711
                                                       db.OAuthClient.created_at < cutoff)).all():
        session.delete(c)
    for code in session.exec(select(db.OAuthCode).where(db.OAuthCode.expires_at < db.now() - timedelta(days=1))).all():
        session.delete(code)
    session.commit()


def find_client(session: Session, client_id: str) -> db.OAuthClient | None:
    if not client_id or len(client_id) > 100:
        return None
    c = session.exec(select(db.OAuthClient).where(db.OAuthClient.client_id == client_id)).first()
    if c is None:
        return None
    if c.approved_at is None and db.naive_utc(c.created_at) < _now_naive() - timedelta(hours=UNAPPROVED_HOURS):
        return None
    return c


@router.post("/oauth/register", include_in_schema=False)
async def register(request: Request, session: Session = Depends(db.get_session)):
    try:
        _limit(request, "register", 10)
        if not keys.configured():
            raise _OAuthError("temporarily_unavailable", "OAuth is niet ingericht", 503)
        try:
            body = await request.json()
        except ValueError:
            raise _OAuthError("invalid_client_metadata", "JSON verwacht")
        if not isinstance(body, dict):
            raise _OAuthError("invalid_client_metadata", "JSON-object verwacht")
        uris = body.get("redirect_uris")
        if not isinstance(uris, list) or not uris or len(uris) > MAX_REDIRECTS \
                or not all(isinstance(u, str) for u in uris):
            raise _OAuthError("invalid_redirect_uri", f"redirect_uris: 1 tot {MAX_REDIRECTS} URI's")
        bad = [u for u in uris if not redirect_allowed(u)]
        if bad:
            raise _OAuthError("invalid_redirect_uri", f"redirect-URI niet toegestaan: {bad[0][:200]}")
        for field, allowed in (("grant_types", {"authorization_code", "refresh_token"}), ("response_types", {"code"})):
            value = body.get(field)
            if value is not None and (not isinstance(value, list) or not set(value) <= allowed):
                raise _OAuthError("invalid_client_metadata", f"{field} niet ondersteund")
        method = body.get("token_endpoint_auth_method", "none")
        if method != "none":
            raise _OAuthError("invalid_client_metadata", "alleen publieke clients (token_endpoint_auth_method none)")
        name = re.sub(r"\s+", " ", str(body.get("client_name") or "").strip())[:80] or urlsplit(uris[0]).hostname
        _cleanup(session)
        client = db.OAuthClient(client_id=_new("tbc_"), name=name, redirect_uris=list(dict.fromkeys(uris)),
                                ip=_ip(request))
        session.add(client)
        session.commit()
        session.refresh(client)
    except _OAuthError as e:
        return e.response()
    return JSONResponse({"client_id": client.client_id, "client_id_issued_at": int(time.time()),
                         "client_name": client.name, "redirect_uris": client.redirect_uris,
                         "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                         "token_endpoint_auth_method": "none", "scope": " ".join(SCOPES)},
                        status_code=201, headers=NO_STORE)


# ---------------------------------------------------------------- authorize + consent

def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(f"""<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{html.escape(title)} · TeamBots</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;background:#0c0c0d;color:#ededee;display:grid;place-items:center;
min-height:100vh;margin:0}}main{{max-width:440px;padding:28px;background:#18181b;border-radius:14px}}
p,li{{color:#c9c9ce}}b{{color:#fff}}.row{{display:flex;gap:10px;margin-top:22px}}button{{flex:1;padding:11px;
border-radius:9px;border:1px solid #3a3a40;background:#232327;color:#ededee;font:inherit;cursor:pointer}}
button.ok{{background:#2563eb;border-color:#2563eb;color:#fff}}code{{color:#fff}}</style></head>
<body><main><h1 style="font-size:20px">{html.escape(title)}</h1>{body}</main></body></html>""",
                        status_code=status, headers=PAGE_HEADERS)


def _error_page(text: str, status: int = 400) -> HTMLResponse:
    return _page("Koppelen niet mogelijk", f"<p>{html.escape(text)}</p>", status)


def _redirect_error(redirect_uri: str, state: str | None, error: str, description: str) -> RedirectResponse:
    q = {"error": error, "error_description": description, "iss": issuer()}
    if state:
        q["state"] = state
    sep = "&" if urlsplit(redirect_uri).query else "?"
    return RedirectResponse(redirect_uri + sep + urlencode(q), status_code=302, headers=NO_STORE)


def _consent_mac(user_id: int, fields: dict, ts: str) -> str:
    msg = "|".join([str(user_id), ts] + [f"{k}={fields.get(k, '')}" for k in sorted(fields)])
    return hmac.new(keys._pepper(), ("oauth-consent|" + msg).encode(), hashlib.sha256).hexdigest()


AUTH_FIELDS = ("client_id", "redirect_uri", "code_challenge", "code_challenge_method", "state", "scope", "resource")


def _check_request(session: Session, p: dict):
    """(client, None) when the request is fine; else (None, response). Before the redirect URI is known to belong
    to the client, errors show on a page here: never send someone to an unverified address."""
    client = find_client(session, p.get("client_id", ""))
    if client is None:
        return None, _error_page("Onbekende of verlopen client. Koppel de app opnieuw.")
    redirect_uri = p.get("redirect_uri", "")
    if redirect_uri not in (client.redirect_uris or []):
        return None, _error_page("Deze redirect-URI hoort niet bij de client.")
    state = p.get("state")
    if p.get("response_type", "code") != "code":
        return None, _redirect_error(redirect_uri, state, "unsupported_response_type", "alleen code")
    if p.get("code_challenge_method") != "S256" or not re.fullmatch(r"[A-Za-z0-9\-._~]{43,128}",
                                                                    p.get("code_challenge") or ""):
        return None, _redirect_error(redirect_uri, state, "invalid_request", "PKCE met S256 is verplicht")
    if p.get("resource") and p["resource"].rstrip("/") != resource_url():
        return None, _redirect_error(redirect_uri, state, "invalid_target", "resource moet " + resource_url() + " zijn")
    if not granted_scope(p.get("scope")):
        return None, _redirect_error(redirect_uri, state, "invalid_scope", "scope moet read en/of write zijn")
    return client, None


def granted_scope(requested: str | None) -> str:
    """write when asked for (it includes read), else read; empty when nothing known was asked for. No scope at all
    means read."""
    asked = set((requested or "read").split())
    if not asked & set(SCOPES):
        return ""
    return "write" if "write" in asked else "read"


@router.get("/oauth/authorize", include_in_schema=False)
def authorize(request: Request, session: Session = Depends(db.get_session)):
    if not keys.configured():
        return _error_page("OAuth is niet ingericht op deze server.", 503)
    p = dict(request.query_params)
    if p.get("response_type") != "code":
        p["response_type"] = p.get("response_type") or "missing"
    client, problem = _check_request(session, p)
    if problem is not None:
        return problem
    user = signed_in_user(request, session)
    if user is None:
        nxt = request.url.path + "?" + request.url.query
        return RedirectResponse("/auth/login?" + urlencode({"next": nxt}), status_code=302, headers=NO_STORE)
    fields = {k: p.get(k, "") for k in AUTH_FIELDS}
    ts = str(int(time.time()))
    hidden = "".join(f'<input type="hidden" name="{k}" value="{html.escape(v, quote=True)}">'
                     for k, v in fields.items())
    hidden += f'<input type="hidden" name="ts" value="{ts}"><input type="hidden" name="mac" ' \
              f'value="{_consent_mac(user.id, fields, ts)}">'
    host = urlsplit(fields["redirect_uri"]).hostname or ""
    write = granted_scope(fields["scope"]) == "write"
    can = ("<li><b>Lezen</b>: je projecten, chats, wat er voor je openstaat, bot-taken en pull requests.</li>"
           + ("<li><b>Berichten plaatsen</b> in je chats, op jouw naam (gemarkeerd als via "
              f"{html.escape(client.name)}). Daarmee kan het ook bots een opdracht geven.</li>"
              "<li>Niet goedkeuren, verwijderen of instellingen wijzigen.</li>" if write else
              "<li>Niets plaatsen, goedkeuren of wijzigen.</li>"))
    body = (f"<p><b>{html.escape(client.name)}</b> wil namens jou (<b>{html.escape(user.name or user.email)}</b>) "
            f"TeamBots gebruiken.</p><ul>{can}"
            f"<li>Na toestaan ga je terug naar <code>{html.escape(host)}</code>.</li></ul>"
            "<p>Je kunt de toegang altijd weer intrekken.</p>"
            f'<form method="post" action="/oauth/authorize">{hidden}<div class="row">'
            '<button name="decision" value="deny">Weigeren</button>'
            '<button class="ok" name="decision" value="allow">Toestaan</button></div></form>')
    return _page("Toegang geven aan " + client.name, body)


@router.post("/oauth/authorize", include_in_schema=False)
async def authorize_decision(request: Request, session: Session = Depends(db.get_session)):
    user = signed_in_user(request, session)
    if user is None:
        return _error_page("Je bent niet (meer) ingelogd. Begin opnieuw vanuit de app.", 401)
    form = dict(await request.form())
    p = {k: str(form.get(k, "")) for k in AUTH_FIELDS}
    ts, mac = str(form.get("ts", "")), str(form.get("mac", ""))
    if not ts.isdigit() or time.time() - int(ts) > CONSENT_SECONDS \
            or not hmac.compare_digest(mac, _consent_mac(user.id, p, ts)):
        return _error_page("Deze toestemming is verlopen of ongeldig. Begin opnieuw vanuit de app.")
    client, problem = _check_request(session, p)
    if problem is not None:
        return problem
    if form.get("decision") != "allow":
        return _redirect_error(p["redirect_uri"], p["state"], "access_denied", "geweigerd")
    code = _new("tba_")
    session.add(db.OAuthCode(code_hash=keys.key_hash(code), client_id=client.client_id, user_id=user.id,
                             redirect_uri=p["redirect_uri"], code_challenge=p["code_challenge"],
                             scope=granted_scope(p["scope"]),
                             resource=resource_url(), expires_at=db.now() + timedelta(seconds=CODE_SECONDS)))
    if client.approved_at is None:
        client.approved_at = db.now()
        session.add(client)
    session.commit()
    q = {"code": code, "iss": issuer()}
    if p["state"]:
        q["state"] = p["state"]
    sep = "&" if urlsplit(p["redirect_uri"]).query else "?"
    return RedirectResponse(p["redirect_uri"] + sep + urlencode(q), status_code=302, headers=NO_STORE)


# ---------------------------------------------------------------- token + revoke

def _pkce_ok(verifier: str, challenge: str) -> bool:
    if not re.fullmatch(r"[A-Za-z0-9\-._~]{43,128}", verifier or ""):
        return False
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return hmac.compare_digest(digest, challenge)


def _issue(grant: db.OAuthGrant) -> dict:
    access, refresh = _new("tbo_"), _new("tbr_")
    grant.access_hash, grant.refresh_hash = keys.key_hash(access), keys.key_hash(refresh)
    grant.access_expires_at = db.now() + timedelta(seconds=ACCESS_SECONDS)
    grant.refresh_expires_at = db.now() + timedelta(days=REFRESH_DAYS)
    return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_SECONDS, "refresh_token": refresh,
            "scope": grant.scope}


def _revoke(session: Session, grant: db.OAuthGrant | None) -> None:
    if grant is not None and grant.revoked_at is None:
        grant.revoked_at = db.now()
        session.add(grant)
        session.commit()


@router.post("/oauth/token", include_in_schema=False)
async def token(request: Request, session: Session = Depends(db.get_session)):
    try:
        _limit(request, "token", 30)
        if not keys.configured():
            raise _OAuthError("temporarily_unavailable", "OAuth is niet ingericht", 503)
        if request.headers.get("authorization", "").lower().startswith("basic "):
            raise _OAuthError("invalid_client", "publieke client: geen client secret", 401)
        f = {k: str(v) for k, v in (await request.form()).items()}
        client = find_client(session, f.get("client_id", ""))
        if client is None:
            raise _OAuthError("invalid_client", "onbekende client", 401)
        if f.get("resource") and f["resource"].rstrip("/") != resource_url():
            raise _OAuthError("invalid_target", "resource moet " + resource_url() + " zijn")
        grant_type = f.get("grant_type")
        if grant_type == "authorization_code":
            out = _from_code(session, client, f)
        elif grant_type == "refresh_token":
            out = _from_refresh(session, client, f)
        else:
            raise _OAuthError("unsupported_grant_type", "authorization_code of refresh_token")
    except _OAuthError as e:
        return e.response()
    return JSONResponse(out, headers=NO_STORE)


def _from_code(session: Session, client: db.OAuthClient, f: dict) -> dict:
    code = f.get("code", "")
    row = session.exec(select(db.OAuthCode).where(db.OAuthCode.code_hash == keys.key_hash(code))).first() \
        if code.startswith("tba_") else None
    if row is None or row.client_id != client.client_id:
        raise _OAuthError("invalid_grant", "onbekende code")
    if row.used_at is not None:  # replayed: whatever it gave out is no longer safe
        _revoke(session, session.get(db.OAuthGrant, row.grant_id) if row.grant_id else None)
        raise _OAuthError("invalid_grant", "code is al gebruikt")
    if db.naive_utc(row.expires_at) <= _now_naive():
        raise _OAuthError("invalid_grant", "code is verlopen")
    if f.get("redirect_uri") != row.redirect_uri:
        raise _OAuthError("invalid_grant", "redirect_uri klopt niet")
    if not _pkce_ok(f.get("code_verifier", ""), row.code_challenge):
        raise _OAuthError("invalid_grant", "code_verifier klopt niet")
    grant = db.OAuthGrant(user_id=row.user_id, client_id=client.client_id, scope=row.scope, resource=row.resource,
                          access_hash="", access_expires_at=db.now(), refresh_hash="", refresh_expires_at=db.now())
    out = _issue(grant)
    session.add(grant)
    session.commit()
    session.refresh(grant)
    row.used_at, row.grant_id = db.now(), grant.id
    session.add(row)
    session.commit()
    return out


def _from_refresh(session: Session, client: db.OAuthClient, f: dict) -> dict:
    refresh = f.get("refresh_token", "")
    if not refresh.startswith("tbr_"):
        raise _OAuthError("invalid_grant", "onbekend refresh token")
    h = keys.key_hash(refresh)
    grant = session.exec(select(db.OAuthGrant).where(db.OAuthGrant.refresh_hash == h)).first()
    if grant is None:
        reused = session.exec(select(db.OAuthGrant).where(db.OAuthGrant.previous_refresh_hash == h)).first()
        if reused is not None:  # an old refresh token again: someone else has a copy
            _revoke(session, reused)
        raise _OAuthError("invalid_grant", "onbekend of al gebruikt refresh token")
    if grant.client_id != client.client_id or grant.revoked_at is not None \
            or db.naive_utc(grant.refresh_expires_at) <= _now_naive():
        raise _OAuthError("invalid_grant", "refresh token is ingetrokken of verlopen")
    grant.previous_refresh_hash = h
    out = _issue(grant)
    session.add(grant)
    session.commit()
    return out


@router.post("/oauth/revoke", include_in_schema=False)
async def revoke(request: Request, session: Session = Depends(db.get_session)):
    try:
        _limit(request, "token", 30)
    except _OAuthError as e:
        return e.response()
    f = {k: str(v) for k, v in (await request.form()).items()}
    tok = f.get("token", "")
    if keys.configured() and tok.startswith(("tbo_", "tbr_")):
        h = keys.key_hash(tok)
        column = db.OAuthGrant.access_hash if tok.startswith("tbo_") else db.OAuthGrant.refresh_hash
        grant = session.exec(select(db.OAuthGrant).where(column == h)).first()
        if grant is not None and (not f.get("client_id") or f["client_id"] == grant.client_id):
            _revoke(session, grant)
    return Response(status_code=200, headers=NO_STORE)  # RFC 7009: also for unknown tokens


# ---------------------------------------------------------------- used by server.py

def lookup_access(session: Session, tok: str) -> db.OAuthGrant | None:
    """The active grant for this access token, or None (unknown, expired, revoked, or meant for another resource)."""
    if not tok.startswith("tbo_") or len(tok) > 200:
        return None
    grant = session.exec(select(db.OAuthGrant).where(db.OAuthGrant.access_hash == keys.key_hash(tok))).first()
    if grant is None or grant.revoked_at is not None or db.naive_utc(grant.access_expires_at) <= _now_naive():
        return None
    if grant.resource and grant.resource != resource_url():
        return None
    return grant


# ---------------------------------------------------------------- managing grants (normal login only)

def grant_out(session: Session, g: db.OAuthGrant) -> dict:
    client = session.exec(select(db.OAuthClient).where(db.OAuthClient.client_id == g.client_id)).first()
    hosts = sorted({urlsplit(u).hostname or "" for u in (client.redirect_uris if client else [])})
    expired = db.naive_utc(g.refresh_expires_at) <= _now_naive()
    return {"id": g.id, "client": client.name if client else "?", "redirect_hosts": hosts, "scope": g.scope,
            "created_at": db.iso_z(g.created_at), "last_used_at": db.iso_z(g.last_used_at),
            "expires_at": db.iso_z(g.refresh_expires_at), "revoked_at": db.iso_z(g.revoked_at),
            "status": "revoked" if g.revoked_at else "expired" if expired else "active"}


@router.get("/api/me/oauth-grants")
def list_grants(user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    rows = session.exec(select(db.OAuthGrant).where(db.OAuthGrant.user_id == user.id)
                        .order_by(db.OAuthGrant.id.desc())).all()
    return [grant_out(session, g) for g in rows]


@router.delete("/api/me/oauth-grants/{grant_id}")
def revoke_grant(grant_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    g = session.get(db.OAuthGrant, grant_id)
    if g is None or g.user_id != user.id:
        raise HTTPException(404, "Koppeling niet gevonden")
    _revoke(session, g)
    session.refresh(g)
    return grant_out(session, g)
