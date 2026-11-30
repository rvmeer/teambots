"""Files people upload to a project: /workspace/uploads on the project's computer."""
import base64
import binascii
import hashlib
import mimetypes
import os
import re
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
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
        data = await get_sandbox().read_file(project_id, f"{UPLOADS}/{_check_name(name)}", shared=True)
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
        data = await get_sandbox().read_file(project_id, path, shared=True)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "Bestand niet gevonden")
    return Response(data, media_type=ctype, headers={"X-Content-Type-Options": "nosniff",
                                                     "Cache-Control": "private, max-age=60"})


# ---------------------------------------------------------------- draw.io diagrams
# The self-hosted draw.io editor (docker-compose.yml) runs in an iframe in the browser; it never touches
# /workspace itself. The app reads the diagram here, hands it to the editor, and writes back what it saves,
# with a PNG next to it so `![..](/workspace/x.png)` in the chat shows the new version. The ETag/If-Match
# pair stops a save from silently overwriting what a bot (or someone else) changed in the meantime.
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _diagram_path(path: str) -> str:
    path = workspace_path(path)
    if not path.lower().endswith(".drawio") or len(path) <= len(".drawio"):
        raise HTTPException(415, "Alleen .drawio-bestanden")
    return path


def _etag(data: bytes) -> str:
    return '"' + hashlib.sha256(data).hexdigest()[:32] + '"'


def _same_version(tag: str | None, data: bytes) -> bool:
    """Whether an ETag from the browser names this content. Caddy's `encode gzip` rewrites the ETag of a compressed
    response ("abc" -> "abc-gzip"), so the browser sends that back: ignore W/ and the encoding suffix."""
    tag = (tag or "").strip().removeprefix("W/")
    tag = re.sub(r'-(gzip|zstd|br|deflate)"$', '"', tag)
    return tag == _etag(data)


async def _read_or_none(project_id: int, path: str) -> bytes | None:
    try:
        return await get_sandbox().read_file(project_id, path, shared=True)
    except FileNotFoundError:
        return None
    except ValueError:
        raise HTTPException(404, "Bestand niet gevonden")


@router.get("/projects/{project_id}/diagram")
async def read_diagram(project_id: int, path: str, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session), if_none_match: str | None = Header(None)):
    """A .drawio file anywhere in /workspace, for the editor. Its ETag goes back with the save; the open editor
    asks with If-None-Match every few seconds whether someone else saved a newer version (304 if not)."""
    access.member_project(session, user, project_id)
    path = _diagram_path(path)
    data = await _read_or_none(project_id, path)
    if data is None:
        raise HTTPException(404, "Bestand niet gevonden")
    if _same_version(if_none_match, data):
        return Response(status_code=304, headers={"ETag": if_none_match, "Cache-Control": "no-store"})
    return Response(data, media_type="text/plain; charset=utf-8",
                    headers={"ETag": _etag(data), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


class DiagramSave(BaseModel):
    xml: str
    png: str | None = None  # base64, without the data: prefix


@router.put("/projects/{project_id}/diagram")
async def save_diagram(project_id: int, path: str, body: DiagramSave, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session),
                       if_match: str | None = Header(None), if_none_match: str | None = Header(None)):
    """Save a diagram from the editor. If-Match: the ETag it was opened with; If-None-Match: * for a new one."""
    access.member_project(session, user, project_id)
    path = _diagram_path(path)
    if not if_match and if_none_match != "*":
        raise HTTPException(428, "If-Match of If-None-Match: * ontbreekt")
    limit = config.MAX_UPLOAD_MB * 1024 * 1024
    xml = body.xml.encode("utf-8")
    if len(xml) > limit or len(body.png or "") > limit * 4 // 3 + 4:
        raise HTTPException(413, f"Diagram is groter dan {config.MAX_UPLOAD_MB} MB")
    if not re.match(r"\s*(<\?xml[^>]*>\s*)?<(mxfile|mxGraphModel)[\s>]", body.xml):
        raise HTTPException(400, "Geen draw.io-diagram")
    png = None
    if body.png:
        try:
            png = base64.b64decode(body.png, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "Ongeldige PNG")
        if not png.startswith(PNG_MAGIC):
            raise HTTPException(400, "Ongeldige PNG")
    current = await _read_or_none(project_id, path)
    if (current is None and if_match) or (current is not None and if_match != "*" and not _same_version(if_match, current)):
        raise HTTPException(409, "Het diagram is intussen gewijzigd. Laad het opnieuw om de nieuwe versie te zien.")
    await get_sandbox().write_file(project_id, path, xml)
    png_path = None
    if png is not None:
        png_path = path[: -len(".drawio")] + ".png"
        await get_sandbox().write_file(project_id, png_path, png)
    events.publish(project_id, {"type": "files"})
    from .. import deliverables
    await deliverables.observe_project(session, project_id, user.id, path=path)
    return {"path": f"/workspace/{path}", "png": png_path and f"/workspace/{png_path}", "etag": _etag(xml)}
