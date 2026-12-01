"""Markdown documents on the project's computer: list, read and save them from the app.

Any `.md` under /workspace can be opened. Saving checks the version (sha256 of the content) the editor
started from, so a change by a bot or a colleague in the meantime is never silently overwritten.
Files in /workspace/repos/<repo> (the main checkouts) are read-only here; editing them goes through a
worktree (see docs/superpowers/specs/2026-11-26-md-editor-design.md).
"""
import asyncio
import hashlib
import json
import logging
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import access, agent, db, events, people
from ..auth import current_user
from ..sandbox import get_sandbox
from ..sandbox.base import clean_path
from ..tools import workspace_path

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")
MAX_BYTES = 1_000_000
MAX_FILES = 2000
READONLY_ROOTS = ("repos/",)
REPO_DOC = re.compile(r"^repos/([A-Za-z0-9_][A-Za-z0-9_.-]*)/(.+)$")
WORKTREE_DOC = re.compile(r"^work/chat-(\d+)/([A-Za-z0-9_][A-Za-z0-9_.-]*)/(.+)$")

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
        data = await get_sandbox().read_file(project_id, path, shared=True)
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


async def _exists(project_id: int, path: str) -> bool:
    try:
        await get_sandbox().read_file(project_id, path, shared=True)
        return True
    except (FileNotFoundError, ValueError):
        return False


async def _subdirs(project_id: int, path: str) -> list[str]:
    try:
        return [e.path for e in await get_sandbox().list_files(project_id, path) if e.is_dir]
    except (FileNotFoundError, ValueError):
        return []


@router.get("/projects/{project_id}/doc/resolve")
async def resolve_doc(project_id: int, path: str, chat_id: int | None = None, user: db.User = Depends(current_user),
                      session: Session = Depends(db.get_session)):
    """Where a .md path from a chat message lives. Bots mostly name a file relative to their repo
    (`docs/plan.md`) while it sits in the chat's worktree (work/chat-<id>/<repo>/docs/plan.md): try the path
    in /workspace, then in the worktrees of that chat, then in the main checkouts under repos/."""
    access.member_project(session, user, project_id)
    p = doc_path(path)
    if await _exists(project_id, p):
        return {"path": p}
    if not p.startswith(("work/", "repos/")):
        roots = []
        chat = session.get(db.Chat, chat_id) if chat_id else None
        if chat is not None and chat.project_id == project_id:
            roots += await _subdirs(project_id, f"work/chat-{chat.id}")
        roots += await _subdirs(project_id, "repos")
        for root in roots:
            if await _exists(project_id, f"{root}/{p}"):
                return {"path": f"{root}/{p}"}
    raise HTTPException(404, "Bestand niet gevonden")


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
        current = await sandbox.read_file(project_id, p, shared=True)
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
    from .. import deliverables
    await deliverables.observe_project(session, project_id, user.id, path=p)
    return {"path": p, "version": version, "readonly": False}


# ---------------------------------------------------------------- remarks, and bots that work on them
# A remark sits on lines of a document (in the preview: on a selected piece of text within those lines). Who it is
# for is in its text: every @bot it names works on it, one after another, and every @person gets a mention.
# Asking a bot takes a snapshot of the file, then posts the remark as a message with @bot in the document's own
# chat; the bot edits the file with its own tools and its answer, its approval requests and the undo show up under
# the remark in the editor. A remark for people only is posted in that chat too, so they get a badge and a bot can
# find it later (read_chat).

ASK_POLL_SECONDS = 2.0  # how often a waiting bot checks whether the bot before it in the thread is done


class CommentIn(BaseModel):
    body: str
    bot_id: int | None = None  # older clients; now the text names the bots
    # only for a new thread
    path: str | None = None
    line_start: int = 0
    line_end: int = 0
    quote: str = ""
    excerpt: str = ""


class StatusIn(BaseModel):
    status: str


