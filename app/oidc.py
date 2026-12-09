"""Generic OIDC authorization code flow: discovery, PKCE, nonce and signed ID-token validation."""
import base64
import hashlib
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session

from . import auth, config, db, identities, social_login
from .secrets import decrypt, encrypt, get_secret

router = APIRouter()
log = logging.getLogger(__name__)
COOKIE = "tb_oidc_flow"
_transport: httpx.BaseTransport | None = None


def https_url(value: str) -> str:
    if not isinstance(value, str) or "\\" in value or any(c.isspace() for c in value):
        raise ValueError("Ongeldige HTTPS-URL")
    parts = urlsplit(value)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.fragment or parts.port == 0):
        raise ValueError("OIDC- en instance-URL's moeten HTTPS gebruiken zonder gebruikersinfo of fragment")
    return value


MS_CONSUMER_TID = "9188040d-6c67-4c5b-b112-36a304b66dad"
MS_CONSUMER = f"https://login.microsoftonline.com/{MS_CONSUMER_TID}/v2.0"
_MS_ENDPOINTS = {"authorization_endpoint": "https://login.microsoftonline.com/consumers/oauth2/v2.0/authorize",
                 "token_endpoint": "https://login.microsoftonline.com/consumers/oauth2/v2.0/token",
                 "jwks_uri": "https://login.microsoftonline.com/consumers/discovery/v2.0/keys",
                 "token_endpoint_auth_methods_supported": ["client_secret_post"]}


@dataclass(frozen=True)
class Provider:
    issuer: str
    client_id: str
    client_secret: str
    label: str = "Organisatie"
    type: str = "oidc"

    def __post_init__(self):
        import re
        https_url(self.issuer)
        if (not self.client_id or not re.fullmatch(r"[A-Za-z0-9-]{1,127}", self.client_secret)
                or urlsplit(self.issuer).query):
            raise ValueError("OIDC vereist client_id en een secretreferentie")
        if (self.type not in ("oidc", "github", "microsoft-consumer")
                or (self.type == "github" and self.issuer != identities.GITHUB)
                or (self.type == "microsoft-consumer" and self.issuer != MS_CONSUMER)):
            raise ValueError("Onbekend providertype of ongeldige GitHub-/Microsoft-consumer-issuer")


def providers() -> dict[str, Provider]:
    import re
    raw = json.loads(os.environ.get("TB_OIDC_PROVIDERS", "{}"))
    if not isinstance(raw, dict):
        raise ValueError("TB_OIDC_PROVIDERS moet een object met providers zijn")
    result = {}
    for key, value in raw.items():
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", key):
            raise ValueError("Ongeldige OIDC-providernaam")
        result[key] = Provider(**value)
    return result


def _client() -> httpx.Client:
    return httpx.Client(transport=_transport, timeout=15, follow_redirects=False)


def discovery(provider: Provider) -> dict:
    if provider.type == "github":
        return {"authorization_endpoint": "https://github.com/login/oauth/authorize",
                "token_endpoint": "https://github.com/login/oauth/access_token"}
    if provider.type == "microsoft-consumer":
        return dict(_MS_ENDPOINTS)
    with _client() as c:
        r = c.get(provider.issuer.rstrip("/") + "/.well-known/openid-configuration")
        r.raise_for_status()
    data = r.json()
    if data["issuer"] != provider.issuer:
        raise ValueError("OIDC-discovery geeft een andere issuer")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        https_url(data[key])
    return data


def start(provider: Provider, callback: str, flow: dict):
    from fastapi.responses import RedirectResponse
    meta = discovery(provider)
    flow = {**flow, "state": secrets.token_urlsafe(32), "nonce": secrets.token_urlsafe(32),
            "verifier": secrets.token_urlsafe(48), "created": time.time()}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(flow["verifier"].encode()).digest()).rstrip(b"=").decode()
    params = {"client_id": provider.client_id, "redirect_uri": callback, "response_type": "code",
              "scope": "openid email profile" if provider.type != "github" else "read:user user:email",
              "state": flow["state"], "nonce": flow["nonce"],
              "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"}
    response = RedirectResponse(meta["authorization_endpoint"] + "?" + urlencode(params), status_code=302)
    response.set_cookie(COOKIE, encrypt(json.dumps(flow)), max_age=600, httponly=True,
                        secure=auth._secure(), samesite="lax")
    return response


def read_flow(request: Request, key: str) -> dict:
    try:
        flow = json.loads(decrypt(request.cookies.get(COOKIE, "")))
    except (ValueError, TypeError):
        raise HTTPException(400, "Inlogpoging verlopen of ongeldig") from None
    if (flow.get("key") != key or not request.query_params.get("state")
            or not secrets.compare_digest(flow.get("state", ""), request.query_params["state"])
            or not 0 <= time.time() - flow.get("created", 0) <= 600):
        raise HTTPException(400, "Inlogpoging verlopen of ongeldig")
    if request.query_params.get("error"):
        raise HTTPException(400, "Inloggen is geweigerd door de provider")
    return flow


