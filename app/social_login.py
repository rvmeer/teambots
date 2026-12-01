"""Sign-in with Google (OpenID Connect) and GitHub (OAuth), next to Entra (auth.py).

Both are off until their client id and secret are set: Key Vault secrets `teambots-google-client-id`,
`teambots-google-client-secret`, `teambots-github-login-client-id` and `teambots-github-login-client-secret`, or
TB_SECRET_<NAME> (secrets.py). The redirect URI to register is `{TB_PUBLIC_URL}/auth/login/<provider>/callback`.
GitHub sign-in is its own OAuth App, separate from the GitHub App that links a repo account (github_auth.py).

A person is a User with tid "google" or "github" and oid the provider's account id, so an account at Google, at
GitHub and in Entra are three users, even with the same email address; nothing is merged by email.

Anyone can make a Google or GitHub account, so these logins only get in when one of these holds:
 - the account signed in before (the user exists),
 - the email address is an admin (`teambots-admins`) or matches TB_LOGIN_ALLOW: comma-separated addresses,
   `@domain`, or `*` for everyone,
 - the login comes from a valid invite link (`next` holds `invite=<code>`).
The email address must be verified by the provider. TB_GOOGLE_ALLOWED_HD limits Google to Workspace domains
(the `hd` claim; a gmail.com account has none).

TB_GOOGLE_AUTH_URL, TB_GOOGLE_TOKEN_URL and TB_GOOGLE_USERINFO_URL replace Google's endpoints (tests); GitHub's
follow TB_GITHUB_OAUTH_URL and TB_GITHUB_API_URL like github_auth.py."""
import base64
import hashlib
import json
import os
import secrets as pysecrets
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from . import config, db, identities, private_instance
from .admins import is_admin
from .auth import _login_error, _secure, _signed_in, _upsert_user, rate_limited, safe_next
from .github_auth import _setting
from .secrets import decrypt, encrypt, get_secret

FLOW_COOKIE = "tb_social_flow"
PROVIDERS = {"google": "Google", "github": "GitHub"}
_transport: httpx.BaseTransport | None = None  # replaced in tests

router = APIRouter()


def _client_id(provider: str) -> str:
    if provider == "google":
        return _setting("TB_GOOGLE_CLIENT_ID", "teambots-google-client-id")
    return _setting("TB_GITHUB_LOGIN_CLIENT_ID", "teambots-github-login-client-id")


def _client_secret(provider: str) -> str:
    return get_secret("teambots-google-client-secret" if provider == "google"
                      else "teambots-github-login-client-secret")


def enabled() -> list[str]:
    """The providers people can sign in with here, besides Microsoft (Entra)."""
    return [p for p in PROVIDERS if _client_id(p)]


def _redirect_uri(provider: str) -> str:
    return f"{config.PUBLIC_URL}/auth/login/{provider}/callback"


def _github_oauth() -> str:
    return os.environ.get("TB_GITHUB_OAUTH_URL", "https://github.com/").rstrip("/") + "/"


def _github_api() -> str:
    return os.environ.get("TB_GITHUB_API_URL", "https://api.github.com/").rstrip("/") + "/"


def _google(name: str) -> str:
    return os.environ.get(f"TB_GOOGLE_{name.upper()}_URL") or {
        "auth": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "userinfo": "https://openidconnect.googleapis.com/v1/userinfo"}[name]


def _safe_next(next: str) -> str:
    return safe_next(next)


@router.get("/auth/login/{provider}", dependencies=[Depends(rate_limited)])
def login(provider: str, next: str = "/"):
    if provider not in PROVIDERS or not _client_id(provider):
        raise HTTPException(404)
    state = pysecrets.token_urlsafe(24)
    flow = {"provider": provider, "state": state, "next": _safe_next(next)}
    if provider == "google":
        verifier = pysecrets.token_urlsafe(48)
        flow["verifier"] = verifier
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        url = _google("auth") + "?" + urlencode({
            "client_id": _client_id(provider), "redirect_uri": _redirect_uri(provider), "response_type": "code",
            "scope": "openid email profile", "state": state, "code_challenge": challenge,
            "code_challenge_method": "S256", "prompt": "select_account"})
    else:
        url = _github_oauth() + "login/oauth/authorize?" + urlencode({
            "client_id": _client_id(provider), "redirect_uri": _redirect_uri(provider),
            "scope": "read:user user:email", "state": state, "allow_signup": "true"})
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(FLOW_COOKIE, encrypt(json.dumps(flow)), max_age=600, httponly=True,
                        secure=_secure(), samesite="lax")
    return response


