"""Markdown documents on the project's computer: list, read and save them from the app.

Any `.md` under /workspace can be opened. Saving checks the version (sha256 of the content) the editor
started from, so a change by a bot or a colleague in the meantime is never silently overwritten.
Files in /workspace/repos/<repo> (the main checkouts) are read-only here; editing them goes through a
worktree (see docs/superpowers/specs/2026-11-26-md-editor-design.md).
"""
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from .. import access, db, events
from ..auth import current_user
from ..sandbox import get_sandbox
from ..sandbox.base import clean_path
from ..tools import workspace_path

router = APIRouter(prefix="/api")
MAX_BYTES = 1_000_000
MAX_FILES = 2000
READONLY_ROOTS = ("repos/",)

# Runs inside the project computer (cwd = /workspace): every .md file, skipping hidden and bulky folders.
_LIST = r'''
import json, os, sys
skip = {"node_modules", "__pycache__", "venv", ".venv", "dist", "build", "site-packages"}
limit, out = int(sys.argv[1]), []
for root, dirs, files in os.walk(".", followlinks=False):
    dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in skip)
    if root.count(os.sep) > 8:
        dirs[:] = []
    for f in sorted(files):
        if f.lower().endswith(".md") and not f.startswith("."):
            p = os.path.join(root, f)
            if os.path.isfile(p) and not os.path.islink(p):
                out.append([os.path.relpath(p, "."), os.path.getsize(p)])
                if len(out) >= limit:
                    print(json.dumps(out)); sys.exit(0)
print(json.dumps(out))
'''


def version_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def doc_path(path: str) -> str:
    """A workspace-relative path to a .md file, outside .git."""
    try:
        p = clean_path(workspace_path(path))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not p.lower().endswith(".md") or ".git" in p.split("/"):
        raise HTTPException(400, "Alleen .md-bestanden buiten .git")
    return p


def readonly(path: str) -> bool:
    return path.startswith(READONLY_ROOTS)


async def _read(project_id: int, path: str) -> bytes:
    try:
        data = await get_sandbox().read_file(project_id, path)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "Bestand niet gevonden")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Bestand is groter dan 1 MB")
    return data


def _text(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(415, "Geen UTF-8-tekst")


def doc_out(path: str, data: bytes) -> dict:
    return {"path": path, "text": _text(data), "version": version_of(data), "readonly": readonly(path)}


@router.get("/projects/{project_id}/docs")
async def list_docs(project_id: int, user: db.User = Depends(current_user),
                    session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    r = await get_sandbox().run(project_id, ["python3", "-c", _LIST, str(MAX_FILES)], None, {}, 30)
    try:
        rows = json.loads(r.output.strip().splitlines()[-1]) if r.exit_code == 0 else []
    except (ValueError, IndexError):
        rows = []
    return [{"path": p, "size": s, "readonly": readonly(p)} for p, s in rows]


@router.get("/projects/{project_id}/doc")
async def read_doc(project_id: int, path: str, user: db.User = Depends(current_user),
                   session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    p = doc_path(path)
    return doc_out(p, await _read(project_id, p))


class DocIn(BaseModel):
    text: str
    base_version: str | None = None  # None: a new file, it must not exist yet
    force: bool = False


@router.put("/projects/{project_id}/doc")
async def save_doc(project_id: int, path: str, body: DocIn, user: db.User = Depends(current_user),
                   session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    p = doc_path(path)
    if readonly(p):
        raise HTTPException(403, "Bestanden in /workspace/repos zijn hier alleen te lezen; bewerk ze in een worktree")
    data = body.text.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Bestand is groter dan 1 MB")
    sandbox = get_sandbox()
    try:
        current = await sandbox.read_file(project_id, p)
    except FileNotFoundError:
        current = None
    except ValueError as e:
        raise HTTPException(400, str(e))
    current_version = version_of(current) if current is not None else None
    if not body.force and current_version != body.base_version:
        raise HTTPException(409, {"message": "Het bestand is intussen gewijzigd", "version": current_version,
                                  "text": current.decode("utf-8", "replace") if current is not None else None})
    try:
        await sandbox.write_file(project_id, p, data)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(400, f"Opslaan lukte niet: {e}")
    version = version_of(data)
    events.publish(project_id, {"type": "doc", "path": p, "version": version})
    return {"path": p, "version": version, "readonly": False}
