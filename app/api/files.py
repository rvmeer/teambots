"""Files people upload to a project: /workspace/uploads on the project's computer."""
import mimetypes
import os
import re
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import Response
from sqlmodel import Session

from .. import access, config, db, events
from ..auth import current_user
from ..sandbox import get_sandbox
from ..tools import IMAGE_TYPES, workspace_path

router = APIRouter(prefix="/api")
UPLOADS = "uploads"
INLINE_TYPES = IMAGE_TYPES


def safe_upload_name(name: str, existing: set[str]) -> str:
    base = os.path.basename((name or "").replace("\\", "/")).strip()
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .") or "bestand"
    if base not in existing:
        return base
    stem, ext = os.path.splitext(base)
    n = 2
    while f"{stem} ({n}){ext}" in existing:
        n += 1
    return f"{stem} ({n}){ext}"


def _check_name(name: str) -> str:
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise HTTPException(400, "Ongeldige bestandsnaam")
    return name


async def _names(project_id: int) -> list[dict]:
    entries = await get_sandbox().list_files(project_id, UPLOADS)
    return [{"name": os.path.basename(e.path), "size": e.size} for e in entries if not e.is_dir]


@router.get("/projects/{project_id}/files")
async def list_files(project_id: int, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    return await _names(project_id)


@router.post("/projects/{project_id}/files")
async def upload(project_id: int, file: UploadFile, user: db.User = Depends(current_user),
                 session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    limit = config.MAX_UPLOAD_MB * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"Bestand is groter dan {config.MAX_UPLOAD_MB} MB")
    name = safe_upload_name(file.filename or "", {f["name"] for f in await _names(project_id)})
    await get_sandbox().write_file(project_id, f"{UPLOADS}/{name}", data)
    events.publish(project_id, {"type": "files"})
    return {"name": name, "size": len(data), "path": f"{UPLOADS}/{name}"}


@router.get("/projects/{project_id}/files/{name}")
async def download(project_id: int, name: str, user: db.User = Depends(current_user),
                   session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    try:
        data = await get_sandbox().read_file(project_id, f"{UPLOADS}/{_check_name(name)}")
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "Bestand niet gevonden")
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    disposition = "inline" if ctype in INLINE_TYPES else "attachment"
    if ctype not in INLINE_TYPES:
        ctype = "application/octet-stream"  # never render an uploaded file as a page of the app
    return Response(data, media_type=ctype, headers={
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(name)}",
        "X-Content-Type-Options": "nosniff"})


@router.delete("/projects/{project_id}/files/{name}")
async def delete(project_id: int, name: str, user: db.User = Depends(current_user),
                 session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    try:
        await get_sandbox().delete_file(project_id, f"{UPLOADS}/{_check_name(name)}")
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "Bestand niet gevonden")
    events.publish(project_id, {"type": "files"})
    return {"ok": True}


@router.get("/projects/{project_id}/workspace")
async def workspace_image(project_id: int, path: str, user: db.User = Depends(current_user),
                          session: Session = Depends(db.get_session)):
    """An image anywhere in /workspace, for `![...](/workspace/...)` in chat messages. Images only."""
    access.member_project(session, user, project_id)
    path = workspace_path(path)
    ctype = mimetypes.guess_type(path)[0]
    if ctype not in IMAGE_TYPES:
        raise HTTPException(415, "Alleen PNG, JPG, GIF en WebP")
    try:
        data = await get_sandbox().read_file(project_id, path)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "Bestand niet gevonden")
    return Response(data, media_type=ctype, headers={"X-Content-Type-Options": "nosniff",
                                                     "Cache-Control": "private, max-age=60"})