def _user_ref(session: Session, user_id: int | None) -> dict:
    u = session.get(db.User, user_id) if user_id else None
    return {"type": "user", "id": user_id, "name": (u.name or u.email) if u else "?"}


def _item_out(session: Session, c: db.DocComment) -> dict:
    out = {"id": c.id, "body": c.body, "author": _user_ref(session, c.author_user_id),
           "created_at": c.created_at.isoformat(), "ask": None}
    if c.bot_id:
        bot = session.get(db.Bot, c.bot_id)
        turn = session.get(db.Turn, c.turn_id) if c.turn_id else None
        answer = None
        approvals = []
        if turn is not None:
            m = session.exec(select(db.Message).where(db.Message.turn_id == turn.id, db.Message.kind.in_(("text", "error")),
                                                      db.Message.author_bot_id == c.bot_id)
                             .order_by(db.Message.id.desc())).first()
            answer = {"content": m.content, "kind": m.kind} if m else None
            approvals = [{"id": a.id, "tool": a.tool, "args": a.args or {}} for a in session.exec(
                select(db.Approval).where(db.Approval.turn_id == turn.id, db.Approval.status == "pending")).all()]
        out["ask"] = {"bot": {"id": c.bot_id, "name": bot.name if bot else "?", "handle": bot.handle if bot else "?"},
                      "turn": {"id": turn.id, "status": turn.status, "chat_id": turn.chat_id,
                               "requested_by": turn.requested_by} if turn else None,
                      "waiting": c.snapshot_id is None,
                      "answer": answer, "approvals": approvals, "snapshot_id": c.snapshot_id}
    return out


def _thread_out(session: Session, root: db.DocComment) -> dict:
    items = [root] + list(session.exec(select(db.DocComment).where(db.DocComment.thread_id == root.id)
                                       .order_by(db.DocComment.id)).all())
    return {"id": root.id, "path": root.path, "line_start": root.line_start, "line_end": root.line_end,
            "quote": root.quote, "excerpt": root.excerpt, "status": root.status,
            "items": [_item_out(session, c) for c in items]}


def _root(session: Session, user: db.User, thread_id: int) -> db.DocComment:
    c = session.get(db.DocComment, thread_id)
    if c is None or c.thread_id is not None:
        raise HTTPException(404, "Opmerking niet gevonden")
    access.member_project(session, user, c.project_id)
    return c


def _alive(chat: db.Chat | None) -> bool:
    return chat is not None and chat.deleted_at is None and chat.archived_at is None


def _doc_chat(session: Session, project_id: int, path: str, user: db.User, name: str | None = None) -> db.Chat:
    """The document's own chat, made on the first question to a bot or mention of a person (again when it was
    archived or deleted). A file in a chat's worktree (work/chat-<id>/<repo>/...) belongs to that chat: the bot
    works on that branch there."""
    wt = WORKTREE_DOC.match(path)
    if wt:
        chat = session.get(db.Chat, int(wt.group(1)))
        if _alive(chat) and chat.project_id == project_id:
            return chat
    link = session.exec(select(db.DocChat).where(db.DocChat.project_id == project_id, db.DocChat.path == path)).first()
    chat = session.get(db.Chat, link.chat_id) if link else None
    if _alive(chat):
        return chat
    chat = db.Chat(project_id=project_id, name=name or f"📄 {path}", created_by=user.id,
                   sort=db.next_chat_sort(session, project_id))
    session.add(chat)
    session.commit()
    session.refresh(chat)
    if link is None:
        link = db.DocChat(project_id=project_id, path=path, chat_id=chat.id)
    link.chat_id = chat.id
    session.add(link)
    session.commit()
    events.publish(project_id, {"type": "chats"})
    return chat


def _where(root: db.DocComment) -> str:
    lines = f"regel {root.line_start}" if root.line_start == root.line_end else f"regels {root.line_start}–{root.line_end}"
    return f"/workspace/{root.path}, {lines}"


