"""Data model (SQLModel) and the database engine."""
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, JSON, LargeBinary, UniqueConstraint
from sqlmodel import Field, Session, SQLModel, create_engine

from . import config


def now() -> datetime:
    return datetime.now(timezone.utc)


def naive_utc(t: datetime) -> datetime:
    """SQLite gives back naive datetimes (which are UTC); compare everything that way."""
    return t.replace(tzinfo=None) if t.tzinfo is None else t.astimezone(timezone.utc).replace(tzinfo=None)


def iso_z(t: Optional[datetime]) -> Optional[str]:
    """ISO 8601 in UTC with a Z and whole seconds, for the read-only API (api/v1.py)."""
    return None if t is None else naive_utc(t).replace(microsecond=0).isoformat() + "Z"


LIVE_TURN = ("queued", "running")  # a turn in one of these states is not finished


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    oid: str = Field(index=True)
    tid: str
    email: str = Field(index=True)
    name: str = ""
    created_at: datetime = Field(default_factory=now)


class LoginSession(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    token_hash: str = Field(index=True, unique=True)
    user_id: int = Field(foreign_key="user.id")
    created_at: datetime = Field(default_factory=now)
    expires_at: datetime


class FederatedIdentity(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("issuer", "subject"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    issuer: str
    subject: str


class LinkedAccount(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("user_id", "org"), UniqueConstraint("org", "issuer", "subject"))
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    org: str
    issuer: str
    subject: str
    email: str
    name: str = ""
    error: str = ""
    # Only project-list metadata is retained, never chats, files, tokens or secrets.
    projects: list = Field(default_factory=list, sa_column=Column(JSON))


class GatewayGrant(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("user_id", "issuer"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    issuer: str
    enabled: bool = False


class FederationAudit(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("direction", "peer", "operation_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=now, index=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    direction: str
    peer: str
    operation_id: str
    action: str
    project_id: int
    chat_id: Optional[int] = None
    approval_id: Optional[int] = Field(default=None, unique=True)
    outcome: str = "started"


class UserToken(SQLModel, table=True):
    """A user's delegated refresh token for a source-control provider, encrypted at rest."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    provider: str  # "azure-devops"
    refresh_token_enc: str
    account: str = ""  # the person's login at the provider, where it differs from TeamBots (GitHub)
    host: str = ""  # GitHub: "" is github.com, else a GHE host such as ictgroup.ghe.com (github_auth)
    updated_at: datetime = Field(default_factory=now)


class Project(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    description: str = ""
    # Who created the project; informative only. Owners are the memberships with role "owner" (access.is_owner).
    owner_id: int = Field(foreign_key="user.id")
    agents_md: str = ""
    archived_at: Optional[datetime] = None
    scm_provider: Optional[str] = None
    scm_org: Optional[str] = None
    scm_project: Optional[str] = None
    last_used_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=now)
    memory_gb: int = 2  # memory of the project computer; set by TeamBots admins
    max_parallel_coding: Optional[int] = None  # coding runs at the same time; None follows the advice (coding.py)
    auto_mention: bool = False  # a message without @ gets one when the router model is sure enough (router.py)
    voice_beta: bool = False  # talk to bots through GPT-Live (voice.py); set by TeamBots admins
    github_models_org: Optional[str] = None  # GitHub Models calls billed to this organisation (llm.py); owner sets it
    compute_target: str = "local"  # where the project computer runs (sandbox/targets.py); set by TeamBots admins
    knowledge_branch: str = ""  # branch of the project in TB_KNOWLEDGE_REPO (knowledge.py), fixed at the first sync
    ssh_host_key: str = ""  # public host key of the project computer's sshd (ssh_keys.py), for known_hosts
    # Project computer from this repo's devcontainer.json (devcontainer.py); empty: the standard image. Admins set it.
    devcontainer_repo: str = ""
    devcontainer_image: str = ""  # last image built successfully; sandboxd runs it
    devcontainer_key: str = ""  # hash of the .devcontainer of the last build (attempt); a change builds again
    devcontainer_status: str = ""  # "" | building | ok | failed
    devcontainer_error: str = ""  # why the last build failed, with the end of its log


class ProjectSecret(SQLModel, table=True):
    """A named set of KEY=value lines; the app writes them to /workspace/.secrets/<name>.env (project_secrets.py).
    The values are only stored encrypted and never leave the app again, except into that file."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    name: str
    keys: list = Field(default_factory=list, sa_column=Column(JSON))
    values_enc: str = ""  # Fernet(JSON {key: value}), secrets.encrypt
    updated_by: Optional[int] = Field(default=None, foreign_key="user.id")
    updated_at: datetime = Field(default_factory=now)


class SshKey(SQLModel, table=True):
    """A member's public SSH key for the project computer (VS Code Remote-SSH, ssh_keys.py). Only keys of current
    members go into its authorized_keys."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    key: str  # "<type> <base64>", without comment or options
    label: str = ""
    fingerprint: str = ""  # SHA256:..., as ssh-keygen -l shows it
    created_at: datetime = Field(default_factory=now)


class Membership(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    role: str = "member"  # "owner" | "member"
    removed_at: Optional[datetime] = None
    handle: str = ""       # @name in this project; shares one namespace with the bots
    description: str = ""  # their role in this project, for the bots


class Invite(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, unique=True)
    project_id: int = Field(foreign_key="project.id")
    created_by: int = Field(foreign_key="user.id")
    revoked_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=now)


# Engines of personal bots that run in their owner's own computer on the owner's own login: the GitHub Copilot CLI
# (besluit 033) and Claude Code on the owner's Claude subscription (besluit 038).
PERSONAL_ENGINES = ("copilot", "claude-personal")


class Bot(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    name: str
    handle: str
    instructions: str = ""
    model: str = ""
    auto_approve: bool = False
    scm_enabled: bool = False
    kind: str = "chat"  # "chat": TeamBots' own tool loop; "coding": a coding agent (engine) in the project computer
    engine: str = ""    # "claude-code", "opencode", or one of PERSONAL_ENGINES; "" TeamBots' own loop
    # Bots from before skills existed get every skill of the project once (skills.migrate); a new bot starts without.
    skills_pending_all: bool = False
    # A personal bot: only this person sees, sets and addresses it, and it runs on their own GitHub account
    # (GitHub models, besluit 031). None: a project bot, for everyone and paid by the project.
    owner_user_id: Optional[int] = Field(default=None, foreign_key="user.id")
    disabled_at: Optional[datetime] = None  # switched off: starts nowhere, but keeps its settings and history
    deleted_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=now)


class BotSkill(SQLModel, table=True):
    """A bot has a skill of its project: knowledge/skills/<skill_name>/SKILL.md on the project computer (skills.py).
    Several bots can have the same skill."""
    id: Optional[int] = Field(default=None, primary_key=True)
    bot_id: int = Field(foreign_key="bot.id", index=True)
    skill_name: str
    created_at: datetime = Field(default_factory=now)


class Chat(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    name: str
    created_by: Optional[int] = Field(default=None, foreign_key="user.id")  # None for chats from before this column
    archived_at: Optional[datetime] = None  # read-only and listed apart; can be brought back
    sort: int = 0  # place in the sidebar, the same for every member; dragged into order (api/chats.py)
    deleted_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=now)
    # What the chat is for and what it must deliver (chat_notes.py); only people change it, every bot gets it.
    intent: str = ""
    # Running notes of people and bots, e.g. merged PRs or a summary; bots append without approval.
    notes: str = ""
    notes_updated_at: Optional[datetime] = None
    notes_updated_by: Optional[int] = Field(default=None, foreign_key="user.id")
    notes_updated_by_bot: Optional[int] = Field(default=None, foreign_key="bot.id")


def next_chat_sort(session: Session, project_id: int) -> int:
    """A new chat comes last in the sidebar, also after chats were dragged into another order."""
    from sqlalchemy import func
    from sqlmodel import select
    top = session.exec(select(func.max(Chat.sort)).where(Chat.project_id == project_id)).one()
    return (top or 0) + 1


class Message(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    chat_id: int = Field(foreign_key="chat.id", index=True)
    author_user_id: Optional[int] = Field(default=None, foreign_key="user.id")
    author_bot_id: Optional[int] = Field(default=None, foreign_key="bot.id")
    turn_id: Optional[int] = Field(default=None, foreign_key="turn.id")
    kind: str = "text"  # text | step | approval | error | relogin
    content: str = ""
    # Extra data per kind; a person's text message that got an automatic @mention has
    # meta["auto_mention"] = {"handle", "confidence"} (router.py).
    meta: dict = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now)


class Turn(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    bot_id: int = Field(foreign_key="bot.id", index=True)
    chat_id: int = Field(foreign_key="chat.id")
    # Who acts in this turn: approves its actions, and DevOps and git run with their token. That is whoever wrote
    # the trigger message, also when it answers a bot's question.
    requested_by: int = Field(foreign_key="user.id")
    # When the turn continues after an answer: who gave the task the bot still works on (None: requested_by).
    task_by: Optional[int] = Field(default=None, foreign_key="user.id")
    # How many bots in a row started each other to get here: 0 when a person started it.
    bot_depth: int = 0
    # Restarts of the app this turn survived (it is resumed, not dropped; see agent.resume_unfinished_turns).
    resumes: int = 0
    # Started by speech (voice.py): runs without approval cards, the person is talking and cannot click.
    voice: bool = False
    # Coding turns: sha256 of the bridge token claude runs with, and how far its output has been read, so a new
    # app process can take over a claude that kept running in the project computer.
    bridge_key: str = ""
    cc_offset: int = 0
    trigger_message_id: Optional[int] = None
    status: str = "queued"  # queued | running | done | stopped | error
    waiting_for: str = ""   # while queued: "slot" when the project's coding runs are all taken
    # What the bot is doing now, for the run bar: activity, tool, since, started, steps, note, todos.
    progress: Optional[dict] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now)
    finished_at: Optional[datetime] = None
    # Traceability (trace.py): the bot turn whose message started this one, what the bot ran with, and how it failed.
    parent_turn_id: Optional[int] = Field(default=None, index=True)
    model: str = ""
    instructions_hash: str = ""  # sha256 of Bot.instructions at the start
    agents_md_hash: str = ""     # sha256 of Project.agents_md at the start
    otel_trace_id: str = ""      # the turn's trace in Application Insights
    error: str = ""


class Question(SQLModel, table=True):
    """A bot asked a person something with @handle; that person's next message in the chat goes back to the bot."""
    id: Optional[int] = Field(default=None, primary_key=True)
    chat_id: int = Field(foreign_key="chat.id", index=True)
    bot_id: int = Field(foreign_key="bot.id")
    user_id: int = Field(foreign_key="user.id")       # who was asked
    requester_id: int = Field(foreign_key="user.id")  # who gave the task the bot works on
    message_id: int
    created_at: datetime = Field(default_factory=now)
    answered_at: Optional[datetime] = None


class Mention(SQLModel, table=True):
    """A person named with @handle in a chat message, or asked to approve a bot's action; unread until they open
    that chat."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    chat_id: int = Field(foreign_key="chat.id", index=True)
    message_id: int = Field(foreign_key="message.id")
    created_at: datetime = Field(default_factory=now)
    read_at: Optional[datetime] = None


class CodingSession(SQLModel, table=True):
    """The coding agent's own session per bot and chat, so a conversation continues (--resume)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    bot_id: int = Field(foreign_key="bot.id", index=True)
    chat_id: int = Field(foreign_key="chat.id")
    session_id: str
    updated_at: datetime = Field(default_factory=now)


class Approval(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    turn_id: int = Field(foreign_key="turn.id")
    message_id: Optional[int] = None
    tool: str
    args: dict = Field(default_factory=dict, sa_column=Column(JSON))
    status: str = "pending"  # pending | allow_once | allow_always | deny
    decided_by: Optional[int] = None


class AlwaysAllow(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    bot_id: int = Field(foreign_key="bot.id")
    chat_id: int = Field(foreign_key="chat.id")
    tool: str
    # Set for DevOps writes: they act under a person's name, so "always" holds only for that person.
    user_id: Optional[int] = Field(default=None, foreign_key="user.id")


class ApiKey(SQLModel, table=True):
    """A personal key for the MCP server (app/mcp). Only an HMAC of the key is stored; the key is shown once."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    name: str = ""
    prefix: str = ""  # the first characters, so a person recognises the key in the list
    key_hash: str = Field(index=True, unique=True)
    scope: str = "read"  # "read" | "write"; write includes read
    expires_at: datetime
    revoked_at: Optional[datetime] = None
    last_used_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=now)


class OAuthClient(SQLModel, table=True):
    """An app that registered itself for OAuth on /mcp (RFC 7591), e.g. Grok. Public client: no secret, PKCE."""
    id: Optional[int] = Field(default=None, primary_key=True)
    client_id: str = Field(index=True, unique=True)
    name: str = ""
    redirect_uris: list = Field(default_factory=list, sa_column=Column(JSON))
    ip: str = ""
    created_at: datetime = Field(default_factory=now)
    approved_at: Optional[datetime] = None  # first consent; a client never approved is gone after a day


class OAuthCode(SQLModel, table=True):
    """An authorization code: one use, ten minutes, bound to client, redirect URI, PKCE challenge and resource."""
    id: Optional[int] = Field(default=None, primary_key=True)
    code_hash: str = Field(index=True, unique=True)
    client_id: str
    user_id: int = Field(foreign_key="user.id")
    redirect_uri: str
    code_challenge: str
    scope: str = "read"
    resource: str = ""
    expires_at: datetime
    used_at: Optional[datetime] = None
    grant_id: Optional[int] = None  # the grant it became, revoked when someone tries the code again


class OAuthGrant(SQLModel, table=True):
    """A person's consent for one client: the current access and refresh token (HMAC only), rotated on refresh."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    client_id: str = Field(index=True)
    scope: str = "read"
    resource: str = ""
    access_hash: str = Field(index=True)
    access_expires_at: datetime
    refresh_hash: str = Field(index=True)
    previous_refresh_hash: str = Field(default="", index=True)  # a used refresh token; seen again = stolen
    refresh_expires_at: datetime
    created_at: datetime = Field(default_factory=now)
    last_used_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None


class McpAudit(SQLModel, table=True):
    """One row per MCP request that reached the server: who (key, person), what (method, tool, arguments without
    secrets) and how it ended. Rejected requests (no or a bad key, rate limit, Origin) are kept too."""
    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=now, index=True)
    api_key_id: Optional[int] = Field(default=None, index=True)
    oauth_grant_id: Optional[int] = None
    user_id: Optional[int] = None
    ip: str = ""
    method: str = ""
    tool: str = ""
    arguments: str = ""
    outcome: str = ""  # ok | error | denied | invalid | unauthorized | rate_limited | forbidden_origin
    detail: str = ""
    duration_ms: int = 0


class McpServer(SQLModel, table=True):
    """An external MCP server the project's bots may use (app/mcp_client.py, besluit 027). It runs in the project
    computer: stdio as a process started per call, http by a request from there. `tools` is the cached tools/list
    with per tool the team's choice: enabled and access ("read" needs no approval, "write" does)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    name: str
    transport: str = "stdio"  # "stdio" | "http"
    argv: list = Field(default_factory=list, sa_column=Column(JSON))  # stdio: the command and its arguments
    url: str = ""  # http: the streamable HTTP endpoint
    headers: dict = Field(default_factory=dict, sa_column=Column(JSON))  # http: values may hold ${KEY} of the secret
    secret: str = ""  # name of a ProjectSecret; its keys become the env of a stdio server and ${KEY} in headers
    owner_id: int = Field(foreign_key="user.id")  # who added it
    owner_only: bool = True  # the tools exist only in turns where the owner is the one who acts
    enabled: bool = True
    tools: list = Field(default_factory=list, sa_column=Column(JSON))
    tools_at: Optional[datetime] = None
    error: str = ""  # of the last tools/list
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class McpCall(SQLModel, table=True):
    """One row per call of a bot to an external MCP server: who, which tool, how it ended. No arguments or output."""
    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=now, index=True)
    project_id: int = Field(index=True)
    server_id: Optional[int] = None
    server: str = ""
    tool: str = ""
    bot_id: Optional[int] = None
    turn_id: Optional[int] = None
    user_id: Optional[int] = None
    outcome: str = ""  # ok | error | unavailable
    detail: str = ""
    duration_ms: int = 0


class PushAllow(SQLModel, table=True):
    """A person lets this bot push to feature branches under their name without asking each time. Pushes to
    protected branches (scm.tools.PROTECTED_BRANCHES) still ask."""
    id: Optional[int] = Field(default=None, primary_key=True)
    bot_id: int = Field(foreign_key="bot.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    created_at: datetime = Field(default_factory=now)



class DocComment(SQLModel, table=True):
    """A remark on lines of a .md file in the editor. The first row of a thread has thread_id None and holds the
    anchor (lines and the quoted text, so it can follow the text when the file changes) and the status; replies
    point to it. A row that asked a bot carries the bot, its turn and the snapshot taken just before; a row with a
    bot but no snapshot yet waits for an earlier bot in the same thread (several bots work one after another). Such
    a row has no body when it belongs to the remark above it that named more than one bot."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    path: str = Field(index=True)
    thread_id: Optional[int] = Field(default=None, index=True)
    line_start: int = 0
    line_end: int = 0
    quote: str = ""
    excerpt: str = ""  # the text selected in the preview, within the quoted lines (first row of a thread only)
    body: str = ""
    author_user_id: int = Field(foreign_key="user.id")
    bot_id: Optional[int] = Field(default=None, foreign_key="bot.id")
    turn_id: Optional[int] = Field(default=None, foreign_key="turn.id")
    snapshot_id: Optional[int] = None
    status: str = "open"  # open | resolved (first row of a thread only)
    created_at: datetime = Field(default_factory=now)


class DocSnapshot(SQLModel, table=True):
    """A .md file as it was just before a bot worked on a remark, for "Ongedaan maken"."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    path: str
    text: str
    version: str
    created_at: datetime = Field(default_factory=now)


class DocChat(SQLModel, table=True):
    """The chat where bots work on the remarks of one document (created on the first question to a bot)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    path: str
    chat_id: int = Field(foreign_key="chat.id")


class PromptBlob(SQLModel, table=True):
    """A long text that repeats across model calls (system prompt, tool definitions), stored once by its sha256
    (trace.py). Removed when no LlmCall with content still refers to it."""
    sha256: str = Field(primary_key=True)
    content: str = ""
    created_at: datetime = Field(default_factory=now)


class LlmCall(SQLModel, table=True):
    """One model call in a turn: chat bots (llm.chat) and coding bots (through the bridge). The content (request,
    response) is masked for project secrets, gzipped JSON, and wiped after TB_TRACE_DAYS (trace.purge_expired);
    the rest stays. request holds only the messages after the first base_count of call base_call_id."""
    id: Optional[int] = Field(default=None, primary_key=True)
    turn_id: int = Field(foreign_key="turn.id", index=True)
    model: str = ""
    api: str = ""           # openai | anthropic | responses
    system_sha: str = ""    # PromptBlob
    tools_sha: str = ""     # PromptBlob
    base_call_id: Optional[int] = None
    base_count: int = 0
    message_count: int = 0  # messages in the whole request
    request: Optional[bytes] = Field(default=None, sa_column=Column(LargeBinary))
    response: Optional[bytes] = Field(default=None, sa_column=Column(LargeBinary))
    input_tokens: int = 0
    output_tokens: int = 0
    duration_ms: int = 0
    error: str = ""
    created_at: datetime = Field(default_factory=now)
    content_expires_at: Optional[datetime] = Field(default=None, index=True)  # None: content already wiped


class ToolCall(SQLModel, table=True):
    """One tool call in a turn and how it ended. The step message stays what the chat shows; this row is for
    finding back what happened. args and output are masked and wiped after TB_TRACE_DAYS; the rest stays."""
    id: Optional[int] = Field(default=None, primary_key=True)
    turn_id: int = Field(foreign_key="turn.id", index=True)
    tool: str = ""
    tool_use_id: str = ""  # coding bots: Claude Code's id, to match its result
    args: dict = Field(default_factory=dict, sa_column=Column(JSON))
    output: str = ""        # at most trace.OUTPUT_LIMIT characters
    output_sha256: str = ""  # of the whole output
    output_chars: int = 0
    status: str = "running"  # running | ok | error | denied | stopped
    approval_id: Optional[int] = None
    message_id: Optional[int] = None
    started_at: datetime = Field(default_factory=now)
    duration_ms: int = 0
    content_expires_at: Optional[datetime] = Field(default=None, index=True)


class ChatWorkItem(SQLModel, table=True):
    """A chat linked to an Azure DevOps work item or GitHub issue; its status follows the PRs (workitems.py)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    chat_id: int = Field(foreign_key="chat.id", index=True)
    provider: str  # Project.scm_provider when linked
    ref: str = Field(index=True)  # "123" (Azure DevOps) or "<repo>#12" (GitHub)
    title: str = ""
    state: str = ""
    url: str = ""
    linked_by: int = Field(foreign_key="user.id")  # whose token reads and updates the item
    prs: list = Field(default_factory=list, sa_column=Column(JSON))  # [{id, repo, title, status, url}]
    sync_error: str = ""
    synced_at: Optional[datetime] = None
    done_at: Optional[datetime] = None  # done, closed or removed: no longer followed
    created_at: datetime = Field(default_factory=now)


class ChatDeliverable(SQLModel, table=True):
    """What a chat delivers and keeps up to date (deliverables.py): a cost overview, documentation, a diagram, a link
    to an app. A chat has any number ("Resultaten"); bots get their briefs in their prompt and update them when their
    work touches them."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    chat_id: int = Field(foreign_key="chat.id", index=True)
    title: str
    kind: str = "file"  # file | url
    path: str = ""  # kind file: relative to /workspace; under repos/<repo>/ a repo file, changed through a pull request
    url: str = ""   # kind url: the app or page (http/https)
    sort: int = 0
    updated_turn_id: Optional[int] = None  # the bot turn that last set it
    brief: str = ""  # what it must contain and where the data comes from: the instruction for every update
    set_by: int = Field(foreign_key="user.id")
    set_by_bot: Optional[int] = Field(default=None, foreign_key="bot.id")
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)  # title, path or brief changed
    # The file itself (deliverables.observe): sha256 of what was last seen ("" = not looked yet, "-" = missing), and
    # who changed it and when: a person, or a bot working for that person.
    sha256: str = ""
    changed_at: Optional[datetime] = None
    changed_by: Optional[int] = Field(default=None, foreign_key="user.id")
    changed_by_bot: Optional[int] = Field(default=None, foreign_key="bot.id")


class PrWatch(SQLModel, table=True):
    """A pull request a bot created or set autocomplete on (prwatch.py): TeamBots wakes the bot in its chat when the
    PR is merged or its build fails, so the bot never has to wait for it in its turn."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    chat_id: int = Field(foreign_key="chat.id", index=True)
    bot_id: int = Field(foreign_key="bot.id")
    user_id: int = Field(foreign_key="user.id")  # whose token reads the PR; the wake-up message is theirs
    provider: str  # Project.scm_provider
    repo: str = ""
    pr_id: int
    url: str = ""
    seen: list = Field(default_factory=list, sa_column=Column(JSON))  # events already reported, e.g. "build:123"
    wakes: int = 0
    sync_error: str = ""
    synced_at: Optional[datetime] = None
    done_at: Optional[datetime] = None  # merged, abandoned, given up: no longer followed
    created_at: datetime = Field(default_factory=now)


class AppSetting(SQLModel, table=True):
    """A setting for the whole TeamBots instance, set by an admin (settings.py), e.g. foundry_blocked."""
    key: str = Field(primary_key=True)
    value: str = ""
    updated_by: Optional[int] = Field(default=None, foreign_key="user.id")
    updated_at: datetime = Field(default_factory=now)


class Schedule(SQLModel, table=True):
    """A planned task (schedules.py): at the planned moment the app posts `content` in the chat as the person who
    created it, with @handle of the bot in front, and the bot starts as if that person had typed it."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    chat_id: int = Field(foreign_key="chat.id", index=True)
    bot_id: int = Field(foreign_key="bot.id")
    created_by: int = Field(foreign_key="user.id")  # acts in every run: approvals, DevOps and git
    cron: str = ""                    # 5 fields (minute hour day month weekday); empty for a one-off task
    run_at: Optional[datetime] = None  # one-off task: when (UTC)
    timezone: str = ""                # the cron is read in this zone; empty: config.TIMEZONE
    content: str = ""
    enabled: bool = True
    next_run_at: Optional[datetime] = Field(default=None, index=True)  # UTC; None when there is no next run
    last_run_at: Optional[datetime] = None
    last_turn_id: Optional[int] = None
    failures: int = 0                 # runs in a row that ended in an error
    note: str = ""                    # why the last planned moment did not run, or why the task was paused
    created_at: datetime = Field(default_factory=now)
    deleted_at: Optional[datetime] = None


class Usage(SQLModel, table=True):
    """Model tokens and their estimated cost (USD), one row per model call or coding run (usage.py).
    Since the project overview; older use is only in Application Insights."""
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    bot_id: Optional[int] = Field(default=None, foreign_key="bot.id")
    turn_id: Optional[int] = Field(default=None, foreign_key="turn.id")
    model: str = ""
    input_tokens: int = 0  # cached ones included
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: Optional[float] = None  # None: no price known for this model
    created_at: datetime = Field(default_factory=now, index=True)


_engine = None


def configure(url: str) -> None:
    global _engine
    if url.startswith("sqlite"):
        # A SQLite connection costs nothing to open; no pool, so nothing long-lived can use it up.
        from sqlalchemy.pool import NullPool
        _engine = create_engine(url, connect_args={"check_same_thread": False}, poolclass=NullPool)
    else:
        _engine = create_engine(url)


def get_engine():
    if _engine is None:
        configure(config.DB_URL)
    return _engine


# Columns added after the first release; create_all does not add columns to existing tables.
_ADDED_COLUMNS = {"membership": {"handle": "VARCHAR NOT NULL DEFAULT ''",
                                 "description": "VARCHAR NOT NULL DEFAULT ''"},
                  "bot": {"kind": "VARCHAR NOT NULL DEFAULT 'chat'", "engine": "VARCHAR NOT NULL DEFAULT ''",
                          # existing bots get 1: they receive all skills once (skills.migrate)
                          "skills_pending_all": "BOOLEAN NOT NULL DEFAULT 1",
                          "owner_user_id": "INTEGER", "disabled_at": "DATETIME"},
                  "project": {"memory_gb": "INTEGER NOT NULL DEFAULT 2", "max_parallel_coding": "INTEGER",
                              "auto_mention": "BOOLEAN NOT NULL DEFAULT 0",
                              "voice_beta": "BOOLEAN NOT NULL DEFAULT 0", "github_models_org": "VARCHAR",
                              "ssh_host_key": "VARCHAR NOT NULL DEFAULT ''",
                              "devcontainer_repo": "VARCHAR NOT NULL DEFAULT ''",
                              "devcontainer_image": "VARCHAR NOT NULL DEFAULT ''",
                              "devcontainer_key": "VARCHAR NOT NULL DEFAULT ''",
                              "devcontainer_status": "VARCHAR NOT NULL DEFAULT ''",
                              "devcontainer_error": "VARCHAR NOT NULL DEFAULT ''",
                              "compute_target": "VARCHAR NOT NULL DEFAULT 'local'",
                              "knowledge_branch": "VARCHAR NOT NULL DEFAULT ''"},
                  "chat": {"deleted_at": "DATETIME", "created_by": "INTEGER", "archived_at": "DATETIME",
                           "intent": "VARCHAR NOT NULL DEFAULT ''", "notes": "VARCHAR NOT NULL DEFAULT ''",
                           "notes_updated_at": "DATETIME", "notes_updated_by": "INTEGER",
                           "notes_updated_by_bot": "INTEGER", "sort": "INTEGER NOT NULL DEFAULT 0"},
                  "turn": {"progress": "JSON", "waiting_for": "VARCHAR NOT NULL DEFAULT ''", "task_by": "INTEGER",
                           "bot_depth": "INTEGER NOT NULL DEFAULT 0", "resumes": "INTEGER NOT NULL DEFAULT 0",
                           "bridge_key": "VARCHAR NOT NULL DEFAULT ''", "cc_offset": "INTEGER NOT NULL DEFAULT 0",
                           "voice": "BOOLEAN NOT NULL DEFAULT 0", "parent_turn_id": "INTEGER",
                           "model": "VARCHAR NOT NULL DEFAULT ''", "instructions_hash": "VARCHAR NOT NULL DEFAULT ''",
                           "agents_md_hash": "VARCHAR NOT NULL DEFAULT ''",
                           "otel_trace_id": "VARCHAR NOT NULL DEFAULT ''", "error": "VARCHAR NOT NULL DEFAULT ''"},
                  "usertoken": {"account": "VARCHAR NOT NULL DEFAULT ''", "host": "VARCHAR NOT NULL DEFAULT ''"},
                  "mcpaudit": {"oauth_grant_id": "INTEGER"},
                  "doccomment": {"excerpt": "VARCHAR NOT NULL DEFAULT ''"},
                  "chatdeliverable": {"sha256": "VARCHAR NOT NULL DEFAULT ''", "changed_at": "DATETIME",
                                      "changed_by": "INTEGER", "changed_by_bot": "INTEGER",
                                      "kind": "VARCHAR NOT NULL DEFAULT 'file'", "url": "VARCHAR NOT NULL DEFAULT ''",
                                      "sort": "INTEGER NOT NULL DEFAULT 0", "updated_turn_id": "INTEGER"}}


def _drop_unique_chat_id(con) -> None:
    """ChatDeliverable.chat_id was unique (one result per chat); now a chat has several. SQLite cannot drop a
    constraint, so the table is built again with the same rows."""
    from sqlalchemy import inspect, text
    insp = inspect(con)
    uniques = [u for u in insp.get_unique_constraints("chatdeliverable") if u["column_names"] == ["chat_id"]]
    if not uniques:
        return
    if con.dialect.name != "sqlite":
        for u in uniques:
            con.execute(text(f'ALTER TABLE chatdeliverable DROP CONSTRAINT "{u["name"]}"'))
        return
    cols = [c["name"] for c in insp.get_columns("chatdeliverable")]
    con.execute(text("ALTER TABLE chatdeliverable RENAME TO chatdeliverable_old"))
    for ix in insp.get_indexes("chatdeliverable_old"):
        con.execute(text(f'DROP INDEX IF EXISTS "{ix["name"]}"'))
    SQLModel.metadata.tables["chatdeliverable"].create(con)
    keep = ", ".join(c for c in cols if c in SQLModel.metadata.tables["chatdeliverable"].c)
    con.execute(text(f"INSERT INTO chatdeliverable ({keep}) SELECT {keep} FROM chatdeliverable_old"))
    con.execute(text("DROP TABLE chatdeliverable_old"))


def init_db() -> None:
    from sqlalchemy import inspect, text
    engine = get_engine()
    SQLModel.metadata.create_all(engine)
    with engine.begin() as con:
        for table, columns in _ADDED_COLUMNS.items():
            have = {c["name"] for c in inspect(con).get_columns(table)}
            for name, ddl in columns.items():
                if name not in have:
                    con.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        _drop_unique_chat_id(con)
        # Ownership moved from Project.owner_id to Membership.role: a project without an owner membership gets its
        # creator back as owner. Afterwards the rules (access.set_owner) keep at least one owner.
        con.execute(text(
            "UPDATE membership SET role = 'owner' WHERE removed_at IS NULL AND EXISTS ("
            " SELECT 1 FROM project p WHERE p.id = membership.project_id AND p.owner_id = membership.user_id)"
            " AND NOT EXISTS (SELECT 1 FROM membership o WHERE o.project_id = membership.project_id"
            " AND o.role = 'owner' AND o.removed_at IS NULL)"))


def get_session():
    with Session(get_engine()) as session:
        yield session
