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
from datetime import datetime
from urllib.parse import quote

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session, select

from .. import access, agent, db, tools
from ..auth import current_user, signed_in_user
from .chats import live_turn_rows, mention_filter
from .projects import member_projects

router = APIRouter(prefix="/api/v1")
pages = APIRouter()

TITLE_LIMIT = 120
LIST_LIMIT = 200


def short(text: str, limit: int = TITLE_LIMIT) -> str:
    """The first non-empty line, without markdown heading marks, cut at the limit."""
    line = next((ln.strip().lstrip("#").strip() for ln in (text or "").splitlines() if ln.strip()), "")
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


def page_url(project_id: int, kind: str | None = None, item_id: str | None = None) -> str:
    return f"/projects/{project_id}" + (f"/{kind}/{item_id}" if kind else "")


# ---------------------------------------------------------------- response models (also the OpenAPI spec)

Who = Literal["person", "bot"]


class Item(BaseModel):
    """An open action, approval or notification. Every item, in every endpoint, has exactly these fields (null where
    one does not apply), so an assistant reads them all the same way."""
    model_config = ConfigDict(populate_by_name=True)
    id: str = Field(description="Stable id: q-<n> question, turn-<n> bot task, apr-<n> approval, n-<n> notification",
                    examples=["q-12"])
    type: Literal["question", "bot_task", "approval", "mention"]
    status: Literal["open", "closed"]
    outcome: Optional[str] = Field(description="How it closed: answered, expired, done, stopped, error, allow_once, "
                                               "allow_always, deny, read; null while open")
    title: str
    summary: str
    project: str = Field(description="Project name")
    project_id: int
    channel: str = Field(description="Name of the chat it comes from")
    chat_id: Optional[int]
    message_id: Optional[int] = Field(description="The chat message it comes from")
    since: Optional[str] = Field(description="ISO 8601 in UTC", examples=["2026-11-25T12:00:00Z"])
    from_: str = Field(alias="from", description="Who it comes from")
    from_type: Who
    bot: Optional[str]
    tool: Optional[str] = Field(description="For approvals: the tool the bot wants to run")
    waiting_on: str = Field(description="Who has to act now")
    waiting_on_type: Who
    waiting_on_handle: str = Field(description="Their @handle in the project")
    url: str = Field(description="Web page that opens the chat", examples=["/projects/3/actions/q-12"])
    api_url: str = Field(examples=["/api/v1/projects/3/actions/q-12"])


class ProjectRef(BaseModel):
    id: str = Field(examples=["p-3"])
    project: str
    project_id: int
    since: Optional[str]
    url: str
    api_url: str = Field(description="The project's status")


class Generated(BaseModel):
    generated_at: str = Field(description="ISO 8601 in UTC")


class ProjectList(Generated):
    projects: list[ProjectRef]


class Status(Generated, ProjectRef):
    open_actions: list[Item] = Field(description="Open questions of bots to people, and bots busy with a task")
    pending_approvals: list[Item]


class NotificationList(Generated):
    notifications: list[Item]


class ApprovalList(Generated):
    approvals: list[Item]


ITEM_FIELDS = tuple(f.alias or name for name, f in Item.model_fields.items())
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
           "since": db.iso_z(since), "from": sender["name"], "from_type": sender["type"],
           "bot": bot.name if bot else None, "tool": tool, "waiting_on": waiting_on["name"],
           "waiting_on_type": waiting_on["type"], "waiting_on_handle": waiting_on["handle"],
           "url": page_url(project.id, kind, item_id), "api_url": "/api/v1" + page_url(project.id, kind, item_id)}
    return out


def project_out(p: db.Project) -> dict:
    """A project as the lists and the status give it: the same names as the items, and a url and api_url."""
    return {"id": f"p-{p.id}", "project": p.name, "project_id": p.id, "since": db.iso_z(p.created_at),
            "url": page_url(p.id), "api_url": f"/api/v1/projects/{p.id}/status"}


# ---------------------------------------------------------------- items

def question_out(session: Session, project: db.Project, q: db.Question) -> dict:
    chat, msg = session.get(db.Chat, q.chat_id), session.get(db.Message, q.message_id)
    bot = session.get(db.Bot, q.bot_id)
    return _item(project, chat, "actions", f"q-{q.id}", type="question", is_open=agent.question_is_open(q),
                 outcome="answered" if q.answered_at else "expired", title=short(msg.content if msg else ""),
                 summary=_text(msg), since=q.created_at, message_id=q.message_id, sender=_bot(bot),
                 waiting_on=_person(session, project.id, q.user_id), bot=bot)


def turn_action_out(session: Session, project: db.Project, t: db.Turn) -> dict:
    chat, bot = session.get(db.Chat, t.chat_id), session.get(db.Bot, t.bot_id)
    trigger = session.get(db.Message, t.trigger_message_id) if t.trigger_message_id else None
    title = short(trigger.content if trigger else "") or f"{bot.name if bot else '?'} is bezig"
    return _item(project, chat, "actions", f"turn-{t.id}", type="bot_task",
                 is_open=t.status in db.LIVE_TURN,
                 outcome=t.status, title=title, summary=(t.progress or {}).get("activity", "") or _text(trigger),
                 since=t.created_at, message_id=t.trigger_message_id,
                 sender=_person(session, project.id, t.task_by or t.requested_by), waiting_on=_bot(bot), bot=bot)


