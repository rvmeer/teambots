"""Browse the whole /workspace of a project: folders, files and the coding worktrees (work/chat-<id>/<repo>).

HTML and CSV can be edited with a version check; repo files stay read-only. The routes follow WebDAV's model
(a collection lists its members with name, type, size and
modification time; a member is fetched with GET), so a WebDAV endpoint can later sit on the same logic.
Every path is checked twice: `clean_path` refuses absolute paths and `..`, and the script in the project
computer resolves symlinks and refuses anything outside the workspace.
"""
import json
import mimetypes
import posixpath
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import access, db, deliverables, events
from ..auth import current_user
from ..sandbox import clean_path, get_sandbox
from ..tools import IMAGE_TYPES, workspace_path
from .docs import version_of

router = APIRouter(prefix="/api")
HIDDEN = {".git", "node_modules", "__pycache__", ".venv", ".pytest_cache", ".mypy_cache"}
MAX_VIEW_BYTES = 1024 * 1024  # a file shown in the browser
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
MAX_ENTRIES = 2000

# Runs in the project computer with the workspace as working directory. argv: path.
# Prints {"kind": "dir", "entries": [...]} or {"kind": "file", "size", "mtime"}; exit 3 when outside, 4 when missing.
_STAT = r'''
import json, os, sys
ws = os.path.realpath(os.getcwd())
target = os.path.realpath(os.path.join(ws, sys.argv[1]))
if target != ws and not target.startswith(ws + os.sep):
    print("OUTSIDE"); sys.exit(3)
secrets = os.path.join(ws, ".secrets")
def secret(p): return p == secrets or p.startswith(secrets + os.sep)
if not os.path.exists(target) or secret(target):  # the project secrets never show (also not through a symlink)
    print("MISSING"); sys.exit(4)
if not os.path.isdir(target):
    st = os.stat(target)
    rel = os.path.relpath(target, ws)
    print(json.dumps({"kind": "file", "size": st.st_size, "mtime": st.st_mtime,
                      "source": rel.lower().endswith((".html", ".htm", ".csv")),
                      "readonly": rel.startswith("repos/") or ".git" in rel.split("/")})); sys.exit(0)
out = []
for name in sorted(os.listdir(target), key=lambda n: n.lower())[:int(sys.argv[2])]:
    full = os.path.join(target, name)
    try:
        st = os.stat(full)
    except OSError:  # a broken symlink
        out.append({"name": name, "is_dir": False, "size": 0, "mtime": 0, "link": True}); continue
    real = os.path.realpath(full)
    if secret(real):
        continue
    out.append({"name": name, "is_dir": os.path.isdir(full), "size": st.st_size if not os.path.isdir(full) else 0,
                "mtime": st.st_mtime, "link": os.path.islink(full),
                "outside": real != ws and not real.startswith(ws + os.sep)})
print(json.dumps({"kind": "dir", "entries": out}))
'''

# Lists the worktrees under work/chat-<id>/<repo> with branch and last commit. Hooks and fsmonitor off: only
# reading commands, but a bot may have written the repo's config.
_WORKTREES = r'''
import json, os, re, subprocess
SAFE = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "safe.directory=*"]
def git(path, *args):
    r = subprocess.run(["git", *SAFE, "-C", path, *args], capture_output=True, text=True, timeout=10)
    return r.stdout.strip() if r.returncode == 0 else ""
out = []
if os.path.isdir("work"):
    for d in sorted(os.listdir("work")):
        m = re.fullmatch(r"chat-(\d+)", d)
        if not m or not os.path.isdir(os.path.join("work", d)):
            continue
        for repo in sorted(os.listdir(os.path.join("work", d))):
            path = f"work/{d}/{repo}"
            if not os.path.exists(os.path.join(path, ".git")):
                continue
            log = git(path, "log", "-1", "--format=%h%x00%s%x00%cI").split("\x00")
            out.append({"chat_id": int(m.group(1)), "repo": repo, "path": path,
                        "branch": git(path, "symbolic-ref", "--quiet", "--short", "HEAD"),
                        "commit": dict(zip(["hash", "subject", "date"], log)) if len(log) == 3 else None,
                        "dirty": bool(git(path, "status", "--porcelain", "--untracked-files=no"))})
print(json.dumps(out))
'''


async def _stat(project_id: int, path: str, limit: int = MAX_ENTRIES) -> dict:
    try:
        path = clean_path(workspace_path(path))
    except ValueError as e:
        raise HTTPException(400, str(e))
    r = await get_sandbox().run(project_id, ["python3", "-c", _STAT, path, str(limit)], None, {}, 30)
    if r.exit_code == 3:
        raise HTTPException(400, "Pad mag niet buiten /workspace gaan")
    if r.exit_code == 4:
        raise HTTPException(404, "Niet gevonden")
    if r.exit_code != 0:
        raise HTTPException(502, "Kon de projectcomputer niet lezen")
    return {"path": path, **json.loads(r.output)}