def _quote(root: db.DocComment) -> str:
    quote = "\n".join(f"> {line}" for line in (root.quote or "").splitlines()) or "> (lege regel)"
    if root.excerpt:
        quote += f"\nHet gaat om dit stuk: \"{root.excerpt}\""
    return quote


def _remark_of(session: Session, root: db.DocComment, item: db.DocComment) -> db.DocComment:
    """The remark an ask belongs to: the item itself, or for an extra bot of that remark the last row with text."""
    if item.body:
        return item
    rows = [root] + list(session.exec(select(db.DocComment).where(
        db.DocComment.thread_id == root.id, db.DocComment.id < item.id).order_by(db.DocComment.id)).all())
    return next((c for c in reversed(rows) if c.body), root)


def _prompt(session: Session, root: db.DocComment, item: db.DocComment, bot: db.Bot, user: db.User) -> str:
    remark = _remark_of(session, root, item)
    earlier = [c for c in [root] + list(session.exec(select(db.DocComment).where(
        db.DocComment.thread_id == root.id, db.DocComment.id < remark.id).order_by(db.DocComment.id)).all())
        if c.id != remark.id and c.body]
    history = ""
    if earlier:
        history = "\n\nEerder in deze opmerking:\n" + "\n".join(
            f"- {_user_ref(session, c.author_user_id)['name']}: {c.body}" for c in earlier)
    wt = WORKTREE_DOC.match(root.path)
    where = (f" Het staat in de worktree /workspace/work/chat-{wt.group(1)}/{wt.group(2)} van deze chat; commit en push "
             f"pas als iemand daarom vraagt.") if wt else ""
    return (f"@{bot.handle} Opmerking bij {_where(root)}:\n{_quote(root)}{history}{where}\n\n"
            f"Verwerk de opmerking hieronder direct in /workspace/{root.path}: lees het bestand vlak voor je wijziging "
            f"opnieuw, pas alleen dit bestand aan en laat de rest zoals het is. Antwoord daarna in 1-2 zinnen wat je "
            f"hebt veranderd.\n\n{user.name or user.email}: {remark.body}")


def _named(session: Session, project_id: int, text: str, user: db.User, bot_id: int | None) -> tuple[list, list]:
    """The bots (in the order of the text, plus bot_id of an older client first) and the other people a remark
    names with @handle."""
    bots = session.exec(select(db.Bot).where(db.Bot.project_id == project_id)).all()
    named = [b for b in agent.parse_mentions(text, bots) if agent.may_start(b, user.id)]  # not someone's own bot
    if bot_id:
        bot = session.get(db.Bot, bot_id)
        if bot is None or bot.deleted_at is not None or bot.project_id != project_id:
            raise HTTPException(404, "Bot niet gevonden")
        if bot.disabled_at is not None:
            raise HTTPException(400, f"Bot @{bot.handle} staat uit")
        named = [bot] + [b for b in named if b.id != bot.id]
    handles = {h.lower() for h in agent._MENTION.findall(text or "")}
    persons = [m.handle for u, m in people.team(session, project_id) if m.handle in handles and u.id != user.id]
    return named, persons


def _check_bots(root_path: str, bots: list) -> None:
    if bots and readonly(root_path):
        raise HTTPException(403, "Bestanden in /workspace/repos zijn hier alleen te lezen; een bot kan ze aanpassen "
                                 "in een worktree (Bewerken in worktree)")


def _queue_asks(session: Session, root: db.DocComment, item: db.DocComment, bots: list) -> None:
    """The first bot on the remark itself, every next one on a row of its own without text; all wait their turn."""
    for i, bot in enumerate(bots):
        row = item if i == 0 else db.DocComment(project_id=root.project_id, path=root.path, thread_id=root.id,
                                                author_user_id=item.author_user_id)
        row.bot_id = bot.id
        session.add(row)
    session.commit()


