"""Linking a person's GitHub account through the TeamBots GitHub App (OAuth, user-to-server tokens).

Sign-in to TeamBots stays Entra; this only gets a GitHub token for the person, so bots act on GitHub as them.
The app registration lives on GitHub. Its client id, slug (the app's URL name) and client secret come from Key Vault
(`teambots-github-client-id`, `teambots-github-app-slug`, `teambots-github-client-secret`); TB_GITHUB_CLIENT_ID
and TB_GITHUB_APP_SLUG override the first two. Without a client id GitHub stays hidden. With "Expire user authorization tokens" on, an access token
lasts 8 hours and comes with a refresh token, which is stored encrypted per person (UserToken, provider "github"),
with the GitHub login it belongs to, so people see which account they linked.

TB_GITHUB_OAUTH_URL replaces https://github.com/ and TB_GITHUB_API_URL https://api.github.com/ (tests).

Tokens are per GitHub host (UserToken.host; "" is github.com), so a person can later also link a GHE host with
data residency (e.g. ictgroup.ghe.com, configured in TB_GITHUB_HOSTS, see llm.github_hosts). The OAuth flow here is
for github.com only; a GHE host stores a token as "access:<token>" (no refresh)."""
import json
import os
import secrets as pysecrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from . import config, db
from .auth import ReloginRequired, _secure, current_user, rate_limited
from .secrets import decrypt, encrypt, get_secret

PROVIDER = "github"
DEFAULT_HOST = "github.com"
FLOW_COOKIE = "tb_gh_flow"
_transport: httpx.BaseTransport | None = None  # replaced in tests
_cache: dict[tuple[int, str], tuple[str, float]] = {}  # (user id, host) -> (access token, expiry epoch)


def _host_col(host: str) -> str:
    return "" if host == DEFAULT_HOST else host


def _row(session: Session, user_id: int, host: str = DEFAULT_HOST):
    return session.exec(select(db.UserToken).where(db.UserToken.user_id == user_id,
                                                   db.UserToken.provider == PROVIDER,
                                                   db.UserToken.host == _host_col(host))).first()

router = APIRouter()


_settings: dict[str, tuple[str, float]] = {}  # secret name -> (value, look again after)


def _setting(env: str, secret: str) -> str:
    """From the environment, else from Key Vault: a value found is kept, a missing one is looked up again after
    five minutes, so adding the secrets turns GitHub on without a restart. "" when unset."""
    if os.environ.get(env):
        return os.environ[env]
    value, until = _settings.get(secret, ("", 0.0))
    if value or until > time.time():
        return value
    try:
        value = get_secret(secret).strip()
    except Exception:
        value = ""
    _settings[secret] = (value, time.time() + 300)
    return value


def client_id() -> str:
    return _setting("TB_GITHUB_CLIENT_ID", "teambots-github-client-id")


def app_slug() -> str:
    return _setting("TB_GITHUB_APP_SLUG", "teambots-github-app-slug")


def configured() -> bool:
    return bool(client_id())


def _oauth_base() -> str:
    return os.environ.get("TB_GITHUB_OAUTH_URL", "https://github.com/").rstrip("/") + "/"


def install_url() -> str:
    return f"{_oauth_base()}apps/{app_slug()}/installations/new" if app_slug() else ""


def _redirect_uri() -> str:
    return f"{config.PUBLIC_URL}/auth/github/callback"


def _exchange(params: dict) -> dict:
    """POST to GitHub's token endpoint (code or refresh token); returns its JSON."""
    data = {"client_id": client_id(), "client_secret": get_secret("teambots-github-client-secret"), **params}
    with httpx.Client(transport=_transport, timeout=30) as c:
        r = c.post(_oauth_base() + "login/oauth/access_token", data=data, headers={"Accept": "application/json"})
    r.raise_for_status()
    return r.json()


def _whoami(token: str) -> str:
    """The GitHub login of a token; "" when GitHub does not say."""
    api = os.environ.get("TB_GITHUB_API_URL", "https://api.github.com/").rstrip("/") + "/"
    try:
        with httpx.Client(transport=_transport, timeout=30) as c:
            r = c.get(api + "user", headers={"Authorization": f"Bearer {token}",
                                             "Accept": "application/vnd.github+json"})
        return str(r.json().get("login") or "") if r.status_code == 200 else ""
    except Exception:
        return ""


