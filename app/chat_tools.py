"""Tools to look at the other chats of the bot's own project: list them and read their messages.

Every project member sees every chat of the project in full, so a bot that reads them shows nothing the person who
addressed it could not see. Only chats of the turn's project; deleted chats never; text messages only (no steps,
approvals or tool output). No approval needed: they only read."""
from sqlmodel import Session, select

from . import db

CHAT_TOOLS = {"list_chats", "read_chat"}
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


def execute_chat(ctx, name: str, args: dict) -> str | None:
    if name not in CHAT_TOOLS:
        return None
    with Session(db.get_engine()) as session:
        if name == "list_chats":
            return list_chats(session, ctx.project.id)
        return read_chat(session, ctx.project.id, args)
