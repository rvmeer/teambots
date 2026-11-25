"""Read-only JSON API for assistants: the state of a project, and a person's notifications and approvals, in one call.

Nothing here writes: approving, posting and changing stay in the app. Signed in with the same Microsoft login (the
session cookie) as the app.

Every item has a stable id: a prefix and the database id of the row it comes from, so it never changes when a text
changes.

    q-<Question.id>     open action: a bot asked a person something and waits for their answer
    turn-<Turn.id>      open action: a bot is busy with a task (queued or running)
    apr-<Approval.id>   pending approval: a bot waits for the person who addressed it
    n-<Mention.id>      notification: a message that names the person, or an approval card for them

Each one has a fixed API URL (/api/v1/projects/{project_id}/{actions|approvals|notifications}/{id}) and a web page on
the same path without /api/v1, which opens the chat it comes from. Both keep working after the item is closed; the
API then says so in "status".
"""
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from .. import access, agent, db
from ..auth import current_user

router = APIRouter(prefix="/api/v1")
pages = APIRouter()

TITLE_LIMIT = 120
LIST_LIMIT = 200


def iso(t: datetime | None) -> str | None:
    """ISO 8601 in UTC with a Z; SQLite gives back naive datetimes, which are UTC."""
    if t is None:
        return None
    t = t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def short(text: str, limit: int = TITLE_LIMIT) -> str:
    """The first non-empty line, without markdown heading marks, cut at the limit."""
    line = next((ln.strip().lstrip("#").strip() for ln in (text or "").splitlines() if ln.strip()), "")
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


def page_url(project_id: int, kind: str, item_id: str) -> str:
    return f"/projects/{project_id}/{kind}/{item_id}"


def _person(session: Session, project_id: int, user_id: int | None) -> dict:
    user = session.get(db.User, user_id) if user_id else None
    m = access.membership(session, user, project_id) if user else None
    return {"type": "person", "name": (user.name or user.email) if user else "?", "handle": m.handle if m else ""}


def _bot(bot: db.Bot | None) -> dict:
    return {"type": "bot", "name": bot.name if bot else "?", "handle": bot.handle if bot else ""}


def _waiting(who: dict) -> dict:
    return {"waiting_on": who["name"], "waiting_on_type": who["type"], "waiting_on_handle": who["handle"]}


def _base(project: db.Project, chat: db.Chat | None, kind: str, item_id: str, since: datetime | None,
          message_id: int | None) -> dict:
    return {"id": item_id, "project": project.name, "project_id": project.id,
            "channel": chat.name if chat else "", "chat_id": chat.id if chat else None, "message_id": message_id,
            "since": iso(since), "url": page_url(project.id, kind, item_id),
            "api_url": "/api/v1" + page_url(project.id, kind, item_id)}


# ---------------------------------------------------------------- items

def question_out(session: Session, project: db.Project, q: db.Question) -> dict:
    chat, msg = session.get(db.Chat, q.chat_id), session.get(db.Message, q.message_id)
    bot = session.get(db.Bot, q.bot_id)
    open_ = q.answered_at is None and _naive(q.created_at) >= _naive(db.now()) - timedelta(hours=agent.QUESTION_HOURS)
    return {**_base(project, chat, "actions", f"q-{q.id}", q.created_at, q.message_id),
            "type": "question", "title": short(msg.content if msg else ""),
            **_waiting(_person(session, project.id, q.user_id)), "bot": bot.name if bot else "?",
            "status": "open" if open_ else ("answered" if q.answered_at else "expired")}


def turn_action_out(session: Session, project: db.Project, t: db.Turn) -> dict:
    chat, bot = session.get(db.Chat, t.chat_id), session.get(db.Bot, t.bot_id)
    trigger = session.get(db.Message, t.trigger_message_id) if t.trigger_message_id else None
    title = short(trigger.content if trigger else "") or f"{bot.name if bot else '?'} is bezig"
    return {**_base(project, chat, "actions", f"turn-{t.id}", t.created_at, t.trigger_message_id),
            "type": "bot_task", "title": title, **_waiting(_bot(bot)), "bot": bot.name if bot else "?",
            "requested_by": _person(session, project.id, t.task_by or t.requested_by)["name"],
            "activity": (t.progress or {}).get("activity", ""),
            "status": "open" if t.status in ("queued", "running") else t.status}


