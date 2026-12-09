"""Project chats: people talk with each other and address bots with @handle."""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, select

from .. import access, agent, auth, chat_notes, db, deliverables, events, router as mention_router, tools, workitems
from ..auth import current_user

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")


class ChatIn(BaseModel):
    name: str


class ChatPatch(BaseModel):
    """Chat settings; a field left out stays as it is."""
    name: str | None = None
    intent: str | None = None
    notes: str | None = None


class ChatOrderIn(BaseModel):
    ids: list[int]  # the chats in their new order; chats left out keep their place behind these


class MessageIn(BaseModel):
    content: str


class MentionPick(BaseModel):
    handle: str | None = None  # None: none of these, forget the options


class DecisionIn(BaseModel):
    decision: str


class DeliverableIn(BaseModel):
    title: str
    path: str = ""
    brief: str = ""
    kind: str = "file"  # file | url
    url: str = ""
    sort: int | None = None


class ResultCommentsIn(BaseModel):
    bot_id: int
    content: str


class WorkItemIn(BaseModel):
    ref: str  # AB#123, 123, repo#12 or the item's link


def can_delete(session: Session, c: db.Chat, user: db.User) -> bool:
    """Only an archived chat can be deleted, and only by whoever added it or an owner of the project."""
    return c.archived_at is not None and (c.created_by == user.id or access.is_owner(session, user, c.project_id))


def mention_filter(user: db.User, chat_ids: list[int], unread_only: bool = True) -> list:
    """The conditions for this person's mentions in these chats (unread only, unless asked)."""
    conds = [db.Mention.user_id == user.id, db.Mention.chat_id.in_(chat_ids)]
    return conds + [db.Mention.read_at == None] if unread_only else conds  # noqa: E711


def unread_mentions(session: Session, user: db.User, chat_ids: list[int]) -> dict[int, int]:
    """Per chat: how many messages naming this person they have not seen yet."""
    if not chat_ids:
        return {}
    rows = session.exec(select(db.Mention.chat_id, func.count()).where(*mention_filter(user, chat_ids))
                        .group_by(db.Mention.chat_id)).all()
    return dict(rows)


def live_turn_rows(session: Session, chat_ids: list[int]) -> list[db.Turn]:
    """The bot turns in these chats that are queued or running, oldest first."""
    if not chat_ids:
        return []
    return session.exec(select(db.Turn).where(db.Turn.chat_id.in_(chat_ids), db.Turn.status.in_(db.LIVE_TURN))
                        .order_by(db.Turn.id)).all()


def live_turns(session: Session, chat_ids: list[int]) -> dict[int, list[int]]:
    """Per chat: the bot turns that are queued or running, so the sidebar can show that a bot is busy there."""
    out: dict[int, list[int]] = {}
    for t in live_turn_rows(session, chat_ids):
        out.setdefault(t.chat_id, []).append(t.id)
    return out


def chat_out(session: Session, c: db.Chat, user: db.User, unread: int = 0, live: list[int] | None = None,
             owner: bool | None = None, items: list[dict] | None = None, results: list[dict] | None = None) -> dict:
    if owner is not None:
        deletable = c.archived_at is not None and (c.created_by == user.id or owner)
    else:
        deletable = can_delete(session, c, user)
    if items is None:
        items = workitems.chat_items(session, [c.id]).get(c.id, [])
    if results is None:
        results = deliverables.chat_deliverables(session, [c.id]).get(c.id, [])
    return {"id": c.id, "name": c.name, "created_by": c.created_by, "archived": c.archived_at is not None,
            "can_delete": deletable, "unread": unread, "live_turns": live or [], "work_items": items,
            "deliverables": results, "deliverable": results[0] if results else None}