def _store(session: Session, user_id: int, result: dict, account: str | None = None,
           host: str = DEFAULT_HOST) -> str:
    """Keeps the access token in memory and the refresh token (or, without expiring tokens, the access token
    itself) encrypted in the database. `account` (the GitHub login) is set on linking; a refresh keeps it."""
    token = result["access_token"]
    refresh = result.get("refresh_token")
    keep = "refresh:" + refresh if refresh else "access:" + token
    row = _row(session, user_id, host) or db.UserToken(user_id=user_id, provider=PROVIDER, refresh_token_enc="",
                                                       host=_host_col(host))
    row.refresh_token_enc, row.updated_at = encrypt(keep), db.now()
    if account is not None:
        row.account = account
    session.add(row)
    session.commit()
    expires = int(result.get("expires_in") or 8 * 3600)
    _cache[(user_id, host)] = (token, time.time() + expires - 60)
    return token


def account(user_id: int, host: str = DEFAULT_HOST) -> str | None:
    """The GitHub login this person linked: None when not linked, "" when linked but the login is unknown."""
    with Session(db.get_engine()) as session:
        row = _row(session, user_id, host)
        return row.account if row and row.refresh_token_enc else None


def linked(user_id: int, host: str = DEFAULT_HOST) -> bool:
    return account(user_id, host) is not None


def linked_hosts(user_id: int) -> list[str]:
    """The GitHub hosts this person linked, github.com first."""
    with Session(db.get_engine()) as session:
        rows = session.exec(select(db.UserToken).where(db.UserToken.user_id == user_id,
                                                       db.UserToken.provider == PROVIDER)).all()
    return sorted((r.host or DEFAULT_HOST for r in rows if r.refresh_token_enc), key=lambda h: h != DEFAULT_HOST)


def forget(user_id: int, host: str = DEFAULT_HOST) -> None:
    """Drops the cached access token, e.g. after GitHub answered 401 with it."""
    _cache.pop((user_id, host), None)


def get_token(user_id: int, host: str = DEFAULT_HOST) -> str:
    """The person's GitHub access token, refreshed when needed. ReloginRequired when they must link (again)."""
    cached = _cache.get((user_id, host))
    if cached and cached[1] > time.time():
        return cached[0]
    with Session(db.get_engine()) as session:
        row = _row(session, user_id, host)
        if row is None or not row.refresh_token_enc or (host == DEFAULT_HOST and not configured()):
            raise ReloginRequired()
        kind, _, value = decrypt(row.refresh_token_enc).partition(":")
        if kind == "access":  # the app does not expire tokens (or a GHE token): it holds until it is revoked
            _cache[(user_id, host)] = (value, time.time() + 3600)
            return value
        if host != DEFAULT_HOST:
            raise ReloginRequired()
        try:
            result = _exchange({"grant_type": "refresh_token", "refresh_token": value})
        except Exception as e:  # network or configuration trouble counts as "link again"
            raise ReloginRequired() from e
        if "access_token" not in result:
            raise ReloginRequired()
        return _store(session, user_id, result)


@router.get("/auth/github/login", dependencies=[Depends(rate_limited)])
def login(next: str = "/", user: db.User = Depends(current_user)):
    nxt = next if next.startswith("/") and not next.startswith("//") else "/"
    if not configured():
        return RedirectResponse(nxt, status_code=302)
    state = pysecrets.token_urlsafe(24)
    url = _oauth_base() + "login/oauth/authorize?" + urlencode(
        {"client_id": client_id(), "redirect_uri": _redirect_uri(), "state": state})
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(FLOW_COOKIE, encrypt(json.dumps({"state": state, "next": nxt, "user": user.id})),
                        max_age=600, httponly=True, secure=_secure(), samesite="lax")
    return response


@router.get("/auth/github/callback", dependencies=[Depends(rate_limited)])
def callback(request: Request, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    params = dict(request.query_params)
    try:
        flow = json.loads(decrypt(request.cookies.get(FLOW_COOKIE, "")))
    except Exception:
        flow = {}
    nxt = flow.get("next", "/")
    sep = "&" if "?" in nxt else "?"
    if not flow or flow.get("state") != params.get("state") or flow.get("user") != user.id:
        target = f"{nxt}{sep}github_error=verlopen"
    elif params.get("error") or not params.get("code"):
        target = f"{nxt}{sep}github_error={params.get('error', 'geen-code')}"
    else:
        try:
            result = _exchange({"code": params["code"], "redirect_uri": _redirect_uri()})
        except Exception:
            result = {}
        if "access_token" in result:
            _store(session, user.id, result, account=_whoami(result["access_token"]))
            target = nxt
        else:
            target = f"{nxt}{sep}github_error={result.get('error', 'mislukt')}"
    response = RedirectResponse(target, status_code=302)
    response.delete_cookie(FLOW_COOKIE)
    return response


@router.delete("/api/scm/github/link")
def unlink(user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    for row in session.exec(select(db.UserToken).where(db.UserToken.user_id == user.id,
                                                       db.UserToken.provider == PROVIDER,
                                                       db.UserToken.host == "")).all():
        session.delete(row)
    session.commit()
    _cache.pop((user.id, DEFAULT_HOST), None)
    return {"ok": True}