def approval_out(session: Session, project: db.Project, a: db.Approval, turn: db.Turn) -> dict:
    chat, bot = session.get(db.Chat, turn.chat_id), session.get(db.Bot, turn.bot_id)
    msg = session.get(db.Message, a.message_id) if a.message_id else None
    summary = agent._summary(a.args or {})
    return {**_base(project, chat, "approvals", f"apr-{a.id}", msg.created_at if msg else turn.created_at,
                    a.message_id),
            "type": "approval", "title": f"{bot.name if bot else '?'} wil {a.tool} uitvoeren", "tool": a.tool,
            "summary": summary, **_waiting(_person(session, project.id, turn.requested_by)),
            "bot": bot.name if bot else "?", "status": "open" if a.status == "pending" else a.status}


def notification_out(session: Session, project: db.Project, m: db.Mention) -> dict:
    chat, msg = session.get(db.Chat, m.chat_id), session.get(db.Message, m.message_id)
    if msg and msg.author_bot_id:
        bot = session.get(db.Bot, msg.author_bot_id)
        author, bot_name = (bot.name if bot else "?"), (bot.name if bot else "?")
    else:
        author, bot_name = _person(session, project.id, msg.author_user_id if msg else None)["name"], None
    return {**_base(project, chat, "notifications", f"n-{m.id}", m.created_at, m.message_id),
            "type": "approval" if msg and msg.kind == "approval" else "mention",
            "summary": short(msg.content if msg else ""), "from": author, "bot": bot_name,
            "status": "unread" if m.read_at is None else "read"}


