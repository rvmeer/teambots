"""A chat's intent and notes (plan docs/plans/chat-instellingen.md, step 1).

Intent: what the chat is for and what it must deliver, including its results. Only people change it (chat settings);
every bot turn in the chat gets it in its prompt, and no tool changes it.
Notes: running notes of people and bots, like the PRs that were merged or a summary. Bots append a line without
approval (chat_notes_append); replacing all notes (chat_notes_set) asks for approval. Every bot turn gets the newest
part of the notes in its prompt."""
from sqlmodel import Session, func, select

from . import db, events

NAME_MAX = 100
INTENT_MAX = 4000
NOTES_MAX = 20_000
APPEND_MAX = 2000      # characters per appended note
PROMPT_NOTES = 2000    # characters of notes in a bot's prompt, newest kept


def _clean(text: str, limit: int, what: str) -> str:
    text = str(text or "").replace("\r\n", "\n").strip()
    if len(text) > limit:
        raise ValueError(f"{what} is {len(text)} tekens, het maximum is {limit}")
    return text


def set_intent(session: Session, chat: db.Chat, text: str) -> None:
    """Only through the chat settings, by a person."""
    if chat.archived_at:
        raise ValueError("deze chat is gearchiveerd")
    chat.intent = _clean(text, INTENT_MAX, "intentie")
    session.add(chat)


def _stamp(chat: db.Chat, user: db.User | None, bot: db.Bot | None) -> None:
    chat.notes_updated_at = db.now()
    chat.notes_updated_by = user.id if user else None
    chat.notes_updated_by_bot = bot.id if bot else None


def set_notes(session: Session, chat: db.Chat, text: str, user: db.User | None = None,
              bot: db.Bot | None = None) -> None:
    if chat.archived_at:
        raise ValueError("deze chat is gearchiveerd")
    text = _clean(text, NOTES_MAX, "notities")
    if text == chat.notes:
        return
    chat.notes = text
    _stamp(chat, user, bot)
    session.add(chat)


def append_notes(session: Session, chat: db.Chat, text: str, user: db.User | None = None,
                 bot: db.Bot | None = None) -> None:
    """A new line (or paragraph) at the end, as a list item. The oldest lines go when the notes get too long."""
    if chat.archived_at:
        raise ValueError("deze chat is gearchiveerd")
    text = _clean(text, APPEND_MAX, "notitie")
    if not text:
        raise ValueError("notitie is leeg")
    line = text if text.startswith(("- ", "* ", "#")) else f"- {text}"
    notes = (chat.notes.rstrip() + "\n" + line) if chat.notes.strip() else line
    while len(notes) > NOTES_MAX and "\n" in notes:
        notes = notes.split("\n", 1)[1]
    chat.notes = notes[-NOTES_MAX:]
    _stamp(chat, user, bot)
    session.add(chat)


def rename(session: Session, chat: db.Chat, name: str) -> None:
    if chat.archived_at:
        raise ValueError("deze chat is gearchiveerd")
    name = " ".join(str(name or "").split())
    if not name:
        raise ValueError("naam is leeg")
    if len(name) > NAME_MAX:
        raise ValueError(f"naam is {len(name)} tekens, het maximum is {NAME_MAX}")
    chat.name = name
    session.add(chat)


def changed(chat: db.Chat) -> None:
    events.publish(chat.project_id, {"type": "chat_settings", "chat_id": chat.id})


def _name(session: Session, user_id: int | None, bot_id: int | None) -> str | None:
    if bot_id:
        b = session.get(db.Bot, bot_id)
        return b.name if b else "?"
    if user_id:
        u = session.get(db.User, user_id)
        return (u.name or u.email) if u else "?"
    return None


def settings(session: Session, chat: db.Chat) -> dict:
    """Everything the chat settings panel shows that the chat list does not have."""
    last = session.exec(select(db.Message).where(db.Message.chat_id == chat.id, db.Message.kind == "text")
                        .order_by(db.Message.id.desc()).limit(1)).first()
    count = session.exec(select(func.count()).select_from(db.Message).where(
        db.Message.chat_id == chat.id, db.Message.kind == "text")).one()
    iso = (lambda t: t.isoformat() if t else None)
    return {"id": chat.id, "name": chat.name, "intent": chat.intent, "notes": chat.notes,
            "intent_max": INTENT_MAX, "notes_max": NOTES_MAX,
            "notes_updated_at": iso(chat.notes_updated_at),
            "notes_updated_by": _name(session, chat.notes_updated_by if not chat.notes_updated_by_bot else None,
                                      chat.notes_updated_by_bot),
            "created_by": _name(session, chat.created_by, None), "created_at": iso(chat.created_at),
            "last_message_at": iso(last.created_at) if last else None,
            "last_message_by": _name(session, last.author_user_id, last.author_bot_id) if last else None,
            "messages": count, "archived": chat.archived_at is not None}


def prompt(chat: db.Chat) -> str:
    """What every bot turn in the chat needs to know about its intent and notes."""
    parts = []
    if chat.intent.strip():
        parts.append("Intent (what this chat is for and must deliver; set by the people here, you do not change "
                     "it):\n" + chat.intent.strip())
    notes = chat.notes.strip()
    if notes:
        if len(notes) > PROMPT_NOTES:
            cut = notes[-PROMPT_NOTES:]
            notes = "... (older notes left out)\n" + (cut.split("\n", 1)[1] if "\n" in cut else cut)
        parts.append("Notes (kept by people and bots, oldest first):\n" + notes)
    head = "\n\n".join(parts) + "\n\nKeep the intent in mind; when your work touches a result of this chat, update " \
        "it." if parts else "This chat has no intent or notes yet."
    return (f"## This chat\nName: {chat.name}. Rename it with chat_rename when the subject changes or the name no "
            "longer fits.\n" + head + " When you finish something worth remembering here (a merged PR, a decision, "
            "a summary), add one short line with chat_notes_append.")
