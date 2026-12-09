"""Private-instance policy and owner data management.

TEAMBOTS_PROFILE=private opts in. TB_PRIVATE_OWNER is an exact, provider-verified
email address, never an admin list or a wildcard. TB_PRIVATE_MAX_PROJECTS defaults
to five; coding always has one instance-wide slot. Existing idle stopping applies.

The export contains database rows (encrypted fields remain encrypted) and project
workspaces, not deployment configuration, credential directories or symlinks.
Deletion clears only the configured, dedicated SQLite database's application
tables and known project workspaces. Infrastructure/credential volumes must still
be removed by the hosting operator; no Docker-wide prune or DATA_DIR removal.
"""
import base64
import fcntl
import io
import json
import os
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import delete, text
from sqlmodel import Session, SQLModel, select

from . import config, db
from .auth import current_user
from .sandbox import get_sandbox

router = APIRouter(prefix="/api/private-instance", tags=["private-instance"])
EXPORT_MAX_BYTES = 256 * 1024 * 1024
EXCLUDED_NAMES = {".secrets", ".env", ".ssh", ".azure", ".aws", ".config", ".copilot", ".credentials.json",
                  ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", ".gitconfig",
                  ".docker", ".kube", ".gnupg"}


def enabled() -> bool:
    return os.environ.get("TEAMBOTS_PROFILE", "").strip().lower() == "private"


def owner_email() -> str:
    return os.environ.get("TB_PRIVATE_OWNER", "").strip().lower()


def is_owner(user: db.User) -> bool:
    return bool(owner_email() and user.email.lower() == owner_email())


def deleted() -> bool:
    marker = Path(config.DATA_DIR) / ".private-deleted"
    return marker.exists() or marker.is_symlink()


def require_owner(user: db.User = Depends(current_user)) -> db.User:
    if not enabled():
        raise HTTPException(404, "Geen privé-instance")
    if not is_owner(user):
        raise HTTPException(403, "Alleen de eigenaar van deze privé-instance mag dit")
    if deleted():
        raise HTTPException(410, "Deze privé-instance is verwijderd")
    return user


def max_projects() -> int:
    try:
        value = int(os.environ.get("TB_PRIVATE_MAX_PROJECTS", "5"))
        if value > 0:
            return value
    except ValueError:
        pass
    raise HTTPException(503, "TB_PRIVATE_MAX_PROJECTS moet een positief geheel getal zijn")


@contextmanager
def instance_lock(name: str):
    """The data directory is shared by the instance's app workers."""
    path = Path(config.DATA_DIR) / name
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise HTTPException(409, "Deze privé-instance is bezig; probeer opnieuw") from None
    try:
        yield
    finally:
        os.close(fd)


@contextmanager
def project_creation(session: Session):
    if not enabled():
        yield
        return
    with instance_lock(".private-instance.lock"):
        if deleted():
            raise HTTPException(410, "Deze privé-instance is verwijderd")
        # End any read transaction before counting inside the cross-worker lock.
        session.commit()
        active = session.exec(select(db.Project.id).where(db.Project.archived_at == None)).all()  # noqa: E711
        if len(active) >= max_projects():
            raise HTTPException(409, "Maximum aantal actieve projecten voor deze privé-instance bereikt")
        yield


def admitted(session: Session, provider: str, sub: str, email: str, next: str = "/") -> bool:
    """Call only after the provider has verified the identity and email address."""
    if not enabled() or deleted() or not owner_email():
        return False
    if email.lower() == owner_email():
        return True
    owners = select(db.User.id).where(db.User.email == owner_email())
    code = (parse_qs(urlsplit(next).query).get("invite") or [""])[0]
    invite = session.exec(select(db.Invite).join(db.Project, db.Project.id == db.Invite.project_id).where(
        db.Invite.code == code, db.Invite.created_by.in_(owners),
        db.Invite.revoked_at == None, db.Project.archived_at == None)).first() if code else None  # noqa: E711
    if invite:
        return True
    from . import identities
    known = identities.find(session, provider, sub) or session.exec(
        select(db.User).where(db.User.oid == sub, db.User.tid == provider)).first()
    if known is None:
        return False
    return session.exec(select(db.Membership.id).join(
        db.Project, db.Project.id == db.Membership.project_id).where(
        db.Membership.user_id == known.id, db.Membership.removed_at == None,  # noqa: E711
        db.Project.archived_at == None, db.Membership.project_id.in_(  # noqa: E711
            select(db.Invite.project_id).where(db.Invite.created_by.in_(owners),
                                              db.Invite.revoked_at == None)))).first() is not None  # noqa: E711