def _notify_people(session: Session, project: db.Project, root: db.DocComment, item: db.DocComment,
                   user: db.User) -> None:
    """A remark that names people and no bot goes to the document's chat as a message, so they get a mention and a
    bot can find it later."""
    chat = _doc_chat(session, project.id, root.path, user)
    agent.add_message(session, project.id, chat_id=chat.id, author_user_id=user.id, kind="text",
                      content=f"Opmerking bij {_where(root)}:\n{_quote(root)}\n\n{item.body}",
                      meta={"doc_comment": {"path": root.path, "thread_id": root.id}})


async def _start_ask(session: Session, project: db.Project, root: db.DocComment, item: db.DocComment) -> None:
    bot = session.get(db.Bot, item.bot_id)
    user = session.get(db.User, item.author_user_id)
    data = await _read(project.id, root.path)
    snap = db.DocSnapshot(project_id=project.id, path=root.path, text=_text(data), version=version_of(data))
    session.add(snap)
    session.commit()
    session.refresh(snap)
    item.snapshot_id = snap.id
    session.add(item)
    session.commit()
    if bot is None or bot.deleted_at is not None:
        return
    chat = _doc_chat(session, project.id, root.path, user)
    message = agent.add_message(session, project.id, chat_id=chat.id, author_user_id=user.id, kind="text",
                                content=_prompt(session, root, item, bot, user),
                                meta={"doc_comment": {"path": root.path, "thread_id": root.id}})
    # Only this bot: the remark may name more bots, and they get their own question after this one is done.
    turn = agent.start_turn(session, project, bot, message)
    item.turn_id = turn.id if turn else None
    session.add(item)
    session.commit()


def _next_ask(session: Session, root_id: int):
    """The first ask of a thread that still waits, and whether an ask before it is still busy."""
    rows = session.exec(select(db.DocComment).where(
        (db.DocComment.id == root_id) | (db.DocComment.thread_id == root_id),
        db.DocComment.bot_id != None).order_by(db.DocComment.id)).all()  # noqa: E711
    busy = False
    for c in rows:
        if c.snapshot_id is None:
            return c, busy
        turn = session.get(db.Turn, c.turn_id) if c.turn_id else None
        busy = busy or (turn is not None and turn.status in db.LIVE_TURN)
    return None, busy


_chains: dict[int, asyncio.Task] = {}  # thread -> the task starting its waiting bots
_locks: dict[int, asyncio.Lock] = {}


async def _start_next(session: Session, project_id: int, root_id: int) -> tuple[bool, bool]:
    """Start the first waiting ask of a thread when no ask before it is busy. Returns (started, more waiting).
    An ask that cannot start (file gone, ...) is marked as tried, so it does not hold up the others."""
    async with _locks.setdefault(root_id, asyncio.Lock()):
        session.expire_all()
        item, busy = _next_ask(session, root_id)
        if item is None or busy:
            return False, item is not None
        root = session.get(db.DocComment, root_id)
        try:
            await _start_ask(session, session.get(db.Project, project_id), root, item)
        except Exception as e:  # noqa: BLE001
            log.warning("doc ask %s did not start: %s", item.id, e)
            session.rollback()
            item = session.get(db.DocComment, item.id)
            if item.snapshot_id is None:
                item.snapshot_id = 0
                session.add(item)
                session.commit()
        _publish_comments(project_id, root.path)
        return True, _next_ask(session, root_id)[0] is not None


async def _run_asks(project_id: int, root_id: int) -> None:
    """Starts the waiting bots of a thread one by one, each when the bots before it are done."""
    try:
        while True:
            with Session(db.get_engine()) as session:
                started, more = await _start_next(session, project_id, root_id)
            if not more:
                return
            if not started:
                await asyncio.sleep(ASK_POLL_SECONDS)
    except Exception:  # noqa: BLE001
        log.exception("doc asks of thread %s stopped", root_id)
    finally:
        _chains.pop(root_id, None)


def _chain(project_id: int, root_id: int) -> None:
    if root_id not in _chains:
        _chains[root_id] = asyncio.create_task(_run_asks(project_id, root_id))


