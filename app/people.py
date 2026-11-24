"""People in a project: their @handle (one namespace with the bots) and their role description."""
import re

from sqlmodel import Session, select

from . import db

DESCRIPTION_LIMIT = 2000


def handle_for(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")


def taken_handles(session: Session, project_id: int, except_user_id: int | None = None) -> set[str]:
    bots = session.exec(select(db.Bot.handle).where(db.Bot.project_id == project_id,
                                                    db.Bot.deleted_at == None)).all()  # noqa: E711
    people = session.exec(select(db.Membership).where(db.Membership.project_id == project_id,
                                                      db.Membership.removed_at == None)).all()  # noqa: E711
    return set(bots) | {m.handle for m in people if m.handle and m.user_id != except_user_id}


def pick_handle(user: db.User, taken: set[str]) -> str:
    """First name, else full name, else the full name with a number."""
    full = user.name or user.email.split("@")[0]
    candidates = [handle_for(full.split()[0]) if full.split() else "", handle_for(full)]
    for c in candidates:
        if c and c not in taken:
            return c
    base = candidates[-1] or "lid"
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def ensure_handles(session: Session, project_id: int) -> None:
    """Give every active member without a handle one (members from before handles existed, new members)."""
    rows = session.exec(select(db.Membership, db.User).join(db.User, db.User.id == db.Membership.user_id).where(
        db.Membership.project_id == project_id, db.Membership.removed_at == None,  # noqa: E711
        db.Membership.handle == "").order_by(db.Membership.id)).all()
    for m, user in rows:
        m.handle = pick_handle(user, taken_handles(session, project_id, user.id))
        session.add(m)
        session.flush()
    if rows:
        session.commit()


def team(session: Session, project_id: int) -> list[tuple[db.User, db.Membership]]:
    ensure_handles(session, project_id)
    rows = session.exec(select(db.Membership, db.User).join(db.User, db.User.id == db.Membership.user_id).where(
        db.Membership.project_id == project_id, db.Membership.removed_at == None)  # noqa: E711
        .order_by(db.Membership.id)).all()
    return [(u, m) for m, u in rows]


def continuation_note(members: list, actor: db.User, task_owner: db.User) -> str:
    """For a turn that continues because someone answered the bot's question: whose task it still is, and that the
    person who answered now approves and acts (DevOps and git run on their account)."""
    def who(u: db.User) -> str:
        h = next((m.handle for x, m in members if x.id == u.id), "")
        return (u.name or u.email) + (f" (@{h})" if h else "")
    return (f"This turn continues because {who(actor)} answered your question; the answer is the last message. "
            f"You still work on the task {who(task_owner)} gave you. {actor.name or actor.email} approves your "
            "actions in this turn, and DevOps and git run on their account.")
