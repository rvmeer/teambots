"""A chat's results (deliverables): what the chat delivers and keeps up to date, like a cost overview, documentation,
a diagram or a link to an app (plans docs/plans/chat-resultaat.md and docs/plans/chat-instellingen.md).

A chat has any number (at most MAX_PER_CHAT), in order of `sort`. Each is a file in /workspace (kind "file") or a link
(kind "url"), with a brief (what it must contain, where the data comes from). Every bot turn in the chat gets the
briefs in its prompt, so a bot whose work touches a result updates it. A file under repos/<repo>/ is a repo file:
bots change it through a branch and pull request, never in the shared clone. People set them in the chat settings,
bots with the tool deliverable_set (also unasked, when they see that the chat delivers one). The results page
(app.js, view "results") shows them all."""
import hashlib
import logging
import posixpath

from sqlmodel import Session, select

from . import db, events

log = logging.getLogger(__name__)
TITLE_MAX = 120
PATH_MAX = 400
BRIEF_MAX = 2000
URL_MAX = 1000
MAX_PER_CHAT = 20
KINDS = ("file", "url")


def clean_path(path: str) -> str:
    """The path relative to /workspace, normalised; ValueError when it leaves /workspace."""
    p = str(path or "").strip().strip("`")
    if p.startswith("/workspace/"):
        p = p[len("/workspace/"):]
    elif p.startswith("/"):
        raise ValueError("path moet in /workspace liggen")
    folder = p.endswith("/")
    p = posixpath.normpath(p) if p else ""
    if not p or folder or p == "." or p.startswith("..") or len(p) > PATH_MAX:
        raise ValueError("path: een bestand in /workspace, bv. reports/kosten.md")
    return p


def clean_url(url: str) -> str:
    u = str(url or "").strip()
    if not u.lower().startswith(("http://", "https://")) or len(u) > URL_MAX or any(c.isspace() for c in u):
        raise ValueError("url: een link die begint met https:// (of http://)")
    return u


def repo_of(path: str) -> str:
    """The repo name when the path is a file in /workspace/repos/<repo>/, else ""."""
    parts = path.split("/")
    return parts[1] if len(parts) > 2 and parts[0] == "repos" else ""


def _ordered(q):
    return q.order_by(db.ChatDeliverable.sort, db.ChatDeliverable.id)


def get(session: Session, chat_id: int) -> db.ChatDeliverable | None:
    """The chat's first result (the pin in the chat header and the old single-result API)."""
    return session.exec(_ordered(select(db.ChatDeliverable).where(db.ChatDeliverable.chat_id == chat_id))).first()


def list_(session: Session, chat_id: int) -> list[db.ChatDeliverable]:
    return list(session.exec(_ordered(select(db.ChatDeliverable).where(db.ChatDeliverable.chat_id == chat_id))))


def by_id(session: Session, chat_id: int, deliverable_id: int) -> db.ChatDeliverable:
    d = session.get(db.ChatDeliverable, deliverable_id)
    if d is None or d.chat_id != chat_id:
        raise LookupError("resultaat niet gevonden in deze chat")
    return d


def _changed_by(session: Session, d: db.ChatDeliverable) -> dict | None:
    if d.changed_at is None:
        return None
    user = session.get(db.User, d.changed_by) if d.changed_by else None
    bot = session.get(db.Bot, d.changed_by_bot) if d.changed_by_bot else None
    return {"at": d.changed_at.isoformat(), "user": (user.name or user.email) if user else None,
            "bot": bot.name if bot else None}