async def _kick(session: Session, project_id: int, root_id: int) -> None:
    """The first waiting bot starts right away (so its turn is in the answer to the request), the rest wait in the
    background for the bots before them."""
    _, more = await _start_next(session, project_id, root_id)
    if more:
        _chain(project_id, root_id)


def resume_waiting_asks() -> int:
    """At startup, on the event loop: threads with a bot still waiting for its turn carry on."""
    with Session(db.get_engine()) as session:
        rows = session.exec(select(db.DocComment).where(db.DocComment.bot_id != None,  # noqa: E711
                                                        db.DocComment.snapshot_id == None)).all()  # noqa: E711
        roots = {(c.project_id, c.thread_id or c.id) for c in rows}
    for project_id, root_id in roots:
        _chain(project_id, root_id)
    return len(roots)


async def _handle(session: Session, project: db.Project, root: db.DocComment, item: db.DocComment, bots: list,
                  persons: list) -> None:
    if bots:
        _queue_asks(session, root, item, bots)
        await _kick(session, project.id, root.id)
    elif persons:
        _notify_people(session, project, root, item, session.get(db.User, item.author_user_id))


def _publish_comments(project_id: int, path: str) -> None:
    events.publish(project_id, {"type": "doc_comments", "path": path})


@router.get("/projects/{project_id}/doc-comments")
def list_comments(project_id: int, path: str, user: db.User = Depends(current_user),
                  session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    p = doc_path(path)
    roots = session.exec(select(db.DocComment).where(db.DocComment.project_id == project_id, db.DocComment.path == p,
                                                     db.DocComment.thread_id == None)  # noqa: E711
                         .order_by(db.DocComment.id)).all()
    link = session.exec(select(db.DocChat).where(db.DocChat.project_id == project_id, db.DocChat.path == p)).first()
    return {"threads": [_thread_out(session, r) for r in roots], "chat_id": link.chat_id if link else None}


@router.post("/projects/{project_id}/doc-comments")
async def add_comment(project_id: int, body: CommentIn, user: db.User = Depends(current_user),
                      session: Session = Depends(db.get_session)):
    project = access.member_project(session, user, project_id)
    p = doc_path(body.path or "")
    if not body.body.strip():
        raise HTTPException(400, "Lege opmerking")
    if body.line_start < 1 or body.line_end < body.line_start:
        raise HTTPException(400, "Ongeldige regels")
    bots, persons = _named(session, project_id, body.body, user, body.bot_id)
    _check_bots(p, bots)
    root = db.DocComment(project_id=project_id, path=p, line_start=body.line_start, line_end=body.line_end,
                         quote=body.quote[:4000], excerpt=" ".join(body.excerpt.split())[:1000],
                         body=body.body.strip(), author_user_id=user.id)
    session.add(root)
    session.commit()
    session.refresh(root)
    try:
        await _handle(session, project, root, root, bots, persons)
    finally:
        _publish_comments(project_id, p)
    session.refresh(root)
    return _thread_out(session, root)


@router.post("/doc-comments/{thread_id}/replies")
async def reply(thread_id: int, body: CommentIn, user: db.User = Depends(current_user),
                session: Session = Depends(db.get_session)):
    root = _root(session, user, thread_id)
    project = session.get(db.Project, root.project_id)
    if not body.body.strip():
        raise HTTPException(400, "Lege opmerking")
    bots, persons = _named(session, root.project_id, body.body, user, body.bot_id)
    _check_bots(root.path, bots)
    item = db.DocComment(project_id=root.project_id, path=root.path, thread_id=root.id, body=body.body.strip(),
                         author_user_id=user.id)
    session.add(item)
    if root.status != "open":
        root.status = "open"
        session.add(root)
    session.commit()
    session.refresh(item)
    try:
        await _handle(session, project, root, item, bots, persons)
    finally:
        _publish_comments(root.project_id, root.path)
    session.refresh(root)
    return _thread_out(session, root)


@router.patch("/doc-comments/{thread_id}")
def set_status(thread_id: int, body: StatusIn, user: db.User = Depends(current_user),
               session: Session = Depends(db.get_session)):
    root = _root(session, user, thread_id)
    if body.status not in ("open", "resolved"):
        raise HTTPException(400, "Ongeldige status")
    root.status = body.status
    session.add(root)
    session.commit()
    _publish_comments(root.project_id, root.path)
    return _thread_out(session, root)


@router.post("/doc-snapshots/{snapshot_id}/restore")
async def restore(snapshot_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """Undo a bot's work on a remark: the file goes back to how it was just before. What it is now is kept as a
    snapshot too, so the undo can be undone."""
    snap = session.get(db.DocSnapshot, snapshot_id)
    if snap is None:
        raise HTTPException(404, "Versie niet gevonden")
    access.member_project(session, user, snap.project_id)
    if readonly(snap.path):
        raise HTTPException(403, "Alleen lezen")
    sandbox = get_sandbox()
    try:
        current = await sandbox.read_file(snap.project_id, snap.path, shared=True)
    except FileNotFoundError:
        current = None
    if current is not None:
        session.add(db.DocSnapshot(project_id=snap.project_id, path=snap.path, text=current.decode("utf-8", "replace"),
                                   version=version_of(current)))
        session.commit()
    data = snap.text.encode("utf-8")
    await sandbox.write_file(snap.project_id, snap.path, data)
    version = version_of(data)
    events.publish(snap.project_id, {"type": "doc", "path": snap.path, "version": version})
    from .. import deliverables
    await deliverables.observe_project(session, snap.project_id, user.id, path=snap.path)
    return {"path": snap.path, "version": version}



# ---------------------------------------------------------------- repo files through a worktree
# A .md in /workspace/repos/<repo> is edited in a worktree, never in the main checkout: one document chat with its
# own worktree and branch per repo per person, so several files end up in one branch and one PR. Committing, pushing
# and the PR are asked of a bot in that chat.

class WorktreeIn(BaseModel):
    path: str


@router.post("/projects/{project_id}/doc/worktree")
async def doc_worktree(project_id: int, body: WorktreeIn, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    m = REPO_DOC.match(doc_path(body.path))
    if not m:
        raise HTTPException(400, "Alleen voor bestanden in /workspace/repos/<repo>")
    repo, rest = m.groups()
    member = access.membership(session, user, project_id)
    handle = (member.handle if member and member.handle else f"u{user.id}")
    first = (user.name or user.email or "").split()[0] if (user.name or user.email) else handle
    chat = _doc_chat(session, project_id, f"repos/{repo}#u{user.id}", user, name=f"📄 {repo} ({first})")
    branch = f"docs/{handle}/chat-{chat.id}"
    sandbox = get_sandbox()
    r = await sandbox.run(project_id, ["sh", "-c", 'TB_WORKSPACE="$(pwd)" exec tb-worktree "$@"', "tb-worktree",
                                       repo, branch], None, {"TB_CHAT_ID": str(chat.id)}, 120)
    if r.exit_code != 0 and "staat al op" not in r.output:  # already there on another branch: that one is used
        raise HTTPException(502, f"Kon geen worktree maken: {r.output.strip()[-300:]}")
    worktree = f"work/chat-{chat.id}/{repo}"
    b = await sandbox.run(project_id, ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-C",
                                       worktree, "symbolic-ref", "--quiet", "--short", "HEAD"], None, {}, 30)
    path = f"{worktree}/{rest}"
    try:
        await sandbox.read_file(project_id, path, shared=True)
        exists = True
    except (FileNotFoundError, ValueError):
        exists = False  # the worktree starts from origin's default branch, which may not have this file (yet)
    return {"path": path, "exists": exists, "chat_id": chat.id, "worktree": worktree,
            "branch": b.output.strip() if b.exit_code == 0 else ""}
