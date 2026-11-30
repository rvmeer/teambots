"""A chat's result (deliverable): the file the chat delivers and keeps up to date, like a cost overview, documentation
or a diagram (plan docs/plans/chat-resultaat.md, step 1).

At most one per chat. It is a path in /workspace and a brief (what it must contain, where the data comes from). Every
bot turn in the chat gets the brief in its prompt, so a bot whose work touches the result updates it. A file under
repos/<repo>/ is a repo file: bots change it through a branch and pull request, never in the shared clone. People set
it in the chat menu, bots with the tool deliverable_set (also unasked, when they see that the chat delivers one)."""
import posixpath

from sqlmodel import Session, select

from . import db, events

TITLE_MAX = 120
PATH_MAX = 400
BRIEF_MAX = 2000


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


def repo_of(path: str) -> str:
    """The repo name when the path is a file in /workspace/repos/<repo>/, else ""."""
    parts = path.split("/")
    return parts[1] if len(parts) > 2 and parts[0] == "repos" else ""


def get(session: Session, chat_id: int) -> db.ChatDeliverable | None:
    return session.exec(select(db.ChatDeliverable).where(db.ChatDeliverable.chat_id == chat_id)).first()


def out(d: db.ChatDeliverable | None) -> dict | None:
    if d is None:
        return None
    return {"title": d.title, "path": d.path, "brief": d.brief, "repo": repo_of(d.path),
            "updated_at": d.updated_at.isoformat() if d.updated_at else None}


def chat_deliverables(session: Session, chat_ids: list[int]) -> dict[int, dict]:
    if not chat_ids:
        return {}
    rows = session.exec(select(db.ChatDeliverable).where(db.ChatDeliverable.chat_id.in_(chat_ids))).all()
    return {d.chat_id: out(d) for d in rows}


def _notice(session: Session, chat: db.Chat, text: str) -> None:
    from . import agent
    agent.add_message(session, chat.project_id, chat_id=chat.id, kind="notice", content=text,
                      meta={"deliverable": True})


def set_(session: Session, chat: db.Chat, user: db.User, title: str, path: str, brief: str = "",
         by_bot: db.Bot | None = None) -> db.ChatDeliverable:
    """Sets or changes the chat's result; a notice in the chat says who did it."""
    if chat.archived_at:
        raise ValueError("deze chat is gearchiveerd")
    title = " ".join(str(title or "").split())
    if not title:
        raise ValueError("title is leeg")
    if len(title) > TITLE_MAX:
        raise ValueError(f"title is langer dan {TITLE_MAX} tekens")
    path = clean_path(path)
    brief = str(brief or "").strip()
    if len(brief) > BRIEF_MAX:
        raise ValueError(f"brief is {len(brief)} tekens, het maximum is {BRIEF_MAX}")
    d = get(session, chat.id)
    new = d is None
    if new:
        d = db.ChatDeliverable(project_id=chat.project_id, chat_id=chat.id, title=title, path=path, brief=brief,
                               set_by=user.id)
    elif (d.title, d.path, d.brief) == (title, path, brief):
        return d
    d.title, d.path, d.brief = title, path, brief
    d.set_by, d.set_by_bot, d.updated_at = user.id, by_bot.id if by_bot else None, db.now()
    session.add(d)
    session.commit()
    session.refresh(d)
    who = f"{by_bot.name} namens {user.name or user.email}" if by_bot else (user.name or user.email)
    _notice(session, chat, f"🎯 {who} {'stelde het resultaat van deze chat in' if new else 'wijzigde het resultaat'}"
                           f": [{title}](/workspace/{path})")
    events.publish(chat.project_id, {"type": "chats"})
    return d


def clear(session: Session, chat: db.Chat, user: db.User) -> None:
    d = get(session, chat.id)
    if d is None:
        raise ValueError("deze chat heeft geen resultaat")
    session.delete(d)
    session.commit()
    _notice(session, chat, f"🎯 {user.name or user.email} haalde het resultaat {d.title} weg "
                           f"(het bestand blijft bestaan).")
    events.publish(chat.project_id, {"type": "chats"})


def prompt(session: Session, chat_id: int) -> str:
    """What every bot turn in the chat needs to know about its result."""
    d = get(session, chat_id)
    if d is None:
        return ("## Result of this chat\nThis chat has no result yet. When the work here produces something that "
                "should stay with the chat and be kept up to date (a cost overview, documentation, a diagram, a "
                "report), propose it with deliverable_set. Not every chat needs one.")
    repo = repo_of(d.path)
    how = (f"It is a file in the repo {repo}: change it in your worktree on a branch and through a pull request, "
           "never in /workspace/repos itself." if repo else
           "Update the file in place (read it again just before you change it; people edit it too).")
    return (f"## Result of this chat\n{d.title}: /workspace/{d.path}\n"
            + (f"Brief: {d.brief}\n" if d.brief else "")
            + f"This is what the chat delivers. When your work touches it, update it and say in your answer what "
              f"changed. {how} Use deliverable_set only to change its title, path or brief.")
