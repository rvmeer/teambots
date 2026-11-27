"""Personal API keys for the MCP server: create, list and revoke them in the app, check them on every MCP request.

A key looks like `tbk_<43 random characters>`. Only an HMAC-SHA256 of it is stored, with a pepper from Key Vault
(`teambots-mcp-key-pepper`), so the database alone is not enough to use or recognise a key. The key itself is shown
once, when it is made. Every key has a scope (read, or write which includes read), an expiry date (at most a year)
and can be revoked; a revoked or expired key never works again.

Managing keys needs the normal sign-in (session cookie): a key can not make or list keys.
"""
import hashlib
import hmac
import secrets
from datetime import timedelta
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from .. import db
from ..auth import current_user
from ..secrets import get_secret

PREFIX = "tbk_"
SCOPES = ("read", "write")
DEFAULT_DAYS, MAX_DAYS = 90, 365
MAX_ACTIVE = 20  # per person

router = APIRouter(prefix="/api/me/api-keys")


@lru_cache(maxsize=1)
def _pepper() -> bytes:
    pepper = get_secret("teambots-mcp-key-pepper")
    if len(pepper) < 32:
        raise RuntimeError("teambots-mcp-key-pepper ontbreekt of is korter dan 32 tekens")
    return pepper.encode()


def configured() -> bool:
    try:
        _pepper()
        return True
    except Exception:  # noqa: BLE001 - no Key Vault, no secret: the MCP server stays off
        return False


def key_hash(key: str) -> str:
    return hmac.new(_pepper(), key.encode(), hashlib.sha256).hexdigest()


def allows(key_scope: str, needed: str) -> bool:
    """write includes read."""
    return needed == "read" or key_scope == "write"


def lookup(session: Session, key: str) -> db.ApiKey | None:
    """The active key row for this key, or None (unknown, revoked or expired)."""
    if not key.startswith(PREFIX) or len(key) > 200:
        return None
    row = session.exec(select(db.ApiKey).where(db.ApiKey.key_hash == key_hash(key))).first()
    if row is None or row.revoked_at is not None or db.naive_utc(row.expires_at) <= db.naive_utc(db.now()):
        return None
    return row


def key_out(k: db.ApiKey) -> dict:
    expired = db.naive_utc(k.expires_at) <= db.naive_utc(db.now())
    return {"id": k.id, "name": k.name, "prefix": k.prefix, "scope": k.scope, "created_at": db.iso_z(k.created_at),
            "expires_at": db.iso_z(k.expires_at), "revoked_at": db.iso_z(k.revoked_at),
            "last_used_at": db.iso_z(k.last_used_at),
            "status": "revoked" if k.revoked_at else "expired" if expired else "active"}


class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80, description="What the key is for, e.g. 'Grok in de auto'")
    scope: Literal["read", "write"] = "read"
    expires_days: int = Field(DEFAULT_DAYS, ge=1, le=MAX_DAYS)


@router.get("")
def list_keys(user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    rows = session.exec(select(db.ApiKey).where(db.ApiKey.user_id == user.id).order_by(db.ApiKey.id.desc())).all()
    return [key_out(k) for k in rows]


@router.post("")
def create_key(body: KeyIn, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    if not configured():
        raise HTTPException(503, "De MCP-server is niet ingericht (teambots-mcp-key-pepper ontbreekt)")
    active = [k for k in session.exec(select(db.ApiKey).where(db.ApiKey.user_id == user.id,
                                                              db.ApiKey.revoked_at == None)).all()  # noqa: E711
              if db.naive_utc(k.expires_at) > db.naive_utc(db.now())]
    if len(active) >= MAX_ACTIVE:
        raise HTTPException(409, f"Je hebt al {MAX_ACTIVE} actieve keys; trek er eerst een in")
    key = PREFIX + secrets.token_urlsafe(32)
    row = db.ApiKey(user_id=user.id, name=body.name.strip(), prefix=key[:len(PREFIX) + 6], key_hash=key_hash(key),
                    scope=body.scope, expires_at=db.now() + timedelta(days=body.expires_days))
    session.add(row)
    session.commit()
    session.refresh(row)
    return {**key_out(row), "key": key, "note": "Bewaar deze key nu: hij wordt niet nog eens getoond."}


@router.delete("/{key_id}")
def revoke_key(key_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    row = session.get(db.ApiKey, key_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "Key niet gevonden")
    if row.revoked_at is None:
        row.revoked_at = db.now()
        session.add(row)
        session.commit()
        session.refresh(row)
    return key_out(row)
