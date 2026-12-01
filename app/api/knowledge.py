"""The knowledge base of a project (/workspace/knowledge): memory/ and users/ (profiles) to read and edit in the app,
plus AGENTS.md. Skills have their own API (skills.py). Every member may read and edit, like skills."""
import json
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from .. import access, db
from ..auth import current_user
from ..sandbox import get_sandbox

router = APIRouter(prefix="/api")

AREAS = ("memory", "users")
MAX_CHARS = 100_000
PATH = re.compile(r"^(memory|users)/[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*\.(md|txt)$")

# Runs inside the project computer. argv: workspace; a JSON request on stdin; prints one JSON line.
_KB = r'''
import fcntl, json, os, subprocess, sys
ws = os.path.realpath(sys.argv[1]); kb = os.path.join(ws, "knowledge")
req = json.loads(sys.stdin.read()); op = req["op"]
def done(**kw):
    print(json.dumps(kw)); sys.exit(0)
def safe(rel):
    full = os.path.realpath(os.path.join(kb, rel))
    if not full.startswith(kb + os.sep):
        done(error="pad niet toegestaan")
    return full
if op == "list":
    out = []
    for area in req["areas"]:
        base = os.path.join(kb, area)
        for root, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for f in sorted(files):
                if f.endswith((".md", ".txt")) and not os.path.islink(os.path.join(root, f)):
                    p = os.path.join(root, f)
                    out.append({"path": os.path.relpath(p, kb), "size": os.path.getsize(p), "mtime": os.path.getmtime(p)})
    done(files=out)
if op == "read":
    p = safe(req["path"])
    if not os.path.isfile(p):
        done(error="not_found")
    done(text=open(p, encoding="utf-8", errors="replace").read(), mtime=os.path.getmtime(p))
os.makedirs(os.path.join(ws, ".teambots"), exist_ok=True)
lock = open(os.path.join(ws, ".teambots", "knowledge.lock"), "w")
fcntl.flock(lock, fcntl.LOCK_EX)
p = safe(req["path"]); rel = req["path"]
if op == "write":
    if req.get("base") is not None and os.path.isfile(p) and os.path.getmtime(p) != req["base"]:
        done(error="conflict")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w", encoding="utf-8").write(req["text"])
elif op == "delete":
    if not os.path.isfile(p):
        done(error="not_found")
    os.remove(p)
else:
    done(error="unknown op")
if not os.path.isdir(os.path.join(kb, ".git")):
    subprocess.run(["git", "init", "-q", "-b", "main", kb], capture_output=True)
a = req["author"]
env = dict(os.environ, GIT_AUTHOR_NAME=a["name"], GIT_AUTHOR_EMAIL=a["email"], GIT_COMMITTER_NAME=a["name"], GIT_COMMITTER_EMAIL=a["email"])
g = lambda *x: subprocess.run(["git", "-C", kb, "-c", "core.hooksPath=/dev/null", *x], capture_output=True, text=True, env=env)
g("add", "-A", "--", rel)
if g("diff", "--cached", "--quiet", "--", rel).returncode:
    g("commit", "-q", "-m", req["message"], "--", rel)
done(mtime=os.path.getmtime(p) if os.path.isfile(p) else None)
'''


class FileIn(BaseModel):
    text: str
    base_mtime: float | None = None


async def _call(project_id: int, request: dict) -> dict:
    sandbox = get_sandbox()
    workspace = sandbox.workspace(project_id) if hasattr(sandbox, "workspace") else "/workspace"
    r = await sandbox.run(project_id, ["python3", "-c", _KB, workspace], json.dumps(request).encode(), {}, 60)
    try:
        out = json.loads(r.output.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise HTTPException(502, f"kennisbank niet bereikbaar: {r.output.strip()[-300:]}")
    if out.get("error") == "not_found":
        raise HTTPException(404, "Bestand bestaat niet")
    if out.get("error") == "conflict":
        raise HTTPException(409, "Het bestand is intussen gewijzigd; laad het opnieuw")
    if out.get("error"):
        raise HTTPException(400, out["error"])
    return out


def _path(path: str) -> str:
    if not PATH.match(path) or ".." in path.split("/"):
        raise HTTPException(400, "Alleen .md- of .txt-bestanden onder memory/ en users/")
    return path


@router.get("/projects/{project_id}/knowledge")
async def list_files(project_id: int, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    return (await _call(project_id, {"op": "list", "areas": list(AREAS)}))["files"]


@router.get("/projects/{project_id}/knowledge/file")
async def read_file(project_id: int, path: str, user: db.User = Depends(current_user),
                    session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    return await _call(project_id, {"op": "read", "path": _path(path)})


@router.put("/projects/{project_id}/knowledge/file")
async def write_file(project_id: int, path: str, body: FileIn, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    if len(body.text) > MAX_CHARS:
        raise HTTPException(400, f"Te lang (max {MAX_CHARS} tekens)")
    name = user.name or user.email
    return await _call(project_id, {"op": "write", "path": _path(path), "text": body.text, "base": body.base_mtime,
                                    "author": {"name": name, "email": user.email},
                                    "message": f"{name} past {path} aan"})


@router.delete("/projects/{project_id}/knowledge/file")
async def delete_file(project_id: int, path: str, user: db.User = Depends(current_user),
                      session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    name = user.name or user.email
    return await _call(project_id, {"op": "delete", "path": _path(path),
                                    "author": {"name": name, "email": user.email},
                                    "message": f"{name} verwijdert {path}"})
