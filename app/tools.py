"""What a bot can do, and which of it needs the requester's approval."""
import json
import mimetypes
from dataclasses import dataclass
from typing import Optional

from . import config, db, telemetry
from .sandbox import Sandbox

READ_LIMIT = 20_000
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}  # no SVG: it can carry script
IMAGE_LIMIT = 3_750_000  # stays under the models' 5 MB per image once base64-encoded


def summary(args: dict, limit: int = 120) -> str:
    """One line for a tool call, for the run bar, step messages and the API: the command or path when there is one,
    else the first argument."""
    args = args or {}
    first = next((args[k] for k in ("command", "file_path", "path", "pattern") if args.get(k)),
                 next(iter(args.values()), ""))
    text = first if isinstance(first, str) else json.dumps(first)
    return text if len(text) <= limit else text[:limit - 3] + "..."


def workspace_path(path: str) -> str:
    """Accept both `uploads/a.png` and `/workspace/uploads/a.png`."""
    path = (path or "").strip()
    return path[len("/workspace/"):] if path.startswith("/workspace/") else path


@dataclass
class ToolImage:
    """A tool result the model should see as an image, not as text."""
    path: str
    media_type: str
    data: bytes

    def __str__(self) -> str:
        return f"afbeelding {self.path} ({len(self.data)} bytes) volgt hieronder"


@dataclass
class TurnContext:
    turn: db.Turn
    bot: db.Bot
    chat: db.Chat
    project: db.Project
    requester: db.User  # who acts: approves, and DevOps and git run as them
    sandbox: Sandbox
    task_owner: Optional[db.User] = None  # who gave the task, when that is someone else (the turn answers a question)


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