def out(session: Session, d: db.ChatDeliverable | None) -> dict | None:
    if d is None:
        return None
    return {"id": d.id, "kind": d.kind, "title": d.title, "path": d.path, "url": d.url, "sort": d.sort,
            "brief": d.brief, "repo": repo_of(d.path),
            "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            "missing": d.sha256 == "-", "changed": _changed_by(session, d)}


def chat_deliverables(session: Session, chat_ids: list[int]) -> dict[int, dict]:
    if not chat_ids:
        return {}
    """Per chat: all its results, in order."""
    rows = session.exec(_ordered(select(db.ChatDeliverable).where(db.ChatDeliverable.chat_id.in_(chat_ids)))).all()
    found: dict[int, list] = {}
    for d in rows:
        found.setdefault(d.chat_id, []).append(out(session, d))
    return found


# --- who changed the file -----------------------------------------------------------------------------------------

async def _sha(project_id: int, path: str) -> str:
    """sha256 of the file on the project computer, "-" when it is not there (or not readable for people)."""
    from .sandbox import get_sandbox
    try:
        data = await get_sandbox().read_file(project_id, path, shared=True)
    except (FileNotFoundError, ValueError, IsADirectoryError):
        return "-"
    return hashlib.sha256(data).hexdigest()


async def observe(session: Session, d: db.ChatDeliverable, user_id: int | None, bot_id: int | None = None,
                  baseline: bool = False) -> bool:
    """Looks at the file; when it changed since last time, records who did it (the person, or the bot working for
    them) and when. baseline: only remember the current version (just set: what was there is nobody's change).
    Repo files are not followed: the shared clone does not show a branch's changes; they go through PRs."""
    if d.kind != "file" or repo_of(d.path):
        return False
    sha = await _sha(d.project_id, d.path)
    if sha == d.sha256:
        return False
    first = d.sha256 == ""
    d.sha256 = sha
    changed = not baseline and not first and sha != "-"
    if changed:
        d.changed_at, d.changed_by, d.changed_by_bot = db.now(), user_id, bot_id
    session.add(d)
    session.commit()
    return changed


async def observe_project(session: Session, project_id: int, user_id: int | None, bot_id: int | None = None,
                          path: str | None = None) -> None:
    """After a bot turn (any chat: a bot may update another chat's result) or a save by a person (path: only the
    results with that file). A changed result refreshes the chat list, so the pin shows it."""
    q = select(db.ChatDeliverable).where(db.ChatDeliverable.project_id == project_id, db.ChatDeliverable.kind == "file")
    if path is not None:
        q = q.where(db.ChatDeliverable.path == path)
    changed = False
    for d in session.exec(q).all():
        chat = session.get(db.Chat, d.chat_id)
        if chat is None or chat.deleted_at is not None or chat.archived_at is not None:
            continue
        try:
            changed |= await observe(session, d, user_id, bot_id)
        except Exception:
            log.exception("could not check result %s", d.id)
    if changed:
        events.publish(project_id, {"type": "chats"})


def _notice(session: Session, chat: db.Chat, text: str) -> None:
    from . import agent
    agent.add_message(session, chat.project_id, chat_id=chat.id, kind="notice", content=text,
                      meta={"deliverable": True})


def _link(d: db.ChatDeliverable) -> str:
    return f"[{d.title}]({d.url})" if d.kind == "url" else f"[{d.title}](/workspace/{d.path})"


def set_(session: Session, chat: db.Chat, user: db.User, title: str, path: str = "", brief: str = "",
         by_bot: db.Bot | None = None, kind: str = "file", url: str = "", deliverable_id: int | None = None,
         first: bool = False, turn_id: int | None = None) -> db.ChatDeliverable:
    """Adds a result or changes one; a notice in the chat says who did it. Which one changes: deliverable_id; else
    the one with the same file or link; else (first=True, the old single-result API) the first; else a new one."""
    if chat.archived_at:
        raise ValueError("deze chat is gearchiveerd")
    title = " ".join(str(title or "").split())
    if not title:
        raise ValueError("title is leeg")
    if len(title) > TITLE_MAX:
        raise ValueError(f"title is langer dan {TITLE_MAX} tekens")
    kind = kind or "file"
    if kind not in KINDS:
        raise ValueError("kind: file of url")
    path, url = (clean_path(path), "") if kind == "file" else ("", clean_url(url))
    brief = str(brief or "").strip()
    if len(brief) > BRIEF_MAX:
        raise ValueError(f"brief is {len(brief)} tekens, het maximum is {BRIEF_MAX}")
    rows = list_(session, chat.id)
    if deliverable_id is not None:
        d = by_id(session, chat.id, deliverable_id)
    else:
        d = next((x for x in rows if x.kind == kind and (x.path, x.url) == (path, url)), None)
        if d is None and first and rows:
            d = rows[0]
    new = d is None
    if new:
        if len(rows) >= MAX_PER_CHAT:
            raise ValueError(f"deze chat heeft al {MAX_PER_CHAT} resultaten")
        d = db.ChatDeliverable(project_id=chat.project_id, chat_id=chat.id, title=title, kind=kind, path=path,
                               url=url, brief=brief, set_by=user.id,
                               sort=(max(x.sort for x in rows) + 1) if rows else 0)
    elif (d.title, d.kind, d.path, d.url, d.brief) == (title, kind, path, url, brief):
        return d
    if d.path != path or d.kind != kind:
        d.sha256, d.changed_at, d.changed_by, d.changed_by_bot = "", None, None, None
    d.title, d.kind, d.path, d.url, d.brief = title, kind, path, url, brief
    d.set_by, d.set_by_bot, d.updated_at = user.id, by_bot.id if by_bot else None, db.now()
    d.updated_turn_id = turn_id if by_bot else None
    session.add(d)
    session.commit()
    session.refresh(d)
    who = f"{by_bot.name} namens {user.name or user.email}" if by_bot else (user.name or user.email)
    _notice(session, chat, f"🎯 {who} {'voegde een resultaat toe aan deze chat' if new else 'wijzigde een resultaat'}"
                           f": {_link(d)}")
    events.publish(chat.project_id, {"type": "chats"})
    return d


def clear(session: Session, chat: db.Chat, user: db.User, deliverable_id: int | None = None) -> None:
    """Removes a result (the first when no id is given); the file itself stays."""
    if deliverable_id is not None:
        d = by_id(session, chat.id, deliverable_id)
    else:
        d = get(session, chat.id)
        if d is None:
            raise LookupError("deze chat heeft geen resultaat")
    session.delete(d)
    session.commit()
    _notice(session, chat, f"🎯 {user.name or user.email} haalde het resultaat {d.title} weg"
                           + (" (het bestand blijft bestaan)." if d.kind == "file" else "."))
    events.publish(chat.project_id, {"type": "chats"})


def move(session: Session, chat: db.Chat, deliverable_id: int, sort: int) -> None:
    d = by_id(session, chat.id, deliverable_id)
    d.sort = int(sort)
    session.add(d)
    session.commit()
    events.publish(chat.project_id, {"type": "chats"})


def prompt(session: Session, chat_id: int) -> str:
    """What every bot turn in the chat needs to know about its results."""
    rows = list_(session, chat_id)
    if not rows:
        return ("## Results of this chat\nThis chat has no results yet. When the work here produces something that "
                "should stay with the chat and be kept up to date (a cost overview, documentation, a diagram, a "
                "report, a link to an app), add it with deliverable_set. Not every chat needs one.")
    lines = []
    for d in rows:
        if d.kind == "url":
            lines.append(f"- [id {d.id}] {d.title}: {d.url} (a link; keep what it points to working)")
        else:
            repo = repo_of(d.path)
            lines.append(f"- [id {d.id}] {d.title}: /workspace/{d.path}"
                         + (f" (repo {repo}: change it in your worktree on a branch and through a pull request, never"
                            " in /workspace/repos itself)" if repo else ""))
        if d.brief:
            lines.append(f"  Brief: {d.brief}")
    return ("## Results of this chat\n" + "\n".join(lines) + "\nThis is what the chat delivers; people see them on "
            "its results page. When your work touches one, update it and say in your answer what changed. Update a "
            "file in place (read it again just before you change it; people edit it too). Use deliverable_set with "
            "its id only to change its title, path, link or brief, or without id to add a result.")
