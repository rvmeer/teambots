"""Tools for the other chats of the bot's own project: list them, read their messages and post in them.

Every project member sees every chat of the project in full, so a bot that reads them shows nothing the person who
addressed it could not see. Only chats of the turn's project; deleted chats never; text messages only (no steps,
approvals or tool output). Posting needs no approval either; a posted message says which bot sent it, for whom and
from which chat, and an @bot in it starts that bot like any bot reply (app/agent.py on_bot_message)."""
from sqlmodel import Session, select

from . import db

CHAT_TOOLS = {"list_chats", "read_chat", "post_chat", "request_secret"}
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
]


def _chats(session: Session, project_id: int) -> list[db.Chat]:
    return list(session.exec(select(db.Chat).where(db.Chat.project_id == project_id,
                                                   db.Chat.deleted_at == None)  # noqa: E711
                             .order_by(db.Chat.id)).all())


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
        return read_chat(session, ctx.project.id, args)
