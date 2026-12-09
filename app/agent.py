"""Bots in a project chat: who is addressed, one turn at a time per bot and chat, the tool loop and approvals.

A bot reacts only to a person's message that names it as `@handle`; bot messages never start a turn.
Turns of a bot in one chat run one after another; in different chats, and for different bots, they run side
by side (each bot has its own terminal per chat). Coding turns also need a free slot of their project
(coding.coding_limit); until then they stay queued with waiting_for "slot".
"""
import asyncio
import base64
import json
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from sqlmodel import Session, select

from . import config, db, events, llm, people, project_secrets, telemetry, tools, trace
from .sandbox import get_sandbox

log = logging.getLogger(__name__)

AGENTS_MD_LIMIT = 12_000
QUESTION_HOURS = 72  # a bot's question to a person stays open this long
REPLY_RESERVE_TOKENS = 8192
NOTE_LIMIT = 500  # characters of a bot's in-between text shown in the run bar
_MENTION = re.compile(r"(?<![\w@.])@([a-z0-9][a-z0-9-]*)", re.IGNORECASE)

SLOT_POLL_SECONDS = 0.5
_bot_locks: dict[tuple[int, int], asyncio.Lock] = defaultdict(asyncio.Lock)  # (bot id, chat id)
_slot_info: dict[int, dict] = {}                   # turn id -> {"busy", "max"} while it waits for a coding slot
_tasks: set[asyncio.Task] = set()
_cancelled: dict[int, asyncio.Event] = {}          # turn id -> set when Stop is pressed
_decisions: dict[int, asyncio.Event] = {}          # approval id -> set when decided


def _event() -> asyncio.Event:
    """An event that remembers its loop, so any thread can wake it (see _wake)."""
    event = asyncio.Event()
    event.tb_loop = asyncio.get_running_loop()
    return event


def _wake(event: asyncio.Event) -> None:
    try:
        same_loop = asyncio.get_running_loop() is event.tb_loop
    except RuntimeError:
        same_loop = False
    if same_loop:
        event.set()
    elif not event.tb_loop.is_closed():  # a loop that is gone has nobody left to wake
        event.tb_loop.call_soon_threadsafe(event.set)

WORKING_RULES = """You are {name}, an AI teammate in the project "{project}" of TeamBots. People and bots talk in \
shared project chats; everything in a chat is visible to every project member. You were addressed by {requester} \
with @{handle}.

How you work:
- Reply in the language of the person who addressed you. Keep replies short and concrete.
- Prefer acting over asking: use your tools to look things up and do the work, then report what you did.
- Naming another bot with @handle (in your reply or with post_chat) starts that bot; it works for the same person. \
Only write @bot when you want that bot to act; when you only write about a bot (who made something, what it said), \
use its name without @. With post_chat you can place a message in another chat of this \
project, for example a summary.
- Your terminal and files are on the project's shared computer (folder /workspace); other bots of this project use \
the same computer. Uploaded files are in /workspace/uploads.
- Secrets the team set under Instellingen > Geheimen (API keys, passwords) are in /workspace/.secrets/<name>.env. \
Load them in your script (`set -a; . /workspace/.secrets/<name>.env; set +a`, or dotenv) and never print, copy or \
commit them. Missing a key? Ask for it with request_secret (a card where a member types it), never in the chat.
- You see only this chat. To look at another chat of this project, use list_chats and read_chat.
- To show an image in the chat, put ![short description](/workspace/path/to/image.png) in your reply (PNG, JPG, GIF \
or WebP). Use view_image to look at an image yourself, for example to check one you made or one someone uploaded.
- Check your own work: browser_screenshot shows a web page (also one you serve on localhost), drawio_render shows a \
.drawio diagram. To use a site, browser_open, then browser_click / browser_type with what browser_open returned. \
The project's browser shares its logins with everyone in the project. When someone has to log in or watch along, \
turn the screen on (screen); they find it under Scherm in the app. Turn it off again when nobody needs it.
- Make diagrams as draw.io files (.drawio, uncompressed XML) with a PNG of the same name next to them, and show both: \
![short description](/workspace/path/name.png) and [name.drawio](/workspace/path/name.drawio). People open that \
link in the draw.io editor in TeamBots; saving there writes the .drawio file and its PNG again. So read a \
.drawio file again right before you change it (someone may have edited it), change only what was asked, and make \
the PNG again with drawio_render after every change, and look at it.
- The team section below lists the people in this project with their role. Adapt your reply to the role of the \
person who addressed you.
- When you lack information or need a decision, ask the person whose role fits with their @handle and end your \
reply there. Their next message in this chat comes back to you, also without mentioning you."""
APPROVAL_RULE = "\n- Some actions wait for approval by {requester}; if they deny it, accept that and continue or explain."


