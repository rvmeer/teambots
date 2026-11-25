"""Read-only JSON API for assistants: the state of a project, and a person's notifications and approvals, in one call.

Nothing here writes: approving, posting and changing stay in the app. Signed in with the same Microsoft login (the
session cookie) as the app.

Every item has a stable id: a prefix and the database id of the row it comes from, so it never changes when a text
changes.

    q-<Question.id>     open action: a bot asked a person something and waits for their answer
    turn-<Turn.id>      open action: a bot is busy with a task (queued or running)
    apr-<Approval.id>   pending approval: a bot waits for the person who addressed it
    n-<Mention.id>      notification: a message that names the person, or an approval card for them
    p-<Project.id>      a project in GET /api/v1/projects and the status

Each one has a fixed API URL (/api/v1/projects/{project_id}/{actions|approvals|notifications}/{id}) and a web page on
the same path without /api/v1, which opens the chat it comes from. Both keep working after the item is closed; the
API then says so in "status" (open | closed) and "outcome". Every item has the same fields (ITEM_FIELDS), every
response a "generated_at"; times are ISO 8601 in UTC.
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


def page_url(project_id: int, kind: str | None = None, item_id: str | None = None) -> str:
    return f"/projects/{project_id}" + (f"/{kind}/{item_id}" if kind else "")


# Every item, in every endpoint, has exactly these fields (None where one does not apply), so an assistant reads
# them all the same way.
#   type      question | bot_task | approval | mention
#   status    open | closed; outcome says how it closed (answered, expired, done, stopped, error, allow_once,
#             allow_always, deny, read)
#   from      who it comes from; waiting_on: who has to act now (a person or a bot)
ITEM_FIELDS = ("id", "type", "status", "outcome", "title", "summary", "project", "project_id", "channel", "chat_id",
               "message_id", "since", "from", "from_type", "bot", "tool", "waiting_on", "waiting_on_type",
               "waiting_on_handle", "url", "api_url")
SUMMARY_LIMIT = 500


def _person(session: Session, project_id: int, user_id: int | None) -> dict:
    user = session.get(db.User, user_id) if user_id else None
    m = access.membership(session, user, project_id) if user else None
    return {"type": "person", "name": (user.name or user.email) if user else "?", "handle": m.handle if m else ""}


def _bot(bot: db.Bot | None) -> dict:
    return {"type": "bot", "name": bot.name if bot else "?", "handle": bot.handle if bot else ""}


def _text(msg: db.Message | None) -> str:
    text = " ".join((msg.content or "").split()) if msg else ""
    return text if len(text) <= SUMMARY_LIMIT else text[:SUMMARY_LIMIT - 1].rstrip() + "…"


def _item(project: db.Project, chat: db.Chat | None, kind: str, item_id: str, *, type: str, is_open: bool,
          outcome: str | None, title: str, summary: str, since: datetime | None, message_id: int | None,
          sender: dict, waiting_on: dict, bot: db.Bot | None, tool: str | None = None) -> dict:
    out = {"id": item_id, "type": type, "status": "open" if is_open else "closed",
           "outcome": None if is_open else outcome,
           "title": title, "summary": summary, "project": project.name, "project_id": project.id,
           "channel": chat.name if chat else "", "chat_id": chat.id if chat else None, "message_id": message_id,
           "since": iso(since), "from": sender["name"], "from_type": sender["type"],
           "bot": bot.name if bot else None, "tool": tool, "waiting_on": waiting_on["name"],
           "waiting_on_type": waiting_on["type"], "waiting_on_handle": waiting_on["handle"],
           "url": page_url(project.id, kind, item_id), "api_url": "/api/v1" + page_url(project.id, kind, item_id)}
    return out


def project_out(p: db.Project) -> dict:
    """A project as the lists and the status give it: the same names as the items, and a url and api_url."""
    return {"id": f"p-{p.id}", "project": p.name, "project_id": p.id, "since": iso(p.created_at),
            "url": page_url(p.id), "api_url": f"/api/v1/projects/{p.id}/status"}


# ---------------------------------------------------------------- items

def question_out(session: Session, project: db.Project, q: db.Question) -> dict:
    chat, msg = session.get(db.Chat, q.chat_id), session.get(db.Message, q.message_id)
    bot = session.get(db.Bot, q.bot_id)
    fresh = _naive(q.created_at) >= _naive(db.now()) - timedelta(hours=agent.QUESTION_HOURS)
    return _item(project, chat, "actions", f"q-{q.id}", type="question",
                 is_open=q.answered_at is None and fresh,
                 outcome="answered" if q.answered_at else "expired", title=short(msg.content if msg else ""),
                 summary=_text(msg), since=q.created_at, message_id=q.message_id, sender=_bot(bot),
                 waiting_on=_person(session, project.id, q.user_id), bot=bot)


def turn_action_out(session: Session, project: db.Project, t: db.Turn) -> dict:
    chat, bot = session.get(db.Chat, t.chat_id), session.get(db.Bot, t.bot_id)
    trigger = session.get(db.Message, t.trigger_message_id) if t.trigger_message_id else None
    title = short(trigger.content if trigger else "") or f"{bot.name if bot else '?'} is bezig"
    return _item(project, chat, "actions", f"turn-{t.id}", type="bot_task",
                 is_open=t.status in ("queued", "running"),
                 outcome=t.status, title=title, summary=(t.progress or {}).get("activity", "") or _text(trigger),
                 since=t.created_at, message_id=t.trigger_message_id,
                 sender=_person(session, project.id, t.task_by or t.requested_by), waiting_on=_bot(bot), bot=bot)


def approval_out(session: Session, project: db.Project, a: db.Approval, turn: db.Turn) -> dict:
    chat, bot = session.get(db.Chat, turn.chat_id), session.get(db.Bot, turn.bot_id)
    msg = session.get(db.Message, a.message_id) if a.message_id else None
    return _item(project, chat, "approvals", f"apr-{a.id}", type="approval", is_open=a.status == "pending",
                 outcome=a.status, title=f"{bot.name if bot else '?'} wil {a.tool} uitvoeren",
                 summary=agent._summary(a.args or {}), since=msg.created_at if msg else turn.created_at,
                 message_id=a.message_id, sender=_bot(bot),
                 waiting_on=_person(session, project.id, turn.requested_by), bot=bot, tool=a.tool)


def notification_out(session: Session, project: db.Project, m: db.Mention) -> dict:
    chat, msg = session.get(db.Chat, m.chat_id), session.get(db.Message, m.message_id)
    bot = session.get(db.Bot, msg.author_bot_id) if msg and msg.author_bot_id else None
    sender = _bot(bot) if bot else _person(session, project.id, msg.author_user_id if msg else None)
    approval = msg is not None and msg.kind == "approval"
    return _item(project, chat, "notifications", f"n-{m.id}", type="approval" if approval else "mention",
                 is_open=m.read_at is None, outcome="read", title=short(msg.content if msg else ""),
                 summary=_text(msg),
                 since=m.created_at, message_id=m.message_id, sender=sender,
                 waiting_on=_person(session, project.id, m.user_id), bot=bot,
                 tool=_card_tool(session, msg) if approval else None)


def _card_tool(session: Session, msg: db.Message) -> str | None:
    row = session.exec(select(db.Approval).where(db.Approval.message_id == msg.id)).first()
    return row.tool if row else (msg.meta or {}).get("tool")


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
    return {"generated_at": iso(db.now()), "projects": [project_out(p) for p in _my_projects(session, user)]}


@router.get("/projects/{project_id}/status")
def status(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    return {"generated_at": iso(db.now()), **project_out(p), "open_actions": open_actions(session, p),
            "pending_approvals": _pending_approvals(session, p)}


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
    return {"generated_at": iso(db.now()), "notifications": out[:LIST_LIMIT]}


@router.get("/me/approvals")
def my_approvals(user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """Approvals that wait for this person (they addressed the bot), over all their projects."""
    out = [a for p in _my_projects(session, user) for a in _pending_approvals(session, p, user)]
    return {"generated_at": iso(db.now()), "approvals": sorted(out, key=lambda a: a["since"] or "")}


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


@pages.get("/projects/{project_id}", include_in_schema=False)
def project_page(project_id: int, request: Request, session: Session = Depends(db.get_session)):
    return _page(request, session, project_id, lambda u, p: {})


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