@router.get("/projects/{project_id}/tree")
async def tree(project_id: int, path: str = ".", hidden: bool = False, user: db.User = Depends(current_user),
               session: Session = Depends(db.get_session)):
    """The members of a folder: name, path, is_dir, size, mtime. `.git`, `node_modules` and friends only with hidden."""
    access.member_project(session, user, project_id)
    s = await _stat(project_id, path, MAX_ENTRIES + len(HIDDEN))
    if s["kind"] != "dir":
        raise HTTPException(400, "Geen map")
    base = "" if s["path"] == "." else s["path"] + "/"
    entries = [e | {"path": base + e["name"]} for e in s["entries"] if hidden or e["name"] not in HIDDEN]
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return {"path": s["path"], "entries": entries[:MAX_ENTRIES], "truncated": len(entries) > MAX_ENTRIES}


@router.get("/projects/{project_id}/tree/file")
async def tree_file(project_id: int, path: str, download: bool = False, user: db.User = Depends(current_user),
                    session: Session = Depends(db.get_session)):
    """A file: text as text/plain (up to 1 MB), images inline, everything else (or download=1) as attachment."""
    access.member_project(session, user, project_id)
    s = await _stat(project_id, path)
    if s["kind"] != "file":
        raise HTTPException(400, "Geen bestand")
    if s["size"] > (MAX_DOWNLOAD_BYTES if download else MAX_VIEW_BYTES):
        raise HTTPException(413, "Bestand is te groot om te tonen" if not download else "Bestand is te groot")
    try:
        data = await get_sandbox().read_file(project_id, s["path"], shared=True)
    except ValueError:
        raise HTTPException(400, "Pad mag niet buiten /workspace gaan")
    except FileNotFoundError:
        raise HTTPException(404, "Niet gevonden")
    name = posixpath.basename(s["path"])
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
               "Content-Security-Policy": "default-src 'none'; sandbox"}
    ctype = mimetypes.guess_type(name)[0]
    if not download and ctype in IMAGE_TYPES:
        disposition = "inline"
    elif not download and _is_text(data):
        ctype, disposition = "text/plain; charset=utf-8", "inline"
        headers["X-Content-Version"] = version_of(data)
    else:
        ctype, disposition = "application/octet-stream", "attachment"
    headers["Content-Disposition"] = f"{disposition}; filename*=UTF-8''{quote(name)}"
    return Response(data, media_type=ctype, headers=headers)


class TextFileIn(BaseModel):
    text: str
    base_version: str


@router.put("/projects/{project_id}/tree/file")
async def save_text_file(project_id: int, path: str, body: TextFileIn, user: db.User = Depends(current_user),
                          session: Session = Depends(db.get_session)):
    """Source editing for HTML and CSV, using the same optimistic version check as documents."""
    access.member_project(session, user, project_id)
    s = await _stat(project_id, path)
    p = s["path"]
    if s["kind"] != "file" or not p.lower().endswith((".html", ".htm", ".csv")) or ".git" in p.split("/"):
        raise HTTPException(400, "Alleen bestaande HTML- en CSV-bestanden buiten .git")
    if s["readonly"] or p.startswith("repos/"):
        raise HTTPException(403, "Repobestanden wijzigen via een worktree en PR")
    if not s["source"]:
        raise HTTPException(400, "Alleen HTML- en CSV-bestanden")
    data = body.text.encode("utf-8")
    if s["size"] > MAX_VIEW_BYTES or len(data) > MAX_VIEW_BYTES:
        raise HTTPException(413, "Bestand is groter dan 1 MB")
    if not _is_text(data):
        raise HTTPException(415, "Geen UTF-8-tekst")
    try:
        sandbox = get_sandbox()
        current = await sandbox.read_file(project_id, p, shared=True)
        if not _is_text(current):
            raise HTTPException(415, "Geen UTF-8-tekst")
        if version_of(current) != body.base_version:
            raise HTTPException(409, "Het bestand is intussen gewijzigd. Heropen het en neem je wijzigingen over.")
        await sandbox.write_file(project_id, p, data)
    except FileNotFoundError:
        raise HTTPException(404, "Bestand niet gevonden")
    except ValueError as e:
        raise HTTPException(400, str(e))
    events.publish(project_id, {"type": "files"})
    await deliverables.observe_project(session, project_id, user.id, path=p)
    return {"path": p, "version": version_of(data)}


def _is_text(data: bytes) -> bool:
    if b"\0" in data[:8192]:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


@router.get("/projects/{project_id}/worktrees")
async def worktrees(project_id: int, chat_id: int | None = None, user: db.User = Depends(current_user),
                    session: Session = Depends(db.get_session)):
    """The coding worktrees with chat, repo, branch and last commit; those of `chat_id` are marked active."""
    access.member_project(session, user, project_id)
    r = await get_sandbox().run(project_id, ["python3", "-c", _WORKTREES], None, {}, 60)
    if r.exit_code != 0:
        raise HTTPException(502, "Kon de worktrees niet lezen")
    found = json.loads(r.output)
    chats = {c.id: c for c in session.exec(select(db.Chat).where(db.Chat.project_id == project_id))}
    for w in found:
        c = chats.get(w["chat_id"])
        w["chat_name"] = c.name if c and not c.deleted_at else None
        w["active"] = w["chat_id"] == chat_id
    return found
