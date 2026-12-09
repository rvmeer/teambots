"""The MCP tools: a thin layer over the read-only API (app/api/v1.py).

Each tool names the scope it needs and validates its arguments with a pydantic model; the work is done by the same
function as the matching /api/v1 endpoint, with the person who owns the key. So a tool sees exactly what that person
sees in the app: only their projects (membership is checked per call), no deleted chats.
"""
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session, select

from .. import db
from ..api import v1
from ..api.chats import post_text


POST_MAX = 8000


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


class ProjectArgs(_Args):
    project_id: int = Field(description="Project id from projects_list", ge=1)


class ChatsArgs(ProjectArgs):
    include_archived: bool = Field(False, description="Also archived chats")


class ChatIdArgs(ProjectArgs):
    chat_id: int = Field(description="Chat id from chats_list", ge=1)


class ChatReadArgs(ProjectArgs):
    chat_id: int = Field(description="Chat id from chats_list", ge=1)
    before_id: Optional[int] = Field(None, description="Only messages with a lower id (page back)", ge=1)
    limit: Optional[int] = Field(None, description=f"Messages, default {v1.READ_DEFAULT}, max {v1.READ_MAX}",
                                 ge=1, le=v1.READ_MAX)


class SearchArgs(ProjectArgs):
    query: str = Field(description="Text to look for, case-insensitive", min_length=1, max_length=200)
    chat_id: Optional[int] = Field(None, description="Only this chat", ge=1)
    include_archived: bool = Field(False, description="Also archived chats")
    limit: Optional[int] = Field(None, description=f"Hits, default {v1.SEARCH_DEFAULT}, max {v1.SEARCH_MAX}",
                                 ge=1, le=v1.SEARCH_MAX)


class OpenItemsArgs(_Args):
    project_id: Optional[int] = Field(None, description="Only this project; all your projects when left out", ge=1)


class TasksArgs(ProjectArgs):
    status: Literal["open", "recent", "all"] = Field("open", description="open: queued or running; recent: also "
                                                     "the last 7 days; all")
    limit: Optional[int] = Field(None, ge=1, le=v1.LIST_LIMIT)


class PostArgs(ProjectArgs):
    chat_id: int = Field(description="Chat id from chats_list", ge=1)
    content: str = Field(description="The message, as you would type it in the chat. Name a bot with @handle to "
                         "give it a task; a message without @ answers the bot that asked you something there.",
                         min_length=1, max_length=POST_MAX)


class PrArgs(ProjectArgs):
    repo: Optional[str] = Field(None, description="Only this repo", min_length=1, max_length=100,
                                pattern=r"^[A-Za-z0-9._\- ]+$")
    pr_id: Optional[int] = Field(None, description="One pull request by its number", ge=1)
    status: Literal["active", "completed", "abandoned", "all"] = "active"


@dataclass
class Tool:
    name: str
    title: str
    description: str
    scope: str  # "read" | "write"
    args: type[_Args]
    run: Callable[[Session, db.User, Any, dict], Any | Awaitable[Any]]  # via: who posts through what (meta.via)

    def definition(self) -> dict:
        schema = self.args.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return {"name": self.name, "title": self.title, "description": self.description, "inputSchema": schema,
                "annotations": {"title": self.title, "readOnlyHint": self.scope == "read", "destructiveHint": False,
                                "idempotentHint": self.scope == "read", "openWorldHint": self.name == "pr_status"}}


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("projects_list", "Projecten", "The TeamBots projects you are a member of (id and name). Start here to "
         "find the project_id the other tools need.", "read", NoArgs,
         lambda s, u, a, via: {"generated_at": db.iso_z(db.now()),
                          "projects": [v1.project_out(p) for p in v1._my_projects(s, u)]}),
    Tool("project_status", "Projectstatus", "The state of one project: open questions of bots to people, bot tasks "
         "that are queued or running, and approvals that wait.", "read", ProjectArgs,
         lambda s, u, a, via: v1.status(a.project_id, u, s)),
    Tool("chats_list", "Chats", "The chats of a project: id, name, last message time and which bots are busy there.",
         "read", ChatsArgs, lambda s, u, a, via: v1.chats_data(s, u, a.project_id, a.include_archived)),
    Tool("chat_read", "Chat lezen", "The text messages of one chat, oldest first; the newest page unless before_id "
         "is given. Use before_id from the answer to page back.", "read", ChatReadArgs,
         lambda s, u, a, via: v1.chat_messages_data(s, u, a.project_id, a.chat_id, a.before_id, a.limit)),
    Tool("chat_info", "Chat-info", "What one chat is for and what it delivers: its intent, its notes (e.g. merged "
         "PRs, decisions) and its results (files or links the chat keeps up to date, with the brief of each).",
         "read", ChatIdArgs, lambda s, u, a, via: v1.chat_info_data(s, u, a.project_id, a.chat_id)),
    Tool("chats_search", "Zoeken in chats", "Search chat titles and messages in a project for a text; matching titles "
         "first (message_id is null), then messages newest first, with chat, message id, author and a snippet.", "read", SearchArgs,
         lambda s, u, a, via: v1.search_data(s, u, a.project_id, a.query, a.chat_id, a.include_archived, a.limit)),
    Tool("my_open_items", "Wat staat er voor mij open", "What waits for you: questions of bots for you, approvals for "
         "you, unread messages that name you, and bot tasks running for you. One project or all of them.", "read",
         OpenItemsArgs, lambda s, u, a, via: v1.open_items_data(s, u, a.project_id)),
    Tool("tasks_list", "Bot-taken", "The tasks of the bots in a project (who asked, which bot, which chat, status).",
         "read", TasksArgs, lambda s, u, a, via: v1.tasks_data(s, u, a.project_id, a.status, a.limit)),
    Tool("chat_post", "Bericht plaatsen", "Post a message in a chat of a project as you, the same as typing it in "
         "the app: @handle starts that bot, and a reply without @ goes to the bot that asked you something there. "
         "TeamBots marks it as sent through this assistant. It can not approve bot actions.", "write", PostArgs,
         lambda s, u, a, via: _post(s, u, a, via)),
    Tool("pr_status", "Pull requests", "Pull requests of the repo(s) linked to a project (Azure DevOps or GitHub), "
         "read with your own account: title, status, branches, reviewers and votes, merge status.", "read", PrArgs,
         lambda s, u, a, via: v1.pull_requests_data(s, u, a.project_id, a.repo, a.pr_id, a.status)),
]}


async def _post(session: Session, user: db.User, args: PostArgs, via: dict) -> dict:
    from .. import access, agent
    p = access.member_project(session, user, args.project_id)
    chat = access.project_chat(session, p, args.chat_id)
    m = await post_text(session, user, chat, p, args.content, {"via": via})
    started = [t.bot_id for t in session.exec(select(db.Turn).where(db.Turn.trigger_message_id == m.id)).all()]
    bots = [b.name for b in (session.get(db.Bot, i) for i in started) if b]
    return {"generated_at": db.iso_z(db.now()), "project_id": p.id, "chat_id": chat.id, "message_id": m.id,
            "content": m.content, "started_bots": bots,
            "url": f"/?project={p.id}&chat={chat.id}&message={m.id}"}
