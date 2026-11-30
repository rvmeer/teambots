"""SSH keys of members for the project computer, so people can open it in VS Code (Remote-SSH).

Every member adds their own public keys in the project settings. The app writes the keys of all current members,
through sandboxd, into the project's volume `tb-p<id>-ssh`; the computer mounts it read-only at /etc/tb-ssh, so a
bot can not add a key. sshd runs as user bot (sandbox/tb-sshd). See docs/decisions/028-vscode-via-ssh.md.
"""
import base64
import binascii
import hashlib
import logging
import re
import struct

from sqlmodel import Session, select

from . import access, db
from .sandbox.base import SSH_KEY_TYPES

log = logging.getLogger(__name__)

MAX_PER_MEMBER = 5
LABEL = re.compile(r"[^A-Za-z0-9._@-]+")


def parse(text: str) -> tuple[str, str, str]:
    """A public key as pasted from ~/.ssh/id_ed25519.pub: returns (key "<type> <base64>", comment, fingerprint).
    Refuses options (command=, from=...), private keys, other types and a blob that does not match its type."""
    parts = (text or "").strip().split()
    if len(parts) < 2 or parts[0] not in SSH_KEY_TYPES:
        raise ValueError("Plak een publieke sleutel, zoals de inhoud van ~/.ssh/id_ed25519.pub "
                         f"(soorten: {', '.join(t for t in SSH_KEY_TYPES if '@' not in t)})")
    kind, b64 = parts[0], parts[1]
    try:
        blob = base64.b64decode(b64, validate=True)
        (n,) = struct.unpack(">I", blob[:4])
        inner = blob[4:4 + n].decode()
    except (binascii.Error, struct.error, UnicodeDecodeError):
        raise ValueError("De sleutel is beschadigd (geen geldige base64)")
    if inner != kind or len(blob) > 3000:
        raise ValueError("De sleutel is beschadigd (soort klopt niet)")
    if kind == "ssh-rsa" and len(blob) < 270:  # e, n of 2048 bits and more
        raise ValueError("RSA-sleutels moeten minstens 2048 bits zijn; liever ed25519")
    fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
    return f"{kind} {b64}", " ".join(parts[2:])[:80], fp


def label(text: str) -> str:
    return LABEL.sub("-", text.strip())[:40].strip("-")


def lines(session: Session, project_id: int) -> list[str]:
    """authorized_keys lines of the current members; the comment says whose key it is."""
    members = {m.user_id: m for m in access._active_members(session, project_id)}
    rows = session.exec(select(db.SshKey).where(db.SshKey.project_id == project_id).order_by(db.SshKey.id)).all()
    out = []
    for k in rows:
        m = members.get(k.user_id)
        if m is not None:
            out.append(f"{k.key} tb-{label(m.handle) or f'u{k.user_id}'}-k{k.id}")
    return out


async def sync(session: Session, project: db.Project) -> None:
    """Write the current keys to the project computer and remember its host key. Raises when sandboxd fails."""
    from .sandbox import get_sandbox
    r = await get_sandbox().set_ssh_keys(project.id, lines(session, project.id))
    host = (r or {}).get("host_key", "")
    if host and host != project.ssh_host_key:
        project.ssh_host_key = host
        session.add(project)


async def sync_quietly(session: Session, project: db.Project) -> None:
    """sync for a change that must go on anyway (a member leaves); a failure is logged."""
    try:
        await sync(session, project)
        session.commit()
    except Exception:
        log.exception("could not update the SSH keys of project %s", project.id)