def _may_start(bot: db.Bot, user_id: int | None) -> bool:
    """A personal bot only starts for its owner: for a message of theirs, or a bot chain they started."""
    return bot.owner_user_id is None or bot.owner_user_id == user_id


def parse_mentions(text: str, bots: list) -> list:
    by_handle = {b.handle: b for b in bots if b.deleted_at is None and b.disabled_at is None}
    found = []
    for handle in _MENTION.findall(text or ""):
        bot = by_handle.get(handle.lower())
        if bot is not None and bot not in found:
            found.append(bot)
    return found


def message_out(session: Session, m: db.Message) -> dict:
    if m.author_bot_id:
        bot = session.get(db.Bot, m.author_bot_id)
        author = {"type": "bot", "id": m.author_bot_id, "name": bot.name if bot else "?"}
        if bot and bot.owner_user_id:  # a personal bot: everyone sees whose it is
            owner = session.get(db.User, bot.owner_user_id)
            author["owner"] = {"id": bot.owner_user_id, "name": (owner.name or owner.email) if owner else "?"}
    else:
        user = session.get(db.User, m.author_user_id) if m.author_user_id else None
        author = {"type": "user", "id": m.author_user_id, "name": user.name if user else "?"}
    return {"id": m.id, "chat_id": m.chat_id, "kind": m.kind, "content": m.content, "meta": m.meta or {},
            "turn_id": m.turn_id, "author": author, "created_at": m.created_at.isoformat()}


def task_owner(session: Session, turn: db.Turn) -> Optional[db.User]:
    return session.get(db.User, turn.task_by) if turn.task_by else None


def turn_out(t: db.Turn) -> dict:
    out = {"id": t.id, "bot_id": t.bot_id, "chat_id": t.chat_id, "requested_by": t.requested_by, "task_by": t.task_by,
           "status": t.status, "progress": t.progress or {},
           "waiting_for": t.waiting_for if t.status == "queued" else ""}
    if out["waiting_for"] == "slot" and t.id in _slot_info:
        out["slots"] = _slot_info[t.id]
    return out


def _publish_message(session: Session, project_id: int, m: db.Message, type_: str = "message") -> None:
    events.publish(project_id, {"type": type_, "chat_id": m.chat_id, "message": message_out(session, m)})


def _publish_turn(project_id: int, t: db.Turn) -> None:
    events.publish(project_id, {"type": "turn", "chat_id": t.chat_id, "turn": turn_out(t)})


def set_progress(session: Session, project_id: int, turn: db.Turn, **changes) -> None:
    """Update what the bot is doing now (see db.Turn.progress) and send it to the browsers."""
    turn.progress = {**(turn.progress or {}), **project_secrets.mask(session, project_id, changes)}
    session.add(turn)
    session.commit()
    _publish_turn(project_id, turn)


def add_message(session: Session, project_id: int, **fields) -> db.Message:
    if fields.get("author_bot_id"):  # a bot that printed a project secret: it is masked before anyone sees it
        fields = {**fields, **project_secrets.mask(session, project_id, {k: fields[k] for k in ("content", "meta")
                                                                         if k in fields})}
    m = db.Message(**fields)
    session.add(m)
    session.commit()
    session.refresh(m)
    _publish_message(session, project_id, m)
    if m.kind == "text":
        _record_mentions(session, project_id, m)
    return m


def publish_update(session: Session, project_id: int, m: db.Message) -> None:
    _publish_message(session, project_id, m, "message_update")


def record_mentions(session: Session, project_id: int, message: db.Message) -> None:
    _record_mentions(session, project_id, message)


def _record_mentions(session: Session, project_id: int, message: db.Message) -> None:
    """Every person a message names with @handle (except its author) gets an unread mention in that chat."""
    handles = {h.lower() for h in _MENTION.findall(message.content or "")}
    if not handles:
        return
    named = [u.id for u, m in people.team(session, project_id)
             if m.handle in handles and u.id != message.author_user_id]
    _notify(session, project_id, message, named)


def _notify(session: Session, project_id: int, message: db.Message, user_ids: list[int]) -> None:
    """A red badge for these people on the chat of this message, until they open it."""
    for user_id in user_ids:
        session.add(db.Mention(user_id=user_id, chat_id=message.chat_id, message_id=message.id))
    session.commit()
    for user_id in user_ids:
        events.publish(project_id, {"type": "mention", "chat_id": message.chat_id, "user_id": user_id})


# Set when the app shuts down (a deploy): running turns then stay "running" and coding runs keep their claude, so
# the next app process resumes them (resume_unfinished_turns) instead of dropping them.
_shutting_down = False
# A turn interrupted by this many restarts is given up, with a message in the chat.
MAX_RESUMES = 3