def _naive(t: datetime) -> datetime:
    return t.replace(tzinfo=None) if t.tzinfo is None else t.astimezone(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------- queries

def _live_chats(session: Session, project_id: int, archived: bool = False) -> dict[int, db.Chat]:
    """Deleted chats are gone for everyone; archived chats take no new messages, so nothing in them is open (but a
    notification from one is still worth reading)."""
    q = select(db.Chat).where(db.Chat.project_id == project_id, db.Chat.deleted_at == None)  # noqa: E711
    if not archived:
        q = q.where(db.Chat.archived_at == None)  # noqa: E711
    return {c.id: c for c in session.exec(q).all()}


def open_actions(session: Session, project: db.Project) -> list[dict]:
    chats = _live_chats(session, project.id)
    if not chats:
        return []
    since = db.now() - timedelta(hours=agent.QUESTION_HOURS)
    questions = session.exec(select(db.Question).where(
        db.Question.chat_id.in_(chats), db.Question.answered_at == None,  # noqa: E711
        db.Question.created_at >= since).order_by(db.Question.id)).all()
    turns = session.exec(select(db.Turn).where(db.Turn.chat_id.in_(chats),
                                               db.Turn.status.in_(["queued", "running"])).order_by(db.Turn.id)).all()
    out = [question_out(session, project, q) for q in questions] + [turn_action_out(session, project, t) for t in turns]
    return sorted(out, key=lambda a: a["since"] or "")


def _pending_approvals(session: Session, project: db.Project, user: db.User | None = None) -> list[dict]:
    chats = _live_chats(session, project.id)
    if not chats:
        return []
    q = select(db.Approval, db.Turn).join(db.Turn, db.Turn.id == db.Approval.turn_id).where(
        db.Turn.chat_id.in_(chats), db.Approval.status == "pending")
    if user is not None:
        q = q.where(db.Turn.requested_by == user.id)
    return [approval_out(session, project, a, t) for a, t in session.exec(q.order_by(db.Approval.id)).all()]


def _my_projects(session: Session, user: db.User) -> list[db.Project]:
    return session.exec(select(db.Project).join(db.Membership, db.Membership.project_id == db.Project.id).where(
        db.Membership.user_id == user.id, db.Membership.removed_at == None,  # noqa: E711
        db.Project.archived_at == None).order_by(db.Project.id)).all()  # noqa: E711


def _parse_id(item_id: str, prefix: str) -> int:
    head, _, num = item_id.partition("-")
    if head != prefix or not num.isdigit():
        raise HTTPException(404, "Niet gevonden")
    return int(num)


# ---------------------------------------------------------------- endpoints

@router.get("/projects")
def projects(user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """The projects this person is a member of, so an assistant knows which ids to ask for."""
    return {"projects": [{"id": p.id, "name": p.name, "status_url": f"/api/v1/projects/{p.id}/status"}
                         for p in _my_projects(session, user)]}


@router.get("/projects/{project_id}/status")
def status(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    return {"project": p.name, "project_id": p.id, "generated_at": iso(db.now()),
            "open_actions": open_actions(session, p), "pending_approvals": _pending_approvals(session, p)}


@router.get("/me/notifications")
def my_notifications(include_read: bool = False, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    """Messages that name this person and approval cards for them, over all their projects; unread unless asked."""
    out = []
    for p in _my_projects(session, user):
        chats = _live_chats(session, p.id, archived=True)
        if not chats:
            continue
        q = select(db.Mention).where(db.Mention.user_id == user.id, db.Mention.chat_id.in_(chats))
        if not include_read:
            q = q.where(db.Mention.read_at == None)  # noqa: E711
        out += [notification_out(session, p, m) for m in session.exec(q.order_by(db.Mention.id.desc())
                                                                      .limit(LIST_LIMIT)).all()]
    out.sort(key=lambda n: int(n["id"][2:]), reverse=True)  # mention ids rise with time, finer than "since"
    return {"notifications": out[:LIST_LIMIT]}


@router.get("/me/approvals")
def my_approvals(user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """Approvals that wait for this person (they addressed the bot), over all their projects."""
    out = [a for p in _my_projects(session, user) for a in _pending_approvals(session, p, user)]
    return {"approvals": sorted(out, key=lambda a: a["since"] or "")}


def _action(session: Session, p: db.Project, action_id: str) -> dict:
    head = action_id.partition("-")[0]
    if head == "q":
        row = session.get(db.Question, _parse_id(action_id, "q"))
        chat = session.get(db.Chat, row.chat_id) if row else None
        if row and chat and chat.project_id == p.id and chat.deleted_at is None:
            return question_out(session, p, row)
    elif head == "turn":
        row = session.get(db.Turn, _parse_id(action_id, "turn"))
        chat = session.get(db.Chat, row.chat_id) if row else None
        if row and chat and chat.project_id == p.id and chat.deleted_at is None:
            return turn_action_out(session, p, row)
    raise HTTPException(404, "Actie niet gevonden")


def _approval(session: Session, p: db.Project, approval_id: str) -> dict:
    row = session.get(db.Approval, _parse_id(approval_id, "apr"))
    turn = session.get(db.Turn, row.turn_id) if row else None
    chat = session.get(db.Chat, turn.chat_id) if turn else None
    if not (chat and chat.project_id == p.id and chat.deleted_at is None):
        raise HTTPException(404, "Goedkeuring niet gevonden")
    return approval_out(session, p, row, turn)


def _notification(session: Session, p: db.Project, user: db.User, notification_id: str) -> dict:
    row = session.get(db.Mention, _parse_id(notification_id, "n"))
    chat = session.get(db.Chat, row.chat_id) if row else None
    if not (row and row.user_id == user.id and chat and chat.project_id == p.id and chat.deleted_at is None):
        raise HTTPException(404, "Melding niet gevonden")  # someone else's notification does not exist for you
    return notification_out(session, p, row)


@router.get("/projects/{project_id}/actions/{action_id}")
def action(project_id: int, action_id: str, user: db.User = Depends(current_user),
           session: Session = Depends(db.get_session)):
    return _action(session, access.member_project(session, user, project_id), action_id)


@router.get("/projects/{project_id}/approvals/{approval_id}")
def approval(project_id: int, approval_id: str, user: db.User = Depends(current_user),
             session: Session = Depends(db.get_session)):
    return _approval(session, access.member_project(session, user, project_id), approval_id)


@router.get("/projects/{project_id}/notifications/{notification_id}")
def notification(project_id: int, notification_id: str, user: db.User = Depends(current_user),
                 session: Session = Depends(db.get_session)):
    return _notification(session, access.member_project(session, user, project_id), user, notification_id)


# ---------------------------------------------------------------- web pages

def _page(request: Request, session: Session, project_id: int, find) -> RedirectResponse:
    """The web page of an item opens its chat in the app; signed out, it goes through the login and back here."""
    try:
        user = current_user(request, session)
    except HTTPException:
        return RedirectResponse(f"/auth/login?next={quote(request.url.path)}", status_code=302)
    item = find(user, access.member_project(session, user, project_id))
    target = f"/?project={project_id}" + (f"&chat={item['chat_id']}" if item.get("chat_id") else "")
    if item.get("message_id"):
        target += f"&message={item['message_id']}"
    return RedirectResponse(target, status_code=302)


@pages.get("/projects/{project_id}/actions/{action_id}", include_in_schema=False)
def action_page(project_id: int, action_id: str, request: Request, session: Session = Depends(db.get_session)):
    return _page(request, session, project_id, lambda u, p: _action(session, p, action_id))


@pages.get("/projects/{project_id}/approvals/{approval_id}", include_in_schema=False)
def approval_page(project_id: int, approval_id: str, request: Request, session: Session = Depends(db.get_session)):
    return _page(request, session, project_id, lambda u, p: _approval(session, p, approval_id))


@pages.get("/projects/{project_id}/notifications/{notification_id}", include_in_schema=False)
def notification_page(project_id: int, notification_id: str, request: Request,
                      session: Session = Depends(db.get_session)):
    return _page(request, session, project_id, lambda u, p: _notification(session, p, u, notification_id))