def chats_out(session: Session, p: db.Project, user: db.User) -> list[dict]:
    rows = session.exec(select(db.Chat).where(db.Chat.project_id == p.id,
                                     db.Chat.deleted_at == None)  # noqa: E711
                       .order_by(db.Chat.sort, db.Chat.id)).all()
    ids = [c.id for c in rows]
    unread, live = unread_mentions(session, user, ids), live_turns(session, ids)
    owner = access.is_owner(session, user, p.id)
    items = workitems.chat_items(session, ids)
    results = deliverables.chat_deliverables(session, ids)
    return [chat_out(session, c, user, unread.get(c.id, 0), live.get(c.id), owner, items.get(c.id, []),
                     results.get(c.id, [])) for c in rows]


@router.get("/projects/{project_id}/chats")
def list_chats(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    return chats_out(session, p, user)


@router.put("/projects/{project_id}/chats/order")
def order_chats(project_id: int, body: ChatOrderIn, user: db.User = Depends(current_user),
                session: Session = Depends(db.get_session)):
    """Every member may drag the chats into another order; the sidebar is the same for everyone."""
    p = access.member_project(session, user, project_id)
    rows = session.exec(select(db.Chat).where(db.Chat.project_id == p.id, db.Chat.deleted_at == None)  # noqa: E711
                        .order_by(db.Chat.sort, db.Chat.id)).all()
    by_id = {c.id: c for c in rows}
    picked = list(dict.fromkeys(i for i in body.ids if i in by_id))
    rest = [c.id for c in rows if c.id not in set(picked)]
    for n, cid in enumerate(picked + rest, start=1):
        by_id[cid].sort = n
        session.add(by_id[cid])
    session.commit()
    events.publish(p.id, {"type": "chats"})
    return chats_out(session, p, user)


@router.post("/projects/{project_id}/chats")
def create_chat(project_id: int, body: ChatIn, user: db.User = Depends(current_user),
                session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    if not body.name.strip():
        raise HTTPException(400, "Naam is verplicht")
    c = db.Chat(project_id=p.id, name=body.name.strip(), created_by=user.id, sort=db.next_chat_sort(session, p.id))
    session.add(c)
    session.commit()
    session.refresh(c)
    events.publish(p.id, {"type": "chats"})
    return chat_out(session, c, user)


@router.patch("/chats/{chat_id}")
def update_chat(chat_id: int, body: ChatPatch, user: db.User = Depends(current_user),
                session: Session = Depends(db.get_session)):
    """Name, intent and notes (chat_notes.py); every member may, like renaming. Bots change neither name nor intent:
    they have no token for this API, and their notes tools are in chat_tools.py."""
    c, p = access.member_chat(session, user, chat_id)
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(400, "Naam is verplicht")
        c.name = body.name.strip()
    try:
        if body.intent is not None and body.intent.strip() != c.intent:
            chat_notes.set_intent(session, c, body.intent)
        if body.notes is not None:
            chat_notes.set_notes(session, c, body.notes, user=user)
    except ValueError as e:
        raise HTTPException(409 if c.archived_at else 400, str(e))
    session.add(c)
    session.commit()
    events.publish(p.id, {"type": "chats"})
    if body.intent is not None or body.notes is not None:
        chat_notes.changed(c)
    return chat_out(session, c, user)


@router.get("/chats/{chat_id}/settings")
def chat_settings(chat_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    c, p = access.member_chat(session, user, chat_id)
    return chat_notes.settings(session, c)


@router.delete("/chats/{chat_id}")
async def delete_chat(chat_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """Soft delete, like bots: the chat disappears for everyone; its messages stay in the database.
    Only an archived chat, and only by whoever added it or an owner of the project."""
    c, p = access.member_chat(session, user, chat_id)
    if c.archived_at is None:
        raise HTTPException(409, "Archiveer de chat eerst; alleen een gearchiveerde chat kan verwijderd worden")
    if not can_delete(session, c, user):
        raise HTTPException(403, "Alleen wie de chat heeft toegevoegd of een eigenaar van het project mag deze chat verwijderen")
    c.deleted_at = db.now()
    session.add(c)
    session.commit()
    await agent.stop_chat_turns(c.id)
    events.publish(p.id, {"type": "chats"})
    task = asyncio.get_running_loop().create_task(_remove_worktrees(p.id, c.id))  # may start the computer
    _cleanups.add(task)
    task.add_done_callback(_cleanups.discard)
    return {"ok": True}


_cleanups: set[asyncio.Task] = set()


async def _remove_worktrees(project_id: int, chat_id: int) -> None:
    from ..coding import remove_worktrees
    from ..sandbox import get_sandbox
    try:
        await remove_worktrees(get_sandbox(), project_id, chat_id)
    except Exception:
        log.exception("could not remove the worktrees of chat %s", chat_id)


@router.post("/chats/{chat_id}/read")
def mark_read(chat_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """The person has seen this chat: their mentions in it are no longer unread."""
    c, p = access.member_chat(session, user, chat_id)
    rows = session.exec(select(db.Mention).where(db.Mention.chat_id == c.id, db.Mention.user_id == user.id,
                                                 db.Mention.read_at == None)).all()  # noqa: E711
    for m in rows:
        m.read_at = db.now()
        session.add(m)
    session.commit()
    if rows:  # other tabs of the same person clear the badge too
        events.publish(p.id, {"type": "mention_read", "chat_id": c.id, "user_id": user.id})
    return {"ok": True}


@router.post("/chats/{chat_id}/archive")
async def archive_chat(chat_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """Archive: the chat stays readable but takes no new messages; running bot turns are stopped.
    Every project member may archive (it can be undone), unlike deleting."""
    c, p = access.member_chat(session, user, chat_id)
    if c.archived_at is None:
        c.archived_at = db.now()
        session.add(c)
        session.commit()
        workitems.archived_notice(session, c)
    await agent.stop_chat_turns(c.id)
    events.publish(p.id, {"type": "chats"})
    return chat_out(session, c, user)


@router.delete("/chats/{chat_id}/archive")
def unarchive_chat(chat_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """Every project member may bring an archived chat back."""
    c, p = access.member_chat(session, user, chat_id)
    c.archived_at = None
    session.add(c)
    session.commit()
    events.publish(p.id, {"type": "chats"})
    return chat_out(session, c, user)


async def _link(session: Session, c: db.Chat, user: db.User, ref: str) -> db.ChatWorkItem:
    try:
        return await workitems.link(session, c, user, ref)
    except auth.ReloginRequired:
        raise HTTPException(401, "relogin")
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/chats/{chat_id}/work-items")
async def link_work_item(chat_id: int, body: WorkItemIn, user: db.User = Depends(current_user),
                         session: Session = Depends(db.get_session)):
    """Links an Azure DevOps work item or GitHub issue to the chat; its status then follows the PRs (workitems.py).
    The item is read with this person's token, so only what they can see can be linked."""
    c, p = access.member_chat(session, user, chat_id)
    if c.archived_at:
        raise HTTPException(409, "Deze chat is gearchiveerd")
    return workitems.item_out(await _link(session, c, user, body.ref))


@router.delete("/chats/{chat_id}/work-items/{item_id}")
def unlink_work_item(chat_id: int, item_id: int, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    c, p = access.member_chat(session, user, chat_id)
    try:
        workitems.unlink(session, c, item_id, user)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@router.post("/projects/{project_id}/work-item-chat")
async def work_item_chat(project_id: int, body: WorkItemIn, user: db.User = Depends(current_user),
                         session: Session = Depends(db.get_session)):
    """The chat for a work item: the one already linked, or a new chat named after the item and linked to it."""
    p = access.member_project(session, user, project_id)
    try:
        ref = workitems.parse_ref(p, body.ref)
    except ValueError as e:
        raise HTTPException(400, str(e))
    c = workitems.find_chat(session, p.id, ref)
    if c is not None:
        return chat_out(session, c, user)
    try:
        item = await workitems.fetch_item(p, user.id, ref)
    except auth.ReloginRequired:
        raise HTTPException(401, "relogin")
    except ValueError as e:
        raise HTTPException(400, str(e))
    c = db.Chat(project_id=p.id, name=f"{workitems.label(p.scm_provider, ref)} {item['title']}"[:80].strip(),
                created_by=user.id, sort=db.next_chat_sort(session, p.id))
    session.add(c)
    session.commit()
    session.refresh(c)
    await _link(session, c, user, ref)
    events.publish(p.id, {"type": "chats"})
    return chat_out(session, c, user)


@router.get("/chats/{chat_id}/messages")
def list_messages(chat_id: int, before: int | None = None, limit: int = 50, user: db.User = Depends(current_user),
                  session: Session = Depends(db.get_session)):
    c, _ = access.member_chat(session, user, chat_id)
    q = select(db.Message).where(db.Message.chat_id == c.id)
    if before:
        q = q.where(db.Message.id < before)
    rows = session.exec(q.order_by(db.Message.id.desc()).limit(max(1, min(limit, 200)))).all()
    return [agent.message_out(session, m) for m in reversed(rows)]


@router.post("/chats/{chat_id}/messages")
async def post_message(chat_id: int, body: MessageIn, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    c, p = access.member_chat(session, user, chat_id)
    m = await post_text(session, user, c, p, body.content)
    return agent.message_out(session, m)


async def post_text(session: Session, user: db.User, c: db.Chat, p: db.Project, content: str,
                    extra_meta: dict | None = None) -> db.Message:
    """A person's text message, as from the composer: auto-mention, then the bots it names (or that asked them)
    start. Also used by the MCP tool chat_post, which adds meta.via. Must run on the event loop."""
    if c.archived_at is not None:
        raise HTTPException(409, "Deze chat is gearchiveerd")
    if not content.strip():
        raise HTTPException(400, "Leeg bericht")
    meta: dict = {}
    if p.auto_mention and not agent.names_anyone(content) and not agent.has_open_question(session, c.id, user.id):
        hit, options = await mention_router.suggest(session, p, c.id, user, content)
        if hit is not None:
            content = f"@{hit.handle} {content}"
            meta = {"auto_mention": {"handle": hit.handle, "confidence": hit.confidence}}
        elif options:  # in doubt: the author picks (or dismisses) under their message
            meta = {"mention_options": [{"handle": o.handle, "confidence": o.confidence, "bot": o.is_bot}
                                        for o in options]}
    m = agent.add_message(session, p.id, chat_id=c.id, author_user_id=user.id, kind="text", content=content,
                          meta={**meta, **(extra_meta or {})})
    agent.on_human_message(session, p, m)
    return m


@router.post("/messages/{message_id}/mention")
async def pick_mention(message_id: int, body: MentionPick, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    """The author picks who their message was for, from the options the router offered in doubt. The message then
    goes as if they had typed that @handle: a bot starts a turn, a person gets a mention."""
    m = session.get(db.Message, message_id)
    if m is None:
        raise HTTPException(404, "Bericht niet gevonden")
    c, p = access.member_chat(session, user, m.chat_id)
    if m.author_user_id != user.id:
        raise HTTPException(403, "Alleen wie het bericht schreef kan kiezen voor wie het is")
    offered = {o["handle"]: o for o in (m.meta or {}).get("mention_options") or []}
    if not offered:
        raise HTTPException(409, "Er is al gekozen")
    if body.handle is not None and body.handle not in offered:
        raise HTTPException(400, "Kies een van de voorgestelde ontvangers")
    if body.handle is not None and c.archived_at is not None:
        raise HTTPException(409, "Deze chat is gearchiveerd")
    meta = {k: v for k, v in (m.meta or {}).items() if k != "mention_options"}
    if body.handle is not None:
        o = offered[body.handle]
        meta["auto_mention"] = {"handle": o["handle"], "confidence": o["confidence"], "picked": True}
        m.content = f"@{o['handle']} {m.content}"
    m.meta = meta
    session.add(m)
    session.commit()
    session.refresh(m)
    agent.publish_update(session, p.id, m)
    if body.handle is not None:
        agent.record_mentions(session, p.id, m)
        agent.on_human_message(session, p, m)
    return agent.message_out(session, m)


@router.get("/chats/{chat_id}/turns")
def list_turns(chat_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    c, _ = access.member_chat(session, user, chat_id)
    rows = session.exec(select(db.Turn).where(db.Turn.chat_id == c.id).order_by(db.Turn.id.desc()).limit(50)).all()
    return [agent.turn_out(t) for t in rows]


@router.post("/approvals/{approval_id}")
def decide(approval_id: int, body: DecisionIn, user: db.User = Depends(current_user),
           session: Session = Depends(db.get_session)):
    if body.decision not in ("allow_once", "allow_always", "deny"):
        raise HTTPException(400, "Ongeldige keuze")
    approval = session.get(db.Approval, approval_id)
    turn = session.get(db.Turn, approval.turn_id) if approval else None
    if turn is None:
        raise HTTPException(404, "Goedkeuring niet gevonden")
    access.member_chat(session, user, turn.chat_id)
    if turn.requested_by != user.id:
        raise HTTPException(403, "Alleen wie de bot aansprak kan dit goedkeuren")
    if approval.status != "pending":
        raise HTTPException(409, "Al beslist")
    if body.decision == "allow_always" and not tools.can_always_allow(approval.tool, approval.args or {}):
        raise HTTPException(400, "Een push naar main of master vraagt altijd om goedkeuring")
    agent.decide(session, approval, body.decision, user)
    return {"ok": True}


@router.post("/turns/{turn_id}/stop")
async def stop_turn(turn_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    turn = session.get(db.Turn, turn_id)
    if turn is None:
        raise HTTPException(404, "Beurt niet gevonden")
    access.member_chat(session, user, turn.chat_id)
    await agent.stop(session, turn)
    return {"ok": True}


@router.put("/chats/{chat_id}/deliverable")
async def set_deliverable(chat_id: int, body: DeliverableIn, user: db.User = Depends(current_user),
                          session: Session = Depends(db.get_session)):
    """The old single-result API: sets or changes the chat's first result. Use /deliverables."""
    c, p = access.member_chat(session, user, chat_id)
    return await _save(session, c, user, body, first=True)


@router.delete("/chats/{chat_id}/deliverable")
def clear_deliverable(chat_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    c, p = access.member_chat(session, user, chat_id)
    try:
        deliverables.clear(session, c, user)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


async def _save(session: Session, c: db.Chat, user: db.User, body: DeliverableIn, deliverable_id: int | None = None,
                first: bool = False) -> dict:
    try:
        d = deliverables.set_(session, c, user, body.title, body.path, body.brief, kind=body.kind, url=body.url,
                              deliverable_id=deliverable_id, first=first)
        if body.sort is not None and body.sort != d.sort:
            deliverables.move(session, c, d.id, body.sort)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409 if c.archived_at else 400, str(e))
    if d.kind == "file" and not d.sha256:
        await deliverables.observe(session, d, user.id, baseline=True)
    return deliverables.out(session, d)


@router.get("/chats/{chat_id}/deliverables")
def list_deliverables(chat_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """The chat's results, in order (deliverables.py); every member sees and changes them, like the chat."""
    c, p = access.member_chat(session, user, chat_id)
    return [deliverables.out(session, d) for d in deliverables.list_(session, c.id)]


@router.post("/chats/{chat_id}/deliverables")
async def add_deliverable(chat_id: int, body: DeliverableIn, user: db.User = Depends(current_user),
                          session: Session = Depends(db.get_session)):
    c, p = access.member_chat(session, user, chat_id)
    return await _save(session, c, user, body)


@router.post("/chats/{chat_id}/deliverables/{deliverable_id}/process-comments")
async def process_result_comments(chat_id: int, deliverable_id: int, body: ResultCommentsIn,
                                   user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    c, p = access.member_chat(session, user, chat_id)
    if c.archived_at is not None:
        raise HTTPException(409, "Deze chat is gearchiveerd")
    try:
        result = deliverables.by_id(session, c.id, deliverable_id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    if result.kind != "file" or not result.path.lower().endswith(".md"):
        raise HTTPException(400, "Alleen markdown-resultaten hebben opmerkingen")
    bot = session.get(db.Bot, body.bot_id)
    if bot is None or bot.project_id != p.id or bot.deleted_at is not None or not access.may_use_bot(bot, user.id):
        raise HTTPException(404, "Bot niet gevonden")
    if deliverables.repo_of(result.path) and not bot.scm_enabled:
        raise HTTPException(400, "Kies een bot met repo-toegang")
    if not body.content.strip():
        raise HTTPException(400, "Lege opdracht")
    message = agent.add_message(session, p.id, chat_id=c.id, author_user_id=user.id, kind="text",
                                content=f"@{bot.handle} {body.content.strip()}",
                                meta={"deliverable_id": result.id})
    # Quoted remarks may name other bots; only the explicitly chosen bot should start.
    agent.start_turn(session, p, bot, message)
    return agent.message_out(session, message)


@router.put("/chats/{chat_id}/deliverables/{deliverable_id}")
async def change_deliverable(chat_id: int, deliverable_id: int, body: DeliverableIn,
                             user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    c, p = access.member_chat(session, user, chat_id)
    return await _save(session, c, user, body, deliverable_id=deliverable_id)


@router.delete("/chats/{chat_id}/deliverables/{deliverable_id}")
def remove_deliverable(chat_id: int, deliverable_id: int, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    c, p = access.member_chat(session, user, chat_id)
    try:
        deliverables.clear(session, c, user, deliverable_id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


CONTENT_MAX_BYTES = 10 * 1024 * 1024
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml"}


@router.get("/chats/{chat_id}/deliverables/{deliverable_id}/content")
async def deliverable_content(chat_id: int, deliverable_id: int, user: db.User = Depends(current_user),
                              session: Session = Depends(db.get_session)):
    """A result's file for the results page. HTML runs sandboxed: `Content-Security-Policy: sandbox allow-scripts`
    without allow-same-origin gives it an opaque origin, so its scripts (also ones from a CDN) can never use the
    person's session or this API, also when the URL is opened directly. A .drawio result gives its PNG. A repo file
    is read from the shared clone (/workspace/repos/<repo>), as it is there."""
    import mimetypes
    import posixpath
    from fastapi.responses import Response
    from ..sandbox import get_sandbox
    c, p = access.member_chat(session, user, chat_id)
    try:
        d = deliverables.by_id(session, c.id, deliverable_id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    if d.kind != "file":
        raise HTTPException(400, "Dit resultaat is een link")
    path = d.path[:-len(".drawio")] + ".png" if d.path.lower().endswith(".drawio") else d.path
    try:
        data = await get_sandbox().read_file(p.id, path, shared=True)
    except (FileNotFoundError, IsADirectoryError):
        raise HTTPException(404, "Het bestand bestaat (nog) niet")
    except ValueError:
        raise HTTPException(400, "Pad mag niet buiten /workspace gaan")
    if len(data) > CONTENT_MAX_BYTES:
        raise HTTPException(413, "Bestand is te groot om te tonen")
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
               "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"}
    ctype = mimetypes.guess_type(posixpath.basename(path))[0] or ""
    if ctype in ("text/html", "application/xhtml+xml"):
        headers["Content-Security-Policy"] = "sandbox allow-scripts allow-popups allow-forms"
        ctype = "text/html; charset=utf-8"
    elif ctype not in IMAGE_TYPES:
        try:
            data.decode("utf-8")
            ctype = "text/plain; charset=utf-8"
        except UnicodeDecodeError:
            ctype = "application/octet-stream"
            headers["Content-Disposition"] = "attachment"
    return Response(data, media_type=ctype, headers=headers)
