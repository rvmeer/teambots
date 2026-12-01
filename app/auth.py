"""Entra ID sign-in (OIDC, authorization code + PKCE through MSAL), login sessions and the
delegated Azure DevOps refresh token per user. Google and GitHub sign-in: social_login.py."""
import hashlib
import json
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from functools import lru_cache
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from . import config, db
from .secrets import decrypt, encrypt, get_secret

DEVOPS_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
# user_impersonation: a bot acts in DevOps with all rights of the person who addressed it. This is
# what the app registration grants; the narrower vso.* scopes are on the roadmap.
DEVOPS_SCOPES = [f"{DEVOPS_RESOURCE}/user_impersonation"]
SESSION_COOKIE = "tb_session"
FLOW_COOKIE = "tb_flow"
SESSION_DAYS = 30
AUTH_RATE_LIMIT = 10  # requests per IP per minute on /auth/*

router = APIRouter()


class ReloginRequired(Exception):
    """The user's delegated DevOps token is missing, expired or revoked."""


@lru_cache(maxsize=1)
def _msal_app():
    import msal
    return msal.ConfidentialClientApplication(
        config.CLIENT_ID, authority=f"https://login.microsoftonline.com/{config.TENANT_ID}",
        client_credential=get_secret("teambots-entra-client-secret"))


def _msal():
    return _msal_app()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _secure() -> bool:
    return config.PUBLIC_URL.startswith("https://")


def safe_next(value: str) -> str:
    return value if (value.startswith("/") and not value.startswith("//") and "\\" not in value
                     and not any(ord(c) < 32 for c in value)) else "/"


class RateLimiter:
    def __init__(self, limit: int, window: float = 60.0):
        self.limit, self.window, self.hits = limit, window, defaultdict(deque)

    def check(self, key: str) -> None:
        now, q = time.monotonic(), self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            raise HTTPException(429, "Te veel inlogpogingen, probeer het over een minuut opnieuw")
        q.append(now)


def rate_limited(request: Request) -> None:
    request.app.state.auth_limiter.check(request.client.host if request.client else "?")


def _start_session(session: Session, user: db.User) -> str:
    token = secrets.token_urlsafe(32)
    session.add(db.LoginSession(token_hash=_hash(token), user_id=user.id,
                                expires_at=db.now() + timedelta(days=SESSION_DAYS)))
    session.commit()
    return token


def _set_session_cookie(response, token: str) -> None:
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True,
                        secure=_secure(), samesite="lax")


def _upsert_user(session: Session, oid: str, tid: str, email: str, name: str) -> db.User:
    user = session.exec(select(db.User).where(db.User.oid == oid, db.User.tid == tid)).first()
    if user is None:
        user = db.User(oid=oid, tid=tid, email=email.lower(), name=name)
    else:
        user.email, user.name = email.lower(), name or user.name
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def save_refresh_token(session: Session, user_id: int, refresh_token: str) -> None:
    row = session.exec(select(db.UserToken).where(db.UserToken.user_id == user_id,
                                                  db.UserToken.provider == "azure-devops")).first()
    row = row or db.UserToken(user_id=user_id, provider="azure-devops", refresh_token_enc="")
    row.refresh_token_enc, row.updated_at = encrypt(refresh_token), db.now()
    session.add(row)
    session.commit()


def signed_in_user(request: Request, session: Session) -> db.User | None:
    """The user of this request's login session, or None (no, unknown or expired session)."""
    from . import private_instance
    if private_instance.enabled() and private_instance.deleted():
        raise HTTPException(410, "Deze privé-instance is verwijderd")
    user = None
    if request.headers.get("authorization", "").startswith("Bearer "):
        from .gateway_tokens import instance_user
        user = instance_user(request, session)
    token = request.cookies.get(SESSION_COOKIE) if user is None else None
    if token is not None:
        row = session.exec(select(db.LoginSession).where(db.LoginSession.token_hash == _hash(token))).first()
        if row and db.naive_utc(row.expires_at) > db.naive_utc(db.now()):
            user = session.get(db.User, row.user_id)
    if (user and private_instance.enabled() and not (config.DEV_LOGIN and user.tid == "dev")
            and not private_instance.admitted(session, user.tid, user.oid, user.email)):
        raise HTTPException(403, "Geen toegang tot deze privé-instance")
    return user


