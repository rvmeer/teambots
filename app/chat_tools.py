"""Tools for the other chats of the bot's own project: list them, read their messages and post in them.

Every project member sees every chat of the project in full, so a bot that reads them shows nothing the person who
addressed it could not see. Only chats of the turn's project; deleted chats never; text messages only (no steps,
approvals or tool output). Posting needs no approval either; a posted message says which bot sent it, for whom and
from which chat, and an @bot in it starts that bot like any bot reply (app/agent.py on_bot_message)."""
from sqlmodel import Session, select

from . import db

CHAT_TOOLS = {"list_chats", "read_chat", "post_chat", "request_secret", "schedule_create", "schedule_list",
              "schedule_delete", "deliverable_set", "chat_notes_append", "chat_notes_set", "chat_rename"}
POST_LIMIT = 20_000  # characters per posted message
DEFAULT_MESSAGES = 40
MAX_MESSAGES = 200
MESSAGE_LIMIT = 4000   # characters per message
READ_LIMIT = 60_000    # characters per answer


def _fn(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


CHAT_DEFINITIONS = [
    _fn("list_chats", "List the chats of this project (id, name, archived or not, last message time). Use it to "
        "find a chat before reading it with read_chat.", {}, []),
    _fn("read_chat", "Read the most recent text messages of another chat in this project, oldest first. chat is "
        "the chat id or its exact name. For older messages, pass before_id = the id of the oldest message you got.",
        {"chat": {"type": "string", "description": "chat id or name"},
         "limit": {"type": "integer", "description": f"messages, default {DEFAULT_MESSAGES}, max {MAX_MESSAGES}"},
         "before_id": {"type": "integer", "description": "only messages with a lower id"}},
        ["chat"]),
    _fn("post_chat", "Post a message in another chat of this project (id or exact name), for example a summary or "
        "a question for the people there. It shows as yours, with for whom and from which chat. Naming a bot with "
        "@handle in it starts that bot there, working for the same person; to only mention a bot, write its name "
        "without @.",
        {"chat": {"type": "string", "description": "chat id or name"},
         "text": {"type": "string", "description": "the message (markdown)"}},
        ["chat", "text"]),
    _fn("request_secret", "Ask the people in this chat for a secret (API key, password) you need, with a card in "
        "the chat where a member types the values. They go straight into /workspace/.secrets/<name>.env and never "
        "into the chat. Then end your turn and say what you need it for; when someone fills it in, a message "
        "starts you again. Keys that already exist in that file and are not asked for stay.",
        {"name": {"type": "string", "description": "file name: lowercase letters, digits, - and _, e.g. gmail"},
         "keys": {"type": "array", "items": {"type": "string"}, "description": "variable names, e.g. GMAIL_USER"},
         "reason": {"type": "string", "description": "one line: what you need it for"}},
        ["name", "keys"]),
    _fn("schedule_create", "Plan a task: at the planned moments the text is posted in a chat as the person you work "
        "for, with @handle of the bot in front, and that bot starts as if they had typed it. Give cron (5 fields: "
        "minute hour day month weekday, 0 = Sunday, e.g. '0 8 * * 1-5' for weekdays at 08:00) for a recurring task, "
        "or run_at (ISO 8601, e.g. 2026-11-30T09:00) for a one-off; times are local (Europe/Amsterdam unless "
        "timezone is given). At most once per 15 minutes. The person you work for approves it. Write the text as a "
        "complete instruction: the bot gets only that text and the chat history.",
        {"text": {"type": "string", "description": "the instruction for the bot"},
         "cron": {"type": "string"}, "run_at": {"type": "string"},
         "timezone": {"type": "string", "description": "IANA zone, default Europe/Amsterdam"},
         "bot": {"type": "string", "description": "handle of the bot that does it, default you"},
         "chat": {"type": "string", "description": "chat id or name, default this chat"}},
        ["text"]),
    _fn("schedule_list", "List the planned tasks of this project (id, chat, bot, when, next runs, who created it, "
        "on or paused).", {"chat": {"type": "string", "description": "only this chat (id or name)"}}, []),
    _fn("schedule_delete", "Delete a planned task by id. Only its creator or a project owner may.",
        {"id": {"type": "integer"}}, ["id"]),
    _fn("deliverable_set", "Add a result to this chat or change one. A result is what the chat delivers and keeps "
        "up to date: a file (a cost overview, documentation, a diagram, a report, an HTML page with charts) or a link "
        "to an app. People see all results on the chat's results page and every bot turn here gets their briefs. "
        "Without id: adds one (or changes the one with the same file or link); with id: changes that one. Add one "
        "yourself when the work here produces such a thing. A file under repos/<repo>/ is a repo file, changed "
        "through pull requests.",
        {"id": {"type": "integer", "description": "the result to change (see Results of this chat); leave out to add"},
         "title": {"type": "string", "description": "short name, e.g. Kostenoverzicht Azure"},
         "kind": {"type": "string", "enum": ["file", "url"], "description": "file (default) or url"},
         "path": {"type": "string", "description": "kind file: relative to /workspace, e.g. reports/kosten.md, "
                                                   "reports/kosten.html or repos/teambots/docs/specs/x.md"},
         "url": {"type": "string", "description": "kind url: the link, https://..."},
         "brief": {"type": "string", "description": "what it must contain and where the data comes from (max 2000 "
                                                    "characters): the instruction for every update"}},
        ["title"]),
    _fn("chat_notes_append", "Add one short line to the notes of this chat, e.g. 'PR 97815 gemerged: herleidbaarheid "
        "stap 1' or a decision. The notes are shown in the chat settings and every bot turn here gets them. Use it "
        "when you finish something worth remembering in this chat; no approval needed.",
        {"text": {"type": "string", "description": "the line (markdown, max 2000 characters)"}}, ["text"]),
    _fn("chat_notes_set", "Replace all notes of this chat, e.g. to tidy them into a summary. Asks the person you work "
        "for to approve. To add something, use chat_notes_append instead.",
        {"text": {"type": "string", "description": "the new notes (markdown, max 20000 characters)"}}, ["text"]),
    _fn("chat_rename", "Rename this chat: its name is its subject, shown in the chat list and in your prompt. Use it "
        "when the subject has changed or the name no longer fits. Keep it short and descriptive.",
        {"name": {"type": "string", "description": "the new name (max 100 characters)"}}, ["name"]),
]


def _chats(session: Session, project_id: int) -> list[db.Chat]:
    return list(session.exec(select(db.Chat).where(db.Chat.project_id == project_id,
                                                   db.Chat.deleted_at == None)  # noqa: E711
                             .order_by(db.Chat.sort, db.Chat.id)).all())


def _find(session: Session, project_id: int, ref: str) -> db.Chat:
    ref = str(ref or "").strip().lstrip("#")
    chats = _chats(session, project_id)
    if ref.isdigit():
        match = [c for c in chats if c.id == int(ref)]
    else:
        match = [c for c in chats if c.name == ref] or [c for c in chats if c.name.lower() == ref.lower()]
    if len(match) != 1:
        names = ", ".join(f"#{c.id} {c.name}" for c in chats)
        raise ValueError(f"chat '{ref}' niet gevonden" + (" (naam is niet uniek, gebruik het id)" if match else "")
                         + f"; chats in dit project: {names}")
    return match[0]


def list_chats(session: Session, project_id: int) -> str:
    lines = []
    for c in _chats(session, project_id):
        last = session.exec(select(db.Message.created_at).where(db.Message.chat_id == c.id, db.Message.kind == "text")
                            .order_by(db.Message.id.desc())).first()
        lines.append(f"#{c.id} {c.name}" + (" (gearchiveerd)" if c.archived_at else "")
                     + (f", laatste bericht {last:%Y-%m-%d %H:%M}" if last else ", nog geen berichten"))
    return "\n".join(lines) or "Dit project heeft geen chats."


def read_chat(session: Session, project_id: int, args: dict) -> str:
    chat = _find(session, project_id, args.get("chat", ""))
    limit = max(1, min(int(args.get("limit") or DEFAULT_MESSAGES), MAX_MESSAGES))
    q = select(db.Message).where(db.Message.chat_id == chat.id, db.Message.kind == "text")
    if args.get("before_id"):
        q = q.where(db.Message.id < int(args["before_id"]))
    rows = list(reversed(session.exec(q.order_by(db.Message.id.desc()).limit(limit + 1)).all()))
    more, rows = len(rows) > limit, rows[-limit:]
    names: dict[tuple[str, int], str] = {}

    def author(m: db.Message) -> str:
        key = ("bot", m.author_bot_id) if m.author_bot_id else ("user", m.author_user_id or 0)
        if key not in names:
            if key[0] == "bot":
                b = session.get(db.Bot, key[1])
                names[key] = f"{b.name if b else 'bot'} (bot)"
            else:
                u = session.get(db.User, key[1])
                names[key] = (u.name or u.email) if u else "?"
        return names[key]

    out = [f"Chat #{chat.id} {chat.name}" + (" (gearchiveerd)" if chat.archived_at else "")
           + (f"; er zijn oudere berichten (before_id={rows[0].id})" if more and rows else "")]
    for m in rows:
        text = m.content if len(m.content) <= MESSAGE_LIMIT else m.content[:MESSAGE_LIMIT] + " ... (ingekort)"
        out.append(f"[{m.id}] {m.created_at:%Y-%m-%d %H:%M} {author(m)}: {text}")
    if len(out) == 1:
        out.append("(geen berichten)")
    result = "\n\n".join(out)
    return result if len(result) <= READ_LIMIT else "... (begin weggelaten)\n" + result[-READ_LIMIT:]


def post_chat(session: Session, ctx, args: dict) -> str:
    from . import agent
    chat = _find(session, ctx.project.id, args.get("chat", ""))
    if chat.archived_at:
        raise ValueError(f"chat #{chat.id} {chat.name} is gearchiveerd; daar kan niets bij")
    text = str(args.get("text") or "").strip()
    if not text:
        raise ValueError("text is leeg")
    if len(text) > POST_LIMIT:
        raise ValueError(f"bericht is {len(text)} tekens, het maximum is {POST_LIMIT}")
    who = ctx.requester.name or ctx.requester.email
    header = f"*{ctx.bot.name}, namens {who}, vanuit #{ctx.chat.id} {ctx.chat.name}*"
    m = agent.add_message(session, ctx.project.id, chat_id=chat.id, author_bot_id=ctx.bot.id, kind="text",
                          content=f"{header}\n\n{text}",
                          meta={"posted_from_chat": ctx.chat.id, "on_behalf_of": ctx.requester.id,
                                "from_turn": ctx.turn.id})
    started = agent.on_bot_message(session, ctx, m)
    names = ", ".join(f"@{session.get(db.Bot, t.bot_id).handle}" for t in started)
    return (f"geplaatst in #{chat.id} {chat.name} (bericht {m.id})"
            + (f"; gestart: {names}" if started else ""))


def request_secret(session: Session, ctx, args: dict) -> str:
    from . import agent, project_secrets as ps
    name = str(args.get("name") or "").strip()
    keys = [str(k).strip() for k in (args.get("keys") or []) if str(k).strip()]
    if not ps.NAME.match(name):
        raise ValueError("name: kleine letters, cijfers, - en _ (max 40), bv. gmail")
    if not keys or len(keys) > ps.MAX_KEYS or len(set(keys)) != len(keys) or not all(ps.KEY.match(k) for k in keys):
        raise ValueError(f"keys: 1 tot {ps.MAX_KEYS} verschillende namen als GMAIL_USER (letters, cijfers, _)")
    existing = session.exec(select(db.ProjectSecret).where(db.ProjectSecret.project_id == ctx.project.id,
                                                           db.ProjectSecret.name == name)).first()
    have = [k for k in keys if existing and k in (existing.keys or [])]
    reason = str(args.get("reason") or "").strip()[:300]
    m = agent.add_message(session, ctx.project.id, chat_id=ctx.chat.id, author_bot_id=ctx.bot.id,
                          turn_id=ctx.turn.id, kind="secret_request",
                          content=f"{ctx.bot.name} vraagt om geheim {name}" + (f": {reason}" if reason else ""),
                          meta={"name": name, "keys": keys, "existing": have, "reason": reason, "status": "open",
                                "path": ps.path(name)})
    return (f"Kaart geplaatst (bericht {m.id}). Rond nu je beurt af en zeg waarvoor je {name} nodig hebt; zodra "
            f"iemand hem invult, staat hij in {ps.path(name)} en start een bericht je opnieuw. Vraag nooit om de "
            "waarde in de chat te plakken.")


def _schedule_line(session: Session, s) -> str:
    from . import schedules
    o = schedules.schedule_out(session, s)
    state = "aan" if s.enabled else ("uit" + (f" ({s.note})" if s.note else ""))
    nxt = ", ".join(o["upcoming"]) or "geen"
    return (f"[{s.id}] chat #{s.chat_id}, @{o['bot']['handle'] if o['bot'] else '?'}, {o['description']}, {state}, "
            f"volgende: {nxt}, gemaakt door {o['creator']}: {s.content[:200]}")


def _schedule_tool(session: Session, ctx, name: str, args: dict) -> str:
    from . import access, schedules
    if name == "schedule_list":
        chat_id = _find(session, ctx.project.id, args["chat"]).id if args.get("chat") else None
        rows = schedules.visible(session, ctx.project.id, chat_id)
        return "\n".join(_schedule_line(session, s) for s in rows) or "Geen geplande opdrachten."
    if name == "schedule_delete":
        s = session.get(db.Schedule, int(args.get("id") or 0))
        if s is None or s.deleted_at is not None or s.project_id != ctx.project.id:
            raise ValueError("geplande opdracht niet gevonden")
        if ctx.requester.id != s.created_by and not access.is_owner(session, ctx.requester, ctx.project.id):
            raise ValueError("alleen wie de opdracht maakte of een eigenaar van het project mag hem verwijderen")
        schedules.delete(session, s)
        return f"geplande opdracht {s.id} verwijderd"
    chat = _find(session, ctx.project.id, args["chat"]) if args.get("chat") else session.get(db.Chat, ctx.chat.id)
    handle = str(args.get("bot") or "").strip().lstrip("@").lower()
    bot = ctx.bot
    if handle:
        bots = session.exec(select(db.Bot).where(db.Bot.project_id == ctx.project.id,
                                                 db.Bot.deleted_at == None)).all()  # noqa: E711
        bot = next((b for b in bots if b.handle.lower() == handle), None)
        if bot is None:
            raise ValueError(f"geen bot @{handle} in dit project")
    s = schedules.create(session, session.get(db.Project, ctx.project.id), chat, session.get(db.Bot, bot.id),
                         session.get(db.User, ctx.requester.id), str(args.get("text") or ""), args.get("cron"),
                         args.get("run_at"), args.get("timezone"))
    return "gepland: " + _schedule_line(session, s)


def execute_chat(ctx, name: str, args: dict) -> str | None:
    if name not in CHAT_TOOLS:
        return None
    with Session(db.get_engine()) as session:
        if name == "list_chats":
            return list_chats(session, ctx.project.id)
        if name == "post_chat":
            return post_chat(session, ctx, args)
        if name == "request_secret":
            return request_secret(session, ctx, args)
        if name.startswith("schedule_"):
            return _schedule_tool(session, ctx, name, args)
        if name == "chat_rename":
            from . import chat_notes, events
            chat = session.get(db.Chat, ctx.chat.id)
            chat_notes.rename(session, chat, args.get("name", ""))
            session.commit()
            events.publish(chat.project_id, {"type": "chats"})
            chat_notes.changed(chat)
            return f"chat heet nu: {chat.name}"
        if name in ("chat_notes_append", "chat_notes_set"):
            from . import chat_notes
            chat = session.get(db.Chat, ctx.chat.id)
            fn = chat_notes.append_notes if name == "chat_notes_append" else chat_notes.set_notes
            fn(session, chat, args.get("text", ""), session.get(db.User, ctx.requester.id),
               session.get(db.Bot, ctx.bot.id))
            session.commit()
            chat_notes.changed(chat)
            return "notitie toegevoegd" if name == "chat_notes_append" else "notities vervangen"
        if name == "deliverable_set":
            from . import deliverables
            did = args.get("id")
            try:
                d = deliverables.set_(session, session.get(db.Chat, ctx.chat.id),
                                      session.get(db.User, ctx.requester.id), args.get("title", ""),
                                      args.get("path", ""), args.get("brief", ""),
                                      by_bot=session.get(db.Bot, ctx.bot.id), kind=args.get("kind") or "file",
                                      url=args.get("url", ""), deliverable_id=int(did) if did else None,
                                      turn_id=ctx.turn.id)
            except LookupError as e:
                raise ValueError(str(e))
            where = d.url if d.kind == "url" else f"/workspace/{d.path}"
            return f"resultaat {d.id} van deze chat: {d.title}, {where}"
        return read_chat(session, ctx.project.id, args)