def begin_shutdown() -> None:
    global _shutting_down
    _shutting_down = True


def accept_turns() -> None:
    global _shutting_down
    _shutting_down = False


def shutting_down() -> bool:
    return _shutting_down


_scheduled: set[int] = set()  # turns this process has started a task for


def _schedule(turn_id: int) -> None:
    _scheduled.add(turn_id)
    task = asyncio.get_running_loop().create_task(_run_turn(turn_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    task.add_done_callback(lambda _: _scheduled.discard(turn_id))


def _start_turn(session: Session, project: db.Project, bot: db.Bot, message: db.Message,
                task_by: Optional[int] = None, acting: Optional[int] = None, bot_depth: int = 0,
                voice: bool = False, parent_turn_id: Optional[int] = None) -> db.Turn:
    """The author of the message acts in the turn (approvals, DevOps), or `acting` for a message from a bot;
    task_by is who gave the task when that is someone else."""
    acting = acting if acting is not None else message.author_user_id
    turn = db.Turn(bot_id=bot.id, chat_id=message.chat_id, requested_by=acting,
                   task_by=task_by if task_by != acting else None, trigger_message_id=message.id, bot_depth=bot_depth,
                   voice=voice, parent_turn_id=parent_turn_id)
    session.add(turn)
    session.commit()
    session.refresh(turn)
    _cancelled[turn.id] = _event()
    _publish_turn(project.id, turn)
    if not _shutting_down:  # else it stays queued and the next app process starts it
        _schedule(turn.id)
    return turn


start_turn = _start_turn  # for voice.py and the remarks in documents (api/docs.py)
may_start = _may_start


def question_cutoff():
    """A bot's question asked before this moment is no longer open (QUESTION_HOURS)."""
    return db.now() - timedelta(hours=QUESTION_HOURS)


def question_is_open(q: db.Question) -> bool:
    return q.answered_at is None and db.naive_utc(q.created_at) >= db.naive_utc(question_cutoff())


def open_questions(chat_ids: list[int]):
    """Query for the questions in these chats that still wait for an answer, oldest first."""
    return select(db.Question).where(db.Question.chat_id.in_(chat_ids), db.Question.answered_at == None,  # noqa: E711
                                     db.Question.created_at >= question_cutoff()).order_by(db.Question.id)


# A bot that names another bot starts it; a chain of bots starting each other stops after this many steps, so two
# bots that keep naming each other do not run forever.
MAX_BOT_CHAIN = 5


def on_bot_message(session: Session, ctx: "tools.TurnContext", message: db.Message) -> list[db.Turn]:
    """Start every other bot that a bot's text message names with @handle, in the chat of that message. The person
    who acts in the bot's turn acts in the new turns too, on the same task. Must run on the event loop."""
    depth = (ctx.turn.bot_depth or 0) + 1
    if depth > MAX_BOT_CHAIN:
        return []
    bots = session.exec(select(db.Bot).where(db.Bot.project_id == ctx.project.id)).all()
    owner = (ctx.task_owner or ctx.requester).id
    named = [b for b in parse_mentions(message.content, bots) if b.id != message.author_bot_id
             and _may_start(b, owner) and _may_start(b, ctx.requester.id)]
    return [_start_turn(session, ctx.project, b, message, task_by=owner, acting=ctx.requester.id, bot_depth=depth,
                        parent_turn_id=ctx.turn.id) for b in named]


def has_open_question(session: Session, chat_id: int, user_id: int) -> bool:
    """A bot asked this person something here that is still open: their next message goes back to that bot."""
    return session.exec(open_questions([chat_id]).where(db.Question.user_id == user_id).limit(1)).first() is not None


def names_anyone(text: str) -> bool:
    return bool(_MENTION.search(text or ""))


def on_human_message(session: Session, project: db.Project, message: db.Message) -> list[db.Turn]:
    """Start a queued turn for every bot named in a person's message, or, when it names no bot and no person, for
    the bot that most recently asked this person something here. Must run on the event loop."""
    bots = session.exec(select(db.Bot).where(db.Bot.project_id == project.id)).all()
    named = [b for b in parse_mentions(message.content, bots) if _may_start(b, message.author_user_id)]
    open_qs = session.exec(select(db.Question).where(
        db.Question.chat_id == message.chat_id, db.Question.user_id == message.author_user_id,
        db.Question.answered_at == None)  # noqa: E711
        .order_by(db.Question.id)).all()
    if named:
        # Naming a bot starts a new task for this person, so their open questions from that bot are done: a later
        # message without @ must not bring back the old task (and whoever gave it).
        for q in open_qs:
            if q.bot_id in {b.id for b in named}:
                q.answered_at = db.now()
                session.add(q)
        session.commit()
        return [_start_turn(session, project, bot, message) for bot in named]
    handles = {h.lower() for h in _MENTION.findall(message.content or "")}
    if any(m.handle in handles for _, m in people.team(session, project.id)):
        return []  # addressed to a person, so not an answer; the bot's question stays open
    open_qs = [q for q in open_qs if question_is_open(q)]
    turns = []
    for q in open_qs:
        q.answered_at = db.now()  # one answer closes every open question here
        session.add(q)
    bot = session.get(db.Bot, open_qs[-1].bot_id) if open_qs else None
    if bot is not None and bot.deleted_at is None and bot.disabled_at is None and _may_start(bot, message.author_user_id) \
            and _may_start(bot, open_qs[-1].requester_id):  # only the bot that asked last continues
        turns.append((bot, open_qs[-1].requester_id))
    session.commit()
    return [_start_turn(session, project, bot, message, task_by) for bot, task_by in turns]


def _record_questions(session: Session, ctx: "tools.TurnContext", message: db.Message) -> None:
    """Every person the bot's reply names with @handle has an open question from this bot."""
    handles = {h.lower() for h in _MENTION.findall(message.content or "")}
    if not handles:
        return
    for user, m in people.team(session, ctx.project.id):
        if m.handle in handles:
            session.add(db.Question(chat_id=ctx.chat.id, bot_id=ctx.bot.id, user_id=user.id,
                                    requester_id=(ctx.task_owner or ctx.requester).id, message_id=message.id))
    session.commit()


def _team_section(members: list[tuple[db.User, db.Membership]]) -> str:
    lines = [f"- {u.name or u.email} (@{m.handle})" + (f": {m.description}" if m.description else "")
             for u, m in members]
    return "## Team (people in this project)\n" + "\n".join(lines)


def _system_prompt(session: Session, bot: db.Bot, project: db.Project, requester: db.User,
                   task_owner: db.User | None = None, chat_id: int | None = None, skills_section: str = "") -> str:
    members = people.team(session, project.id)
    owner = task_owner or requester
    handle = next((m.handle for u, m in members if u.id == owner.id), "")
    who = (owner.name or owner.email) + (f" (@{handle})" if handle else "")
    rules = WORKING_RULES + (APPROVAL_RULE if config.APPROVALS else "")
    parts = [rules.format(name=bot.name, project=project.name, requester=who, handle=bot.handle),
             _team_section(members)]
    if task_owner is not None:
        parts.append(people.continuation_note(members, requester, task_owner))
    if bot.instructions.strip():
        parts.append("## Your instructions\n" + bot.instructions.strip())
    if project.agents_md.strip():
        md = project.agents_md.strip()
        if len(md) > AGENTS_MD_LIMIT:
            md = md[:AGENTS_MD_LIMIT] + f"\n... (AGENTS.md ingekort, {len(project.agents_md)} tekens)"
        parts.append("## Project instructions (AGENTS.md)\n" + md)
    if skills_section:
        parts.append(skills_section)
    from .scm.tools import scm_prompt
    scm = scm_prompt(bot, project)
    if scm:
        parts.append(scm)
    if chat_id is not None:
        from . import workitems
        items = workitems.prompt(session, bot, project, chat_id)
        if items:
            parts.append(items)
        from . import chat_notes, deliverables
        chat = session.get(db.Chat, chat_id)
        if chat is not None:
            parts.append(chat_notes.prompt(chat))
        parts.append(deliverables.prompt(session, chat_id))
    now = datetime.now(ZoneInfo(config.TIMEZONE))
    parts.append(f"Current date and time: {now:%A %d %B %Y %H:%M} ({config.TIMEZONE}).")
    return "\n\n".join(parts)


async def skills_prompt(session: Session, ctx: tools.TurnContext) -> str:
    """## Skills (name and description of the bot's skills) and the full text of skills asked for with @skill:NAME
    in the message that started the turn."""
    from . import skills
    mine = await skills.bot_skills(session, ctx.sandbox, ctx.bot)
    trigger = session.get(db.Message, ctx.turn.trigger_message_id) if ctx.turn.trigger_message_id else None
    asked = await skills.mentioned(ctx.sandbox, ctx.project.id, trigger.content if trigger else "", mine)
    return skills.prompt_section(mine) + (f"\n\n{asked}" if asked else "")


def via_label(m: db.Message) -> str:
    """" (via Grok)" for a message posted through the MCP server (meta.via, set by the server, never by the client);
    a PR wake-up (prwatch.py) is marked too, so the bot knows the person did not type it."""
    if (m.meta or {}).get("pr_watch"):
        return " (automatisch bericht van TeamBots over een PR)"
    via = (m.meta or {}).get("via") or {}
    return f" (via {via.get('client') or 'MCP'})" if via else ""


def _history(session: Session, bot: db.Bot, chat_id: int, upto_id: int, budget_tokens: int) -> list[dict]:
    """Recent text messages of the chat up to the trigger, newest kept first when the budget runs out."""
    rows = session.exec(select(db.Message).where(db.Message.chat_id == chat_id, db.Message.kind == "text",
                                                 db.Message.id <= upto_id).order_by(db.Message.id.desc())
                        .limit(200)).all()
    out, used = [], 0
    for m in rows:
        if m.author_bot_id == bot.id:
            entry = {"role": "assistant", "content": m.content}
        elif m.author_bot_id:
            other = session.get(db.Bot, m.author_bot_id)
            entry = {"role": "user", "content": f"{other.name if other else 'bot'} (bot): {m.content}"}
        else:
            user = session.get(db.User, m.author_user_id)
            entry = {"role": "user", "content": f"{user.name if user else '?'}{via_label(m)}: {m.content}"}
        cost = len(entry["content"]) // 4 + 4
        if out and used + cost > budget_tokens:
            break
        out.append(entry)
        used += cost
    return list(reversed(out))


async def _wait_for_decision(approval_id: int, cancel: asyncio.Event) -> None:
    decided = _decisions.setdefault(approval_id, _event())
    waiters = [asyncio.ensure_future(decided.wait()), asyncio.ensure_future(cancel.wait())]
    _, pending = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
    for w in pending:
        w.cancel()


async def _ask_approval(session: Session, ctx: tools.TurnContext, name: str, args: dict,
                        cancel: asyncio.Event) -> str:
    """Returns allow_once | allow_always | deny | cancelled."""
    approval = db.Approval(turn_id=ctx.turn.id, tool=name, args=args)
    session.add(approval)
    session.commit()
    session.refresh(approval)
    msg = add_message(session, ctx.project.id, chat_id=ctx.chat.id, author_bot_id=ctx.bot.id, turn_id=ctx.turn.id,
                      kind="approval", content=f"{ctx.bot.name} wil {name} uitvoeren",
                      meta={"approval_id": approval.id, "tool": name, "args": args, "status": "pending",
                            "requested_by": ctx.requester.id, "always": tools.can_always_allow(name, args)})
    approval.message_id = msg.id
    session.add(approval)
    session.commit()
    _notify(session, ctx.project.id, msg, [ctx.requester.id])  # only they can approve, so they need to know
    async with telemetry.approval_span(name, approval.id) as record:
        await _wait_for_decision(approval.id, cancel)
        _decisions.pop(approval.id, None)
        session.refresh(approval)
        if approval.status == "pending":  # stopped while waiting
            approval.status = "deny"
            session.add(approval)
            session.commit()
            return "cancelled"
        record["decision"] = approval.status
        return approval.status


def decide(session: Session, approval: db.Approval, decision: str, user: db.User) -> None:
    """Record a person's answer on an approval card and wake the waiting turn."""
    approval.status, approval.decided_by = decision, user.id
    session.add(approval)
    turn = session.get(db.Turn, approval.turn_id)
    if decision == "allow_always":
        per_person = tools.approval_policy(approval.tool, approval.args or {}) == "always"
        session.add(db.AlwaysAllow(bot_id=turn.bot_id, chat_id=turn.chat_id, tool=approval.tool,
                                   user_id=turn.requested_by if per_person else None))
    msg = session.get(db.Message, approval.message_id)
    if msg:
        msg.meta = {**(msg.meta or {}), "status": decision, "decided_by": user.id}
        session.add(msg)
    session.commit()
    if msg:
        chat = session.get(db.Chat, msg.chat_id)
        _publish_message(session, chat.project_id, msg, "message_update")
    event = _decisions.get(approval.id)
    if event:
        _wake(event)


async def stop(session: Session, turn: db.Turn) -> None:
    if turn.status not in db.LIVE_TURN:
        return
    cancel = _cancelled.get(turn.id)
    if cancel:
        _wake(cancel)
    bot = session.get(db.Bot, turn.bot_id)
    if turn.status == "running" and bot:
        try:
            await get_sandbox().interrupt(bot.project_id, bot.id, turn.chat_id)
        except Exception:
            log.exception("interrupt failed")
    if turn.status == "queued":
        _finish(session, turn, "stopped")


async def stop_project_turns(project_id: int) -> None:
    """Archiving a project ends its queued and running turns."""
    with Session(db.get_engine()) as session:
        turns = session.exec(select(db.Turn).join(db.Chat, db.Chat.id == db.Turn.chat_id).where(
            db.Chat.project_id == project_id, db.Turn.status.in_(db.LIVE_TURN))).all()
        for turn in turns:
            await stop(session, turn)


async def stop_chat_turns(chat_id: int) -> None:
    """Deleting or archiving a chat ends its queued and running turns."""
    with Session(db.get_engine()) as session:
        turns = session.exec(select(db.Turn).where(
            db.Turn.chat_id == chat_id, db.Turn.status.in_(db.LIVE_TURN))).all()
        for turn in turns:
            await stop(session, turn)


def _archived(session: Session, project: db.Project) -> bool:
    session.refresh(project)
    return project.archived_at is not None


def _finish(session: Session, turn: db.Turn, status: str) -> None:
    turn.status, turn.finished_at = status, db.now()
    session.add(turn)
    session.commit()
    chat = session.get(db.Chat, turn.chat_id)
    _expire_approvals(session, turn.id, chat.project_id)
    _publish_turn(chat.project_id, turn)
    _cancelled.pop(turn.id, None)
    trace.forget(turn.id)


async def _wait_for_slot(session: Session, turn: db.Turn, project: db.Project, cancel: asyncio.Event) -> bool:
    """Waits until the project has a free coding slot (True) or the turn is stopped (False). The limit is read
    again on every try, so raising it in the settings lets waiting turns start within SLOT_POLL_SECONDS."""
    from . import coding
    shown = None
    try:
        while True:
            session.refresh(project)
            session.refresh(turn)
            if cancel.is_set() or project.archived_at is not None or turn.status != "queued":
                return False
            limit = coding.coding_limit(project)
            if coding.try_slot(project.id, turn.id, limit):
                return True
            info = {"busy": coding.busy(project.id), "max": limit}
            if info != shown:
                _slot_info[turn.id], shown = info, info
                turn.waiting_for = "slot"
                session.add(turn)
                session.commit()
                _publish_turn(project.id, turn)
            await asyncio.sleep(SLOT_POLL_SECONDS)
    finally:
        _slot_info.pop(turn.id, None)


def _expire_approvals(session: Session, turn_id: int | None = None, project_id: int | None = None) -> None:
    """Approval cards still open when their turn has ended (or at startup: all of them) can never be answered."""
    q = select(db.Message).where(db.Message.kind == "approval")
    if turn_id is not None:
        q = q.where(db.Message.turn_id == turn_id)
    for msg in session.exec(q).all():
        if (msg.meta or {}).get("status") != "pending":
            continue
        msg.meta = {**msg.meta, "status": "expired"}
        session.add(msg)
        approval = session.get(db.Approval, msg.meta.get("approval_id"))
        if approval is not None and approval.status == "pending":
            approval.status = "expired"
            session.add(approval)
            event = _decisions.get(approval.id)
            if event:  # a call still waiting on it (e.g. Claude Code's MCP request) gets its answer
                _wake(event)
        session.commit()
        if project_id is not None:
            _publish_message(session, project_id, msg, "message_update")


async def _run_turn(turn_id: int) -> None:
    with Session(db.get_engine()) as session:
        turn = session.get(db.Turn, turn_id)
        lock = _bot_locks[(turn.bot_id, turn.chat_id)]
        async with lock:
            session.refresh(turn)
            if turn.status != "queued":
                return
            cancel = _cancelled.setdefault(turn.id, _event())
            bot, chat = session.get(db.Bot, turn.bot_id), session.get(db.Chat, turn.chat_id)
            project, requester = session.get(db.Project, chat.project_id), session.get(db.User, turn.requested_by)
            with telemetry.turn_span(telemetry.turn_attributes(turn, bot, chat, project)) as record:
                try:
                    await _run_locked(session, turn, bot, chat, project, requester, cancel, record)
                finally:
                    try:
                        session.refresh(turn)
                        record.status = turn.status
                    except Exception:
                        pass


async def _run_locked(session: Session, turn: db.Turn, bot: db.Bot, chat: db.Chat, project: db.Project,
                      requester: db.User, cancel: asyncio.Event, record: telemetry.TurnRecord) -> None:
    from . import coding
    if project.archived_at is not None:
        _finish(session, turn, "stopped")
        return
    slot = bot.kind == "coding" and bot.engine not in db.PERSONAL_ENGINES  # those run in their owner's own computer
    try:
        if slot:
            waiting = time.monotonic()
            got_slot = await _wait_for_slot(session, turn, project, cancel)
            record.slot_waited(time.monotonic() - waiting)
            if not got_slot:
                session.refresh(turn)
                if turn.status == "queued":
                    _finish(session, turn, "stopped")
                return
        await _run_started(session, turn, bot, chat, project, requester, cancel)
    finally:
        if slot:
            coding.release_slot(project.id, turn.id)


async def _run_started(session: Session, turn: db.Turn, bot: db.Bot, chat: db.Chat, project: db.Project,
                       requester: db.User, cancel: asyncio.Event) -> None:
    turn_id = turn.id
    turn.status, turn.waiting_for = "running", ""
    if turn.resumes and (turn.progress or {}).get("started"):  # resumed after a restart: same clock and steps
        turn.progress = {**turn.progress, "note": "⟳ TeamBots is herstart; gaat verder"}
    else:
        turn.progress = {"started": db.now().isoformat(), "steps": 0}  # after a wait for a slot, not before
    trace.start_turn(session, turn, bot, project)
    session.add(turn)
    session.commit()
    project.last_used_at = db.now()
    session.add(project)
    session.commit()
    _publish_turn(project.id, turn)
    from . import knowledge
    await knowledge.restore(project.id, requester.id if requester else None)
    try:
        from . import coding, settings
        if settings.uses_foundry(bot) and settings.foundry_blocked():
            raise llm.FoundryBlocked()
        runner = coding.run if bot.kind == "coding" or bot.engine in db.PERSONAL_ENGINES else _loop
        status = await runner(session, tools.TurnContext(turn, bot, chat, project, requester, get_sandbox(),
                                                        task_owner(session, turn)),
                              cancel)
    except llm.ModelAccessError as e:  # the person lacks access to the bot's model: tell them, no stack trace
        add_message(session, project.id, chat_id=chat.id, author_bot_id=bot.id, turn_id=turn.id,
                    kind="error", content=str(e)[:1].upper() + str(e)[1:] + ".")
        status = "error"
    except Exception as e:
        log.exception("turn %s failed", turn_id)
        telemetry.trace.get_current_span().record_exception(e)
        turn.error = str(e)[:2000]
        add_message(session, project.id, chat_id=chat.id, author_bot_id=bot.id, turn_id=turn.id,
                    kind="error", content=f"Er ging iets mis: {e}")
        status = "error"
    try:
        from . import deliverables
        await deliverables.observe_project(session, project.id, requester.id, bot.id)
    except Exception:
        log.exception("could not check the results after turn %s", turn_id)
    _finish(session, turn, status)
    knowledge.schedule(project.id, requester.id if requester else None)


async def _loop(session: Session, ctx: tools.TurnContext, cancel: asyncio.Event) -> str:
    params = llm.model_params(ctx.bot.model)
    system = _system_prompt(session, ctx.bot, ctx.project, ctx.requester, ctx.task_owner, ctx.chat.id,
                            await skills_prompt(session, ctx))
    if ctx.turn.resumes:
        system += "\n\n" + resume_note(session, ctx.turn)
    budget = params.context_tokens - REPLY_RESERVE_TOKENS - len(system) // 4
    messages = [{"role": "system", "content": system}] + _history(
        session, ctx.bot, ctx.chat.id, ctx.turn.trigger_message_id, budget)
    tool_defs = tools.definitions(ctx.bot, ctx.project, ctx.requester.id)
    for _ in range(config.MAX_STEPS):
        if cancel.is_set() or _archived(session, ctx.project):
            return "stopped"
        set_progress(session, ctx.project.id, ctx.turn, activity="denkt na…", tool=None, since=db.now().isoformat())
        reply_task = asyncio.ensure_future(llm.chat(ctx.bot.model, messages, tool_defs, ctx.requester.id,
                                                    ctx.project.github_models_org))
        cancel_task = asyncio.ensure_future(cancel.wait())
        done, _ = await asyncio.wait([reply_task, cancel_task], return_when=asyncio.FIRST_COMPLETED)
        if reply_task not in done:
            reply_task.cancel()
            return "stopped"
        cancel_task.cancel()
        reply = reply_task.result()
        calls = reply.get("tool_calls") or []
        if not calls:
            final = add_message(session, ctx.project.id, chat_id=ctx.chat.id, author_bot_id=ctx.bot.id,
                                turn_id=ctx.turn.id, kind="text", content=reply.get("content") or "")
            _record_questions(session, ctx, final)
            on_bot_message(session, ctx, final)
            return "done"
        if (reply.get("content") or "").strip():
            set_progress(session, ctx.project.id, ctx.turn, note=reply["content"].strip()[:NOTE_LIMIT])
        messages.append({"role": "assistant", "content": reply.get("content"), "tool_calls": calls,
                         **({"_blocks": reply["_blocks"]} if reply.get("_blocks") else {})})  # Claude's signed thinking
        images = []
        for call in calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            set_progress(session, ctx.project.id, ctx.turn, activity=f"{name}: {tools.summary(args)}", tool=name,
                         since=db.now().isoformat())
            started_at, approval_id, status = db.now(), None, None
            if tools.needs_approval(session, ctx.bot, ctx.chat.id, name, args, ctx.requester.id, ctx.turn.voice):
                decision = await _ask_approval(session, ctx, name, args, cancel)
                approval_id = _latest_approval_id(session, ctx.turn.id)
                if decision == "cancelled":
                    trace.record_tool_call(session, ctx.turn.id, ctx.project.id, name, args, "stopped",
                                           started_at=started_at, approval_id=approval_id)
                    return "stopped"
                if decision == "deny":
                    result = f"Geweigerd door {ctx.requester.name or ctx.requester.email}; voer dit niet uit."
                    status = "denied"
                else:
                    result = await tools.execute(ctx, name, args)
            else:
                result = await tools.execute(ctx, name, args)
            if isinstance(result, str):  # a project secret a command printed does not reach the model or the chat
                result = project_secrets.mask(session, ctx.project.id, result)
            if cancel.is_set():
                trace.record_tool_call(session, ctx.turn.id, ctx.project.id, name, args, "stopped", str(result),
                                       started_at=started_at, approval_id=approval_id)
                return "stopped"
            step = add_message(session, ctx.project.id, chat_id=ctx.chat.id, author_bot_id=ctx.bot.id,
                               turn_id=ctx.turn.id, kind="step", content=f"{name}: {tools.summary(args)}",
                               meta={"tool": name, "args": args, "output": str(result)})
            trace.record_tool_call(session, ctx.turn.id, ctx.project.id, name, args,
                                   status or trace.tool_status(result), str(result), started_at=started_at,
                                   approval_id=approval_id, message_id=step.id)
            set_progress(session, ctx.project.id, ctx.turn, steps=(ctx.turn.progress or {}).get("steps", 0) + 1)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": str(result)})
            if isinstance(result, tools.ToolImage):
                images.append(result)
        if images:  # tool messages carry text only, so the images follow as one user message
            messages.append({"role": "user", "content": [part for img in images for part in (
                {"type": "text", "text": f"{img.path}:"},
                {"type": "image_url", "image_url": {
                    "url": f"data:{img.media_type};base64,{base64.b64encode(img.data).decode()}"}})]})
    add_message(session, ctx.project.id, chat_id=ctx.chat.id, author_bot_id=ctx.bot.id, turn_id=ctx.turn.id,
                kind="text", content=f"Gestopt na {config.MAX_STEPS} stappen zonder eindantwoord.")
    return "done"


def _latest_approval_id(session: Session, turn_id: int) -> Optional[int]:
    return session.exec(select(db.Approval.id).where(db.Approval.turn_id == turn_id)
                        .order_by(db.Approval.id.desc())).first()


def resume_note(session: Session, turn: db.Turn) -> str:
    """For a turn that runs again after a restart: what it already did, so it checks instead of doing it twice."""
    steps = session.exec(select(db.Message).where(db.Message.turn_id == turn.id, db.Message.kind == "step")
                         .order_by(db.Message.id)).all()
    lines = [f"- {m.content[:200]}" + (f" → {str((m.meta or {}).get('output', ''))[:200]}"
                                        if (m.meta or {}).get("output") else "") for m in steps[-30:]]
    return ("Your work on this task was interrupted by a restart of TeamBots and now continues. "
            + ("Steps you already took (in this order):\n" + "\n".join(lines) + "\n" if lines else
               "You had not taken any steps yet. ")
            + "Check what is already done before you act, do not do things twice, and then finish the task.")


def abandon_unfinished_turns() -> None:
    """At startup, before anything runs: approval cards still open can never be answered (the call that waited
    for them is gone). Turns themselves are resumed by resume_unfinished_turns."""
    with Session(db.get_engine()) as session:
        _expire_approvals(session)


def resume_unfinished_turns() -> int:
    """At startup, on the event loop: start again the turns that were queued or running when the previous app
    process stopped. A running turn continues (a chat bot from the chat and the steps it took, a coding bot by
    taking over its claude when that still runs). After MAX_RESUMES restarts a turn is given up, with a message.
    Returns how many turns were resumed."""
    n = 0
    with Session(db.get_engine()) as session:
        for t in session.exec(select(db.Turn).where(db.Turn.status.in_(db.LIVE_TURN))
                              .order_by(db.Turn.id)).all():
            if t.id in _scheduled:  # started by this process (tests open the app more than once)
                continue
            chat = session.get(db.Chat, t.chat_id)
            if t.status == "running":
                if t.resumes >= MAX_RESUMES:
                    _finish(session, t, "error")
                    add_message(session, chat.project_id, chat_id=t.chat_id, author_bot_id=t.bot_id, turn_id=t.id,
                                kind="error", content="Onderbroken door herstarts van TeamBots; vraag het opnieuw.")
                    continue
                t.resumes, t.status = t.resumes + 1, "queued"
                session.add(t)
                session.commit()
            _cancelled.setdefault(t.id, _event())
            _publish_turn(chat.project_id, t)
            _schedule(t.id)
            n += 1
    return n