def current_user(request: Request, session: Session = Depends(db.get_session)) -> db.User:
    user = signed_in_user(request, session)
    if user is None:
        raise HTTPException(401, "Niet ingelogd")
    return user


@router.get("/auth/login", dependencies=[Depends(rate_limited)])
def login(request: Request, next: str = "/"):
    return _login_response(next, gateway=request.app.state.gateway)


@router.get("/auth/azure-devops/link", dependencies=[Depends(rate_limited)])
def link_devops(request: Request, next: str = "/", user: db.User = Depends(current_user)):
    if request.app.state.gateway:
        raise HTTPException(404)
    return _login_response(next, user.id)


def _login_response(next: str, link_user: int | None = None, *, gateway: bool = False):
    scopes = ["email"] if gateway else ["email", *DEVOPS_SCOPES]
    flow = _msal().initiate_auth_code_flow(scopes, redirect_uri=f"{config.PUBLIC_URL}/auth/callback")
    flow["tb_next"] = safe_next(next)
    if link_user is not None:
        flow["tb_link_user"] = link_user
    response = RedirectResponse(flow["auth_uri"], status_code=302)
    response.set_cookie(FLOW_COOKIE, encrypt(json.dumps(flow)), max_age=600, httponly=True,
                        secure=_secure(), samesite="lax")
    return response


# Phones sometimes drop the callback's response and open the same URL again (an in-app browser handing the
# link to Chrome, or a switch between wifi and mobile data). The code then fails as already redeemed. For a
# short while, the browser that holds this login's flow cookie gets a session for the same user instead.
REDEEM_GRACE_SECONDS = 120
_redeemed: dict[str, tuple[float, int]] = {}  # sha256(state, code) -> (expires, user id)


def _redeem_key(params: dict) -> str:
    return hashlib.sha256(f"{params.get('state', '')}\n{params.get('code', '')}".encode()).hexdigest()


def _login_error(message: str) -> RedirectResponse:
    """Back to the sign-in screen, which shows the message and a button to try again."""
    response = RedirectResponse(f"/?login_error={quote(message[:300])}", status_code=302)
    response.delete_cookie(FLOW_COOKIE)
    return response


def _signed_in(session: Session, user: db.User, flow: dict) -> RedirectResponse:
    response = RedirectResponse(flow.get("tb_next", "/"), status_code=302)
    _set_session_cookie(response, _start_session(session, user))
    response.delete_cookie(FLOW_COOKIE)
    return response