def _tables():
    # Never enumerate/drop arbitrary database tables, including operator-owned tables.
    names = {model.__table__.name for model in vars(db).values()
             if isinstance(model, type) and issubclass(model, SQLModel) and hasattr(model, "__table__")}
    return [t for t in SQLModel.metadata.sorted_tables if t.name in names]


def _idle(session: Session) -> None:
    if session.exec(select(db.Turn.id).where(db.Turn.status.in_(db.LIVE_TURN))).first() is not None:
        raise HTTPException(409, "Stop eerst alle bots voordat je de privé-instance exporteert of verwijdert")


def _check_storage(project_id: int) -> None:
    if config.SANDBOX_BACKEND != "local":
        return
    root = Path(config.DATA_DIR).resolve()
    directory = Path(config.DATA_DIR) / "workspaces"
    workspace = directory / f"p{int(project_id)}"
    if directory.is_symlink() or workspace.is_symlink() or workspace.resolve().parent != root / "workspaces":
        raise HTTPException(409, "Projectopslag mag geen symlink buiten de instance zijn")


# Runs with the sandbox workspace as cwd, never with the app's DATA_DIR or host root.
# No symlinks/special files are exported. Credentials are excluded at every depth.
_EXPORT_WORKSPACE = r"""
import base64, io, json, os, stat, sys, zipfile
excluded, limit = json.loads(sys.argv[1]), int(sys.argv[2])
out, total = io.BytesIO(), 0
def walk(fd, prefix, archive):
    global total
    for name in sorted(os.listdir(fd)):
        if (name in excluded or name.startswith(".env.") or name.endswith(".env") or "\\" in name or
                (prefix.endswith(".git/") and name in ("config", "config.worktree"))):
            continue
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        path = prefix + name
        if stat.S_ISDIR(info.st_mode):
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            try: walk(child, path + "/", archive)
            finally: os.close(child)
        elif stat.S_ISREG(info.st_mode):
            if info.st_nlink > 1:
                continue
            child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            try:
                opened = os.fstat(child)
                if not stat.S_ISREG(opened.st_mode) or opened.st_nlink > 1:
                    raise ValueError("not a private regular file")
                with os.fdopen(child, "rb", closefd=False) as source:
                    data = source.read(limit - total + 1)
                total += len(data)
                if total > limit: raise ValueError("export too large")
                archive.writestr(path, data)
            finally: os.close(child)
root = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive: walk(root, "", archive)
finally: os.close(root)
print(base64.b64encode(out.getvalue()).decode())
"""

_DELETE_WORKSPACE = r"""
import os, shutil
for name in os.listdir("."):
    if os.path.isdir(name) and not os.path.islink(name):
        shutil.rmtree(name)
    else:
        os.unlink(name)
"""


@router.get("")
def status(user: db.User = Depends(require_owner)):
    return {"profile": "private", "max_projects": max_projects(), "max_parallel_coding": 1,
            "delete_confirmation": "DELETE PRIVATE INSTANCE"}