def finish(provider: Provider, callback: str, request: Request, flow: dict, *,
           require_verified_email: bool = True) -> dict:
    meta = discovery(provider)
    if provider.type == "github":
        with _client() as c:
            r = c.post(meta["token_endpoint"], headers={"Accept": "application/json"}, data={
                "client_id": provider.client_id, "client_secret": get_secret(provider.client_secret),
                "code": request.query_params.get("code", ""), "redirect_uri": callback,
                "code_verifier": flow["verifier"]})
            r.raise_for_status()
            token = r.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
            person = c.get("https://api.github.com/user", headers=headers)
            emails = c.get("https://api.github.com/user/emails", headers=headers)
            person.raise_for_status()
            emails.raise_for_status()
        email = next((e["email"] for e in emails.json() if e.get("primary") and e.get("verified")), None)
        if not email:
            raise ValueError("Je GitHub-account heeft geen bevestigd primair e-mailadres")
        user = person.json()
        return {"iss": identities.GITHUB, "sub": str(user["id"]), "email": email,
                "email_verified": True, "name": user.get("name") or user["login"]}
    with _client() as c:
        args = {"grant_type": "authorization_code", "code": request.query_params.get("code", ""),
                "redirect_uri": callback, "code_verifier": flow["verifier"]}
        secret = get_secret(provider.client_secret)
        if "client_secret_post" in meta.get("token_endpoint_auth_methods_supported", []):
            args.update(client_id=provider.client_id, client_secret=secret)
            r = c.post(meta["token_endpoint"], data=args)
        else:
            r = c.post(meta["token_endpoint"], data=args, auth=(provider.client_id, secret))
        r.raise_for_status()
        token = r.json()["id_token"]
        keys = c.get(meta["jwks_uri"])
        keys.raise_for_status()
    claims = verify(token, keys.json(), issuer=provider.issuer, audience=provider.client_id)
    if claims.get("nonce") != flow["nonce"] or not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise ValueError("OIDC nonce of subject ongeldig")
    if (claims.get("azp", provider.client_id) != provider.client_id
            or isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and not claims.get("azp")):
        raise ValueError("OIDC authorized party ongeldig")
    email = claims.get("email")
    consumer = provider.type == "microsoft-consumer"
    if consumer and claims.get("tid") != MS_CONSUMER_TID:
        raise ValueError("Alleen persoonlijke Microsoft-accounts zijn toegestaan")
    # Personal Microsoft accounts carry no email_verified claim; Microsoft owns and verifies that address.
    if require_verified_email and ((claims.get("email_verified") is not True and not consumer) or not isinstance(email, str) or not email):
        raise ValueError("Je account heeft geen bevestigd e-mailadres")
    # Fleet links only identify an existing local subject; their email never grants access.
    claims["email"] = email if isinstance(email, str) else ""
    if not isinstance(claims.get("name"), str):
        claims["name"] = ""
    return claims


def verify(token: str, jwks: dict, *, issuer: str, audience: str) -> dict:
    header = jwt.get_unverified_header(token)
    if header.get("alg") not in ("RS256", "ES256"):
        raise ValueError("Niet-ondersteund ondertekenalgoritme")
    keys = [k for k in jwks["keys"] if k.get("kid") == header.get("kid") and k.get("use", "sig") == "sig"
            and k.get("alg", header["alg"]) == header["alg"]]
    if len(keys) != 1:
        raise ValueError("Onbekende of dubbele ondertekensleutel")
    return jwt.decode(token, jwt.PyJWK.from_dict(keys[0]).key, algorithms=[header["alg"]],
                      issuer=issuer, audience=audience,
                      options={"require": ["iss", "aud", "exp", "iat", "sub"]})


@router.get("/auth/oidc/{provider}", dependencies=[Depends(auth.rate_limited)])
def login(provider: str, next: str = "/"):
    p = providers().get(provider)
    if p is None:
        raise HTTPException(404)
    return start(p, f"{config.PUBLIC_URL}/auth/oidc/{provider}/callback",
                 {"key": provider, "next": auth.safe_next(next)})


@router.get("/auth/oidc/{provider}/callback", dependencies=[Depends(auth.rate_limited)])
def callback(provider: str, request: Request, session: Session = Depends(db.get_session)):
    from cryptography.fernet import InvalidToken
    p = providers().get(provider)
    if p is None:
        raise HTTPException(404)
    try:
        flow = read_flow(request, provider)
        claims = finish(p, f"{config.PUBLIC_URL}/auth/oidc/{provider}/callback", request, flow)
    except (InvalidToken, ValueError, KeyError, httpx.HTTPError, jwt.PyJWTError, HTTPException):
        log.warning("OIDC sign-in rejected for provider %s", provider)
        return auth._login_error("Inloggen mislukt: ongeldige of verlopen providerrespons")
    from . import private_instance
    if (private_instance.enabled() and
            not private_instance.admitted(session, p.issuer, claims["sub"], claims["email"], flow["next"])):
        return auth._login_error("Geen toegang tot deze privé-instance; vraag de eigenaar om een uitnodiging")
    user = identities.find(session, p.issuer, claims["sub"])
    if user is None:
        if not social_login.admitted(session, p.issuer, claims["sub"], claims["email"], flow["next"]):
            return auth._login_error("Geen toegang; vraag een uitnodigingslink aan een projecteigenaar")
        user = auth._upsert_user(session, claims["sub"], p.issuer, claims["email"], claims.get("name", ""))
    else:
        user = auth._upsert_user(session, user.oid, user.tid, claims["email"], claims.get("name", ""))
    identities.attach(session, user, p.issuer, claims["sub"])
    response = auth._signed_in(session, user, {"tb_next": flow["next"]})
    response.delete_cookie(COOKIE)
    return response
