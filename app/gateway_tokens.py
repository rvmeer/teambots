"""Short-lived, audience-bound gateway assertions; instances retain all authorization decisions."""
import hashlib
import json
import logging
import os
import time
from functools import lru_cache

import httpx
import jwt
from fastapi import HTTPException, Request
from sqlmodel import Session

from . import config, db, identities, oidc
from .secrets import get_secret

log = logging.getLogger(__name__)


def trusted_gateways() -> dict[str, str]:
    raw = json.loads(os.environ.get("TB_TRUSTED_GATEWAYS", "[]"))
    if not isinstance(raw, list):
        raise ValueError("TB_TRUSTED_GATEWAYS vereist een lijst met issuer en jwks_url")
    result = {}
    for row in raw:
        if not isinstance(row, dict) or set(row) != {"issuer", "jwks_url"}:
            raise ValueError("Elke vertrouwde instance vereist issuer en jwks_url")
        issuer, url = oidc.https_url(row["issuer"]), oidc.https_url(row["jwks_url"])
        if issuer in result or issuer.endswith("/") or issuer == config.PUBLIC_URL:
            raise ValueError("Vertrouwde issuers moeten uniek zijn, zonder eindslash, en niet deze instance")
        result[issuer] = url
    return result


def signing_key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
    key = serialization.load_pem_private_key(get_secret("teambots-gateway-signing-key").encode(), password=None)
    if not isinstance(key, RSAPrivateKey) or key.key_size < 2048:
        raise ValueError("Gateway vereist een RSA-sleutel van minstens 2048 bits")
    return key


def jwks(key=None) -> dict:
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk((key or signing_key()).public_key()))
    public.update(kid=hashlib.sha256(public["n"].encode()).hexdigest()[:24], use="sig", alg="RS256")
    return {"keys": [public]}


def issue(account: db.LinkedAccount, audience: str, *, delegation: dict | None = None) -> str:
    now = int(time.time())
    key = signing_key()
    return jwt.encode({"iss": config.PUBLIC_URL, "sub": account.subject, "aud": audience, "iat": now,
                       "exp": now + 60, "account_issuer": account.issuer, **(delegation or {})},
                      key, algorithm="RS256", headers={"kid": jwks(key)["keys"][0]["kid"]})


@lru_cache(maxsize=8)
def _trusted_keys(url: str, bucket: int) -> dict:
    oidc.https_url(url)
    with httpx.Client(timeout=5, follow_redirects=False) as c:
        r = c.get(url)
        r.raise_for_status()
    return r.json()


def instance_user(request: Request, session: Session) -> db.User:
    trusted = trusted_gateways()
    if not trusted and os.environ.get("TEAMBOTS_GATEWAY_TRUST") != "on":
        raise HTTPException(401, "Deze instance vertrouwt geen voordeur")
    issuer = os.environ.get("TB_GATEWAY_ISSUER", "")
    audience = os.environ.get("TB_INSTANCE_ID", "")
    url = os.environ.get("TB_GATEWAY_JWKS_URL", "")
    token = request.headers["authorization"][7:]
    if "TB_TRUSTED_GATEWAYS" in os.environ:
        # The unverified issuer selects only an operator-configured key set, never a request-supplied URL.
        try:
            issuer = jwt.decode(token, options={"verify_signature": False})["iss"]
            url = trusted[issuer]
        except (KeyError, TypeError, jwt.PyJWTError):
            log.warning("federation authentication rejected: unknown issuer")
            raise HTTPException(401, "Onbekende thuisinstance") from None
    if not issuer or not audience or not url:
        raise HTTPException(503, "Gateway-vertrouwen is onvolledig ingesteld")
    try:
        claims = oidc.verify(token, _trusted_keys(url, int(time.time() // 300)),
                             issuer=issuer, audience=audience)
        if claims["aud"] != audience or not isinstance(claims.get("account_issuer"), str):
            raise ValueError("Assertion vereist exact één instance en een accountprovider")
        if claims["exp"] - claims["iat"] > 60 or claims["exp"] <= claims["iat"]:
            raise ValueError("Assertion is te lang geldig")
        # A local identity must exist already. Never provision or grant admin rights from an asserted email.
        user = identities.find(session, claims["account_issuer"], claims["sub"])
    except httpx.HTTPError as e:
        raise HTTPException(503, "De vertrouwde gateway-sleutels zijn niet bereikbaar") from e
    except (ValueError, KeyError, TypeError, jwt.PyJWTError) as e:
        log.warning("federation authentication rejected issuer=%s error=%s", issuer, type(e).__name__)
        raise HTTPException(401, "Ongeldige gateway-identiteit") from e
    if user is None:
        raise HTTPException(403, "Log eerst rechtstreeks in bij deze organisatie met hetzelfde account")
    if "TB_TRUSTED_GATEWAYS" in os.environ:
        from sqlmodel import select
        grant = session.exec(select(db.GatewayGrant).where(
            db.GatewayGrant.user_id == user.id, db.GatewayGrant.issuer == issuer)).first()
        if grant is None or not grant.enabled:
            log.warning("federation authentication rejected: grant absent user=%s issuer=%s", user.id, issuer)
            raise HTTPException(403, "Sta deze thuisinstance eerst rechtstreeks toe bij Toegang van andere instances")
    if claims.get("purpose") is not None:
        if claims["purpose"] != "remote_chat" or request.url.path != "/api/federation/chat" or request.method != "POST":
            raise HTTPException(403, "Dit token is alleen voor de goedgekeurde chatactie")
    from . import social_login
    allowed = {p.issuer for p in oidc.providers().values()}
    if "google" in social_login.enabled():
        allowed.add(identities.GOOGLE)
    if "github" in social_login.enabled():
        allowed.add(identities.GITHUB)
    if config.CLIENT_ID and config.TENANT_ID:
        allowed.update((f"https://login.microsoftonline.com/{user.tid}/v2.0",
                        f"https://sts.windows.net/{user.tid}/"))
    if claims["account_issuer"] not in allowed:
        raise HTTPException(403, "De accountprovider is niet ingesteld op deze instance")
    request.state.federation = claims
    log.info("federation authentication accepted user=%s issuer=%s purpose=%s",
             user.id, issuer, claims.get("purpose", "browser"))
    return user