@router.get("/auth/callback", dependencies=[Depends(rate_limited)])
def callback(request: Request, session: Session = Depends(db.get_session)):
    params = dict(request.query_params)
    if params.get("error"):
        return _login_error(f"Inloggen mislukt: {params.get('error_description') or params['error']}")
    raw = request.cookies.get(FLOW_COOKIE)
    if not raw:
        return _login_error("Inlogpoging verlopen, probeer opnieuw")
    try:
        flow = json.loads(decrypt(raw))
    except Exception:
        return _login_error("Inlogpoging ongeldig, probeer opnieuw")
    link_user = None
    if flow.get("tb_link_user") is not None:
        link_user = signed_in_user(request, session)
        if link_user is None or link_user.id != flow["tb_link_user"]:
            return _login_error("De sessie is veranderd; koppel Azure DevOps opnieuw")
    key = _redeem_key(params)
    seen = _redeemed.get(key)
    if seen and seen[0] > time.time() and params.get("state") and flow.get("state") == params["state"]:
        user = session.get(db.User, seen[1])
        if user is not None:
            return _signed_in(session, user, flow)
    result = _msal().acquire_token_by_auth_code_flow(flow, params)
    claims = result.get("id_token_claims") if isinstance(result, dict) else None
    if not claims:
        return _login_error(f"Inloggen mislukt: {result.get('error_description') or result.get('error')}")
    email = claims.get("preferred_username") or claims.get("email") or ""
    from . import private_instance
    if (link_user is None and private_instance.enabled() and
            not private_instance.admitted(session, claims["tid"], claims["oid"], email, flow.get("tb_next", "/"))):
        return _login_error("Geen toegang tot deze privé-instance; vraag de eigenaar om een uitnodiging")
    user = link_user or _upsert_user(session, claims["oid"], claims["tid"], email, claims.get("name", ""))
    if link_user is None and claims.get("iss") and claims.get("sub"):
        from .identities import attach
        attach(session, user, claims["iss"], claims["sub"])
    if result.get("refresh_token") and not request.app.state.gateway:
        save_refresh_token(session, user.id, result["refresh_token"])
    if result.get("access_token") and not request.app.state.gateway:
        _token_cache[user.id] = (result["access_token"], time.time() + int(result.get("expires_in", 0)) - 60)
    now = time.time()
    for k in [k for k, v in _redeemed.items() if v[0] <= now]:
        del _redeemed[k]
    _redeemed[key] = (now + REDEEM_GRACE_SECONDS, user.id)
    return _signed_in(session, user, flow)


class DevLogin(BaseModel):
    email: str
    name: str = ""


@router.post("/auth/dev-login", dependencies=[Depends(rate_limited)])
def dev_login(body: DevLogin, session: Session = Depends(db.get_session)):
    if not config.DEV_LOGIN:
        raise HTTPException(404)
    from . import private_instance
    if private_instance.enabled() and private_instance.deleted():
        raise HTTPException(410, "Deze privé-instance is verwijderd")
    user = _upsert_user(session, "dev:" + body.email.lower(), "dev", body.email, body.name or body.email)
    response = JSONResponse({"ok": True})
    _set_session_cookie(response, _start_session(session, user))
    return response


@router.post("/auth/logout")
def logout(request: Request, session: Session = Depends(db.get_session)):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        row = session.exec(select(db.LoginSession).where(db.LoginSession.token_hash == _hash(token))).first()
        if row:
            session.delete(row)
            session.commit()
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE)
    return response


@router.get("/api/me")
def me(user: db.User = Depends(current_user)):
    from .admins import is_admin
    result = {"id": user.id, "email": user.email, "name": user.name, "is_admin": is_admin(user.email)}
    from . import private_instance
    if private_instance.enabled():
        result["is_instance_owner"] = private_instance.is_owner(user)
    return result


# user id -> (access token, expiry epoch)
_token_cache: dict[int, tuple[str, float]] = {}


def get_devops_token(user_id: int) -> str:
    cached = _token_cache.get(user_id)
    if cached and cached[1] > time.time():
        return cached[0]
    with Session(db.get_engine()) as session:
        row = session.exec(select(db.UserToken).where(db.UserToken.user_id == user_id,
                                                      db.UserToken.provider == "azure-devops")).first()
        if row is None or not row.refresh_token_enc:
            raise ReloginRequired()
        try:
            result = _msal().acquire_token_by_refresh_token(decrypt(row.refresh_token_enc), scopes=DEVOPS_SCOPES)
        except Exception as e:  # network or configuration trouble counts as "sign in again"
            raise ReloginRequired() from e
        if "access_token" not in result:
            raise ReloginRequired()
        if result.get("refresh_token"):
            save_refresh_token(session, user_id, result["refresh_token"])
    _token_cache[user_id] = (result["access_token"], time.time() + int(result.get("expires_in", 0)) - 60)
    return result["access_token"]