BASE_TOOLS = [
    _fn("run_command", "Run a shell command in your own terminal on the project's computer (Debian, user bot, "
        "folder /workspace). The working folder and exported variables stay between commands. Returns the exit "
        "code and output.", {"command": {"type": "string"},
                             "timeout": {"type": "integer", "description": "seconds, default 60, max 600"}},
        ["command"]),
    _fn("read_file", "Read a text file, path relative to /workspace.", {"path": {"type": "string"}}, ["path"]),
    _fn("write_file", "Create or overwrite a file, path relative to /workspace.",
        {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    _fn("view_image", "Look at an image (PNG, JPG, GIF or WebP, max 3.75 MB), path relative to /workspace. Use it to "
        "check an image you made or one someone uploaded.", {"path": {"type": "string"}}, ["path"]),
    _fn("list_files", "List a folder, path relative to /workspace (default: the workspace itself).",
        {"path": {"type": "string"}}, []),
]

# Only with config.APPROVALS on. "never": no approval; "default": approval unless the bot auto-approves; "always": approval even then.
# A tool marked "Always allow" for this bot in this chat needs no approval at all. scm_push to a feature branch also
# needs none when the requester turned on PushAllow for the bot; a push to main or master always asks.
APPROVAL = {"run_command": "default", "write_file": "default", "read_file": "never", "list_files": "never",
            "view_image": "never", "list_chats": "never", "read_chat": "never",
            "post_chat": "never", "request_secret": "never",
            "schedule_create": "always", "schedule_list": "never", "schedule_delete": "default",
            "deliverable_set": "default", "chat_notes_append": "never", "chat_notes_set": "always", "chat_rename": "never",
            "use_skill": "never", "skill_manage": "default"}
APPROVAL.update({name: "always" for name in (
    "remote_list_projects", "remote_list_chats", "remote_read_chat", "remote_post_chat")})


def definitions(bot: db.Bot, project: db.Project, requester_id: Optional[int] = None) -> list[dict]:
    """requester_id: who acts in the turn; the project's MCP servers (mcp_client.py) that they may use come last."""
    from . import mcp_client
    from .browser import BROWSER_DEFINITIONS
    from .chat_tools import CHAT_DEFINITIONS
    from .scm.tools import scm_definitions
    from .skills import SKILL_DEFINITIONS
    from . import federation
    return (BASE_TOOLS + BROWSER_DEFINITIONS + CHAT_DEFINITIONS + SKILL_DEFINITIONS + federation.definitions() + scm_definitions(bot, project)
            + mcp_client.definitions(project.id, requester_id))


def approval_policy(name: str, args: dict, project_id: Optional[int] = None) -> str:
    from .browser import approval_policy as browser_policy
    from .mcp_client import approval_policy as mcp_policy
    from .scm.tools import scm_approval_policy
    return (APPROVAL.get(name) or browser_policy(name, args) or mcp_policy(name, project_id)
            or scm_approval_policy(name, args))


def needs_approval(session, bot: db.Bot, chat_id: int, name: str, args: dict, requester_id: int,
                   voice: bool = False) -> bool:
    from sqlmodel import select
    from .scm.tools import protected_push
    from .federation import NAMES
    if name in NAMES:
        return True
    if not config.APPROVALS or voice:
        return False  # approvals are off, or the turn was started by speech (voice.py): every action is allowed
    policy = approval_policy(name, args, bot.project_id)
    if policy == "never":
        return False
    if protected_push(name, args):
        return True  # main and master: every push asks
    if name == "scm_push" and session.exec(select(db.PushAllow).where(
            db.PushAllow.bot_id == bot.id, db.PushAllow.user_id == requester_id)).first():
        return False
    q = select(db.AlwaysAllow).where(db.AlwaysAllow.bot_id == bot.id, db.AlwaysAllow.chat_id == chat_id,
                                     db.AlwaysAllow.tool == name)
    if policy == "always":
        q = q.where(db.AlwaysAllow.user_id == requester_id)
    always = session.exec(q).first()
    if always:
        return False
    return policy == "always" or not bot.auto_approve


def can_always_allow(name: str, args: dict) -> bool:
    """Whether the approval card offers "Always allow"; not for a push to a protected branch."""
    from .scm.tools import protected_push
    from .federation import NAMES
    return name not in NAMES and not protected_push(name, args)


def git_identity(user: db.User) -> dict[str, str]:
    name = user.name or user.email
    return {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": user.email,
            "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": user.email}


async def execute(ctx: TurnContext, name: str, args: dict) -> str | ToolImage:
    """Runs a tool in a span; the outcome (not the arguments or output) goes to telemetry."""
    async with telemetry.tool_span(name) as record:
        result = await _execute(ctx, name, args)
        if isinstance(result, str) and result.startswith(("fout:", "onbekende tool:")):
            record["outcome"] = "error"
        return result


async def _execute(ctx: TurnContext, name: str, args: dict) -> str | ToolImage:
    pid = ctx.project.id
    try:
        from . import federation
        if name in federation.NAMES:
            return await federation.execute(ctx, name, args)
        if name == "run_command":
            timeout = max(1, min(int(args.get("timeout") or 60), 600))
            r = await ctx.sandbox.exec_in_session(pid, ctx.bot.id, args["command"], git_identity(ctx.requester),
                                                  timeout, ctx.chat.id)
            if r.timed_out:
                return f"(gestopt na {timeout} s)\n{r.output}"
            return f"exit {r.exit_code}\n{r.output}"
        if name == "read_file":
            data = await ctx.sandbox.read_file(pid, args["path"])
            text = data.decode("utf-8", "replace")
            return text if len(text) <= READ_LIMIT else text[:READ_LIMIT] + f"\n... ({len(text)} tekens, ingekort)"
        if name == "view_image":
            path = workspace_path(args["path"])
            media_type = mimetypes.guess_type(path)[0]
            if media_type not in IMAGE_TYPES:
                return f"fout: {path} is geen PNG, JPG, GIF of WebP"
            data = await ctx.sandbox.read_file(pid, path)
            if len(data) > IMAGE_LIMIT:
                return f"fout: {path} is {len(data)} bytes, het maximum is {IMAGE_LIMIT}"
            return ToolImage(path, media_type, data)
        if name == "write_file":
            content = args.get("content", "")
            await ctx.sandbox.write_file(pid, args["path"], content.encode())
            return f"{len(content.encode())} bytes geschreven naar {args['path']}"
        if name == "list_files":
            entries = await ctx.sandbox.list_files(pid, args.get("path") or ".")
            return json.dumps([{"path": e.path, "size": e.size, "dir": e.is_dir} for e in entries]) or "[]"
        if name.startswith("mcp__"):
            from . import mcp_client
            return await mcp_client.execute(ctx, name, args)
        from .browser import execute_browser
        result = await execute_browser(ctx, name, args)
        if result is not None:
            return result
        from .skills import execute_skill
        result = await execute_skill(ctx, name, args)
        if result is not None:
            return result
        from .chat_tools import execute_chat
        result = execute_chat(ctx, name, args)
        if result is not None:
            if name == "deliverable_set":
                from . import deliverables
                from sqlmodel import Session
                with Session(db.get_engine()) as session:
                    for d in deliverables.list_(session, ctx.chat.id):
                        if d.kind == "file" and not d.sha256:  # what is there now is nobody's change
                            await deliverables.observe(session, d, None, baseline=True)
            return result
        from .scm.tools import execute_scm
        result = await execute_scm(ctx, name, args)
        if result is not None:
            return result
        return f"onbekende tool: {name}"
    except (ValueError, FileNotFoundError, KeyError) as e:
        return f"fout: {e}"