def approval_out(session: Session, project: db.Project, a: db.Approval, turn: db.Turn) -> dict:
    chat, bot = session.get(db.Chat, turn.chat_id), session.get(db.Bot, turn.bot_id)
    msg = session.get(db.Message, a.message_id) if a.message_id else None
    return _item(project, chat, "approvals", f"apr-{a.id}", type="approval", is_open=a.status == "pending",
                 outcome=a.status, title=f"{bot.name if bot else '?'} wil {a.tool} uitvoeren",
                 summary=tools.summary(a.args or {}), since=msg.created_at if msg else turn.created_at,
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
    questions = session.exec(agent.open_questions(list(chats))).all()
    out = [question_out(session, project, q) for q in questions]
    out += [turn_action_out(session, project, t) for t in live_turn_rows(session, list(chats))]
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
    return [p for p, _ in member_projects(session, user)]


def _parse_id(item_id: str, prefix: str) -> int:
    head, _, num = item_id.partition("-")
    if head != prefix or not num.isdigit():
        raise HTTPException(404, "Niet gevonden")
    return int(num)


# ---------------------------------------------------------------- endpoints

@router.get("/projects", response_model=ProjectList)
def projects(user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """The projects this person is a member of, so an assistant knows which ids to ask for."""
    return {"generated_at": db.iso_z(db.now()), "projects": [project_out(p) for p in _my_projects(session, user)]}


@router.get("/projects/{project_id}/status", response_model=Status)
def status(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    return {"generated_at": db.iso_z(db.now()), **project_out(p), "open_actions": open_actions(session, p),
            "pending_approvals": _pending_approvals(session, p)}


@router.get("/me/notifications", response_model=NotificationList)
def my_notifications(include_read: bool = False, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    """Messages that name this person and approval cards for them, over all their projects; unread unless asked."""
    out = []
    for p in _my_projects(session, user):
        chats = _live_chats(session, p.id, archived=True)
        if not chats:
            continue
        q = select(db.Mention).where(*mention_filter(user, list(chats), unread_only=not include_read))
        out += [notification_out(session, p, m) for m in session.exec(q.order_by(db.Mention.id.desc())
                                                                      .limit(LIST_LIMIT)).all()]
    out.sort(key=lambda n: int(n["id"][2:]), reverse=True)  # mention ids rise with time, finer than "since"
    return {"generated_at": db.iso_z(db.now()), "notifications": out[:LIST_LIMIT]}


@router.get("/me/approvals", response_model=ApprovalList)
def my_approvals(user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """Approvals that wait for this person (they addressed the bot), over all their projects."""
    out = [a for p in _my_projects(session, user) for a in _pending_approvals(session, p, user)]
    return {"generated_at": db.iso_z(db.now()), "approvals": sorted(out, key=lambda a: a["since"] or "")}


def _action(session: Session, p: db.Project, action_id: str) -> dict:
    kinds = {"q": (db.Question, question_out), "turn": (db.Turn, turn_action_out)}
    model, out = kinds.get(action_id.partition("-")[0], (None, None))
    if model is None:
        raise HTTPException(404, "Actie niet gevonden")
    row = session.get(model, _parse_id(action_id, action_id.partition("-")[0]))
    access.project_chat(session, p, row.chat_id if row else None, "Actie")
    return out(session, p, row)


def _approval(session: Session, p: db.Project, approval_id: str) -> dict:
    row = session.get(db.Approval, _parse_id(approval_id, "apr"))
    turn = session.get(db.Turn, row.turn_id) if row else None
    access.project_chat(session, p, turn.chat_id if turn else None, "Goedkeuring")
    return approval_out(session, p, row, turn)


def _notification(session: Session, p: db.Project, user: db.User, notification_id: str) -> dict:
    row = session.get(db.Mention, _parse_id(notification_id, "n"))
    mine = row is not None and row.user_id == user.id  # someone else's notification does not exist for you
    access.project_chat(session, p, row.chat_id if mine else None, "Melding")
    return notification_out(session, p, row)


@router.get("/projects/{project_id}/actions/{action_id}", response_model=Item)
def action(project_id: int, action_id: str, user: db.User = Depends(current_user),
           session: Session = Depends(db.get_session)):
    return _action(session, access.member_project(session, user, project_id), action_id)


@router.get("/projects/{project_id}/approvals/{approval_id}", response_model=Item)
def approval(project_id: int, approval_id: str, user: db.User = Depends(current_user),
             session: Session = Depends(db.get_session)):
    return _approval(session, access.member_project(session, user, project_id), approval_id)


@router.get("/projects/{project_id}/notifications/{notification_id}",
             response_model=Item)
def notification(project_id: int, notification_id: str, user: db.User = Depends(current_user),
                 session: Session = Depends(db.get_session)):
    return _notification(session, access.member_project(session, user, project_id), user, notification_id)


# ---------------------------------------------------------------- web pages

def _page(request: Request, session: Session, project_id: int, find) -> RedirectResponse:
    """The web page of an item opens its chat in the app; signed out, it goes through the login and back here."""
    user = signed_in_user(request, session)
    if user is None:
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