def _google_identity(code: str, flow: dict) -> dict:
    with httpx.Client(transport=_transport, timeout=30) as c:
        r = c.post(_google("token"), data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": _redirect_uri("google"),
            "client_id": _client_id("google"), "client_secret": _client_secret("google"),
            "code_verifier": flow["verifier"]})
        token = r.json().get("access_token") if r.status_code == 200 else None
        if not token:
            raise ValueError(f"Google gaf geen token ({r.status_code})")
        r = c.get(_google("userinfo"), headers={"Authorization": f"Bearer {token}"})
    r.raise_for_status()
    info = r.json()
    hd = [d.strip().lower() for d in os.environ.get("TB_GOOGLE_ALLOWED_HD", "").split(",") if d.strip()]
    if hd and str(info.get("hd", "")).lower() not in hd:
        raise PermissionError("Dit Google-account hoort niet bij een toegestaan domein")
    return {"sub": str(info["sub"]), "email": info.get("email", ""), "name": info.get("name", ""),
            "verified": info.get("email_verified") is True}


def _github_identity(code: str) -> dict:
    with httpx.Client(transport=_transport, timeout=30) as c:
        r = c.post(_github_oauth() + "login/oauth/access_token", headers={"Accept": "application/json"}, data={
            "client_id": _client_id("github"), "client_secret": _client_secret("github"), "code": code,
            "redirect_uri": _redirect_uri("github")})
        token = r.json().get("access_token") if r.status_code == 200 else None
        if not token:
            raise ValueError(f"GitHub gaf geen token ({r.status_code})")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        me = c.get(_github_api() + "user", headers=headers)
        emails = c.get(_github_api() + "user/emails", headers=headers)
    me.raise_for_status()
    emails.raise_for_status()
    user = me.json()
    primary = next((e for e in emails.json() if e.get("primary")), {})
    return {"sub": str(user["id"]), "email": primary.get("email", ""), "name": user.get("name") or user.get("login", ""),
            "verified": primary.get("verified") is True}


def _allowed_by_list(email: str) -> bool:
    email = email.lower()
    for item in (x.strip().lower() for x in os.environ.get("TB_LOGIN_ALLOW", "").split(",")):
        if item and (item == "*" or item == email or (item.startswith("@") and email.endswith(item))):
            return True
    return False


def _valid_invite(session: Session, next: str) -> bool:
    code = (parse_qs(urlsplit(next).query).get("invite") or [""])[0]
    if not code:
        return False
    inv = session.exec(select(db.Invite).where(db.Invite.code == code)).first()
    p = session.get(db.Project, inv.project_id) if inv else None
    return bool(inv and inv.revoked_at is None and p and p.archived_at is None)


def admitted(session: Session, provider: str, sub: str, email: str, next: str) -> bool:
    if private_instance.enabled():
        return private_instance.admitted(session, provider, sub, email, next)
    known = session.exec(select(db.User).where(db.User.oid == sub, db.User.tid == provider)).first()
    return bool(known or is_admin(email) or _allowed_by_list(email) or _valid_invite(session, next))


@router.get("/auth/login/{provider}/callback", dependencies=[Depends(rate_limited)])
def callback(provider: str, request: Request, session: Session = Depends(db.get_session)):
    if provider not in PROVIDERS:
        raise HTTPException(404)
    params = request.query_params
    label = PROVIDERS[provider]
    if params.get("error"):
        return _login_error(f"Inloggen met {label} mislukt: {params.get('error_description') or params['error']}")
    try:
        flow = json.loads(decrypt(request.cookies.get(FLOW_COOKIE) or ""))
    except Exception:
        return _login_error("Inlogpoging verlopen, probeer opnieuw")
    if flow.get("provider") != provider or not params.get("state") or params["state"] != flow.get("state"):
        return _login_error("Inlogpoging ongeldig, probeer opnieuw")
    try:
        ident = _google_identity(params.get("code", ""), flow) if provider == "google" \
            else _github_identity(params.get("code", ""))
    except PermissionError as e:
        return _login_error(str(e))
    except Exception:
        return _login_error(f"Inloggen met {label} mislukt, probeer opnieuw")
    if not ident["email"] or not ident["verified"]:
        return _login_error(f"Je {label}-account heeft geen bevestigd e-mailadres")
    if not admitted(session, provider, ident["sub"], ident["email"], flow.get("next", "/")):
        return _login_error(f"Geen toegang voor {ident['email']}. Vraag een uitnodigingslink aan een projecteigenaar.")
    user = _upsert_user(session, ident["sub"], provider, ident["email"], ident["name"])
    identities.attach(session, user, identities.GOOGLE if provider == "google" else identities.GITHUB, ident["sub"])
    response = _signed_in(session, user, {"tb_next": flow.get("next", "/")})
    response.delete_cookie(FLOW_COOKIE)
    return response