@router.get("/export")
async def export_instance(user: db.User = Depends(require_owner), session: Session = Depends(db.get_session)):
    with instance_lock(".private-instance.lock"):
        _idle(session)
        projects = session.exec(select(db.Project)).all()
        snapshot = {table.name: [dict(row) for row in session.execute(select(table)).mappings()]
                    for table in _tables()}
        encoded = json.dumps(jsonable_encoder(snapshot), ensure_ascii=False).encode()
        if len(encoded) > EXPORT_MAX_BYTES:
            raise HTTPException(413, "Instance te groot voor een export")
        output, used = io.BytesIO(), len(encoded)
        sandbox = get_sandbox()
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            archive.writestr("database.json", encoded)
            for project in projects:
                _check_storage(project.id)
                try:
                    result = await sandbox.run(project.id, [
                        "python3", "-c", _EXPORT_WORKSPACE, json.dumps(sorted(EXCLUDED_NAMES)),
                        str(EXPORT_MAX_BYTES - used)], None, {}, 120)
                except Exception:
                    raise HTTPException(503, "Projectopslag is niet bereikbaar voor export") from None
                if result.exit_code or result.timed_out:
                    raise HTTPException(503, "Projectopslag kon niet volledig worden geëxporteerd")
                try:
                    with ZipFile(io.BytesIO(base64.b64decode(result.output.strip(), validate=True))) as files:
                        for item in files.infolist():
                            if (item.filename.startswith("/") or "\\" in item.filename or
                                    ".." in item.filename.split("/")):
                                raise ValueError("unsafe archive entry")
                            used += item.file_size
                            if used > EXPORT_MAX_BYTES:
                                raise HTTPException(413, "Instance te groot voor een export")
                            archive.writestr(f"workspaces/p{project.id}/{item.filename}", files.read(item))
                except (ValueError, OSError, BadZipFile):
                    raise HTTPException(503, "Projectopslag gaf een ongeldige export") from None
            archive.writestr("manifest.json", json.dumps({
                "format": 1, "encrypted_fields": "unchanged; encryption key not included",
                "excluded": sorted(EXCLUDED_NAMES) + [
                    "symlinks", "hardlinks", ".git/config", ".git/config.worktree",
                    "deployment configuration", "credential volumes"],
                "infrastructure": "not included"}))
        return Response(output.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="teambots-private-instance.zip"',
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


class DeleteIn(BaseModel):
    confirmation: str


def _deletion_database(session: Session) -> None:
    engine = session.get_bind()
    root = Path(config.DATA_DIR).absolute()
    database = engine.url.database
    if (engine.dialect.name != "sqlite" or not database or
            root.is_symlink() or root.resolve() in (Path("/"), Path.cwd(), Path.home()) or
            Path(database).is_symlink() or Path(database).resolve() != root.resolve() / "teambots.db"):
        raise HTTPException(409, "Verwijderen vereist een eigen SQLite teambots.db direct in TB_DATA_DIR")


@router.delete("")
async def delete_instance(body: DeleteIn, user: db.User = Depends(require_owner),
                          session: Session = Depends(db.get_session)):
    if body.confirmation != "DELETE PRIVATE INSTANCE":
        raise HTTPException(400, "Bevestig expliciet met DELETE PRIVATE INSTANCE")
    _deletion_database(session)
    with instance_lock(".private-instance.lock"):
        _idle(session)
        projects = session.exec(select(db.Project)).all()
        for project in projects:
            _check_storage(project.id)
        # Archive first: failure is recoverable, but no normal request may recreate files.
        for project in projects:
            project.archived_at = db.now()
            session.add(project)
        session.commit()
        sandbox = get_sandbox()
        try:
            for project in projects:
                await sandbox.set_ssh_keys(project.id, [])
                result = await sandbox.run(project.id, ["python3", "-c", _DELETE_WORKSPACE], None, {}, 120)
                if result.exit_code or result.timed_out:
                    raise RuntimeError("workspace cleanup failed")
                await sandbox.stop(project.id)
        except Exception:
            raise HTTPException(503, "Opslag niet volledig verwijderd; projecten zijn gearchiveerd. Probeer opnieuw") from None
        session.execute(text("PRAGMA secure_delete=ON"))
        session.execute(text("PRAGMA defer_foreign_keys=ON"))
        for table in reversed(_tables()):
            session.execute(delete(table))
        session.commit()
        # Leave configuration and unrelated files/tables untouched, including the DB file itself.
        marker = Path(config.DATA_DIR) / ".private-deleted"
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        from . import auth
        auth._token_cache.clear()
        auth._redeemed.clear()
        return {"ok": True, "infrastructure_deleted": False,
                "detail": "Applicatiegegevens verwijderd; laat de beheerder containers, credentialvolumes en hosting verwijderen"}
