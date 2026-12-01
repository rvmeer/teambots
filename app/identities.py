"""Provider identities alongside the legacy oid/tid, preserving every existing user and membership."""
from fastapi import HTTPException
from sqlmodel import Session, select

from . import db

GOOGLE = "https://accounts.google.com"
GITHUB = "https://github.com"


def find(session: Session, issuer: str, subject: str) -> db.User | None:
    row = session.exec(select(db.FederatedIdentity).where(
        db.FederatedIdentity.issuer == issuer, db.FederatedIdentity.subject == subject)).first()
    if row:
        return session.get(db.User, row.user_id)
    # These providers used their stable subject already; no email-based migration.
    legacy = {GOOGLE: "google", GITHUB: "github"}.get(issuer)
    if legacy:
        return session.exec(select(db.User).where(db.User.tid == legacy, db.User.oid == subject)).first()
    return None


def attach(session: Session, user: db.User, issuer: str, subject: str) -> None:
    found = find(session, issuer, subject)
    if found and found.id != user.id:
        raise HTTPException(409, "Deze provider-identiteit hoort al bij een ander account")
    row = session.exec(select(db.FederatedIdentity).where(
        db.FederatedIdentity.issuer == issuer, db.FederatedIdentity.subject == subject)).first()
    if row is None:
        session.add(db.FederatedIdentity(user_id=user.id, issuer=issuer, subject=subject))
        session.commit()
