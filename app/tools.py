"""What a bot can do, and which of it needs the requester's approval."""
import json
from dataclasses import dataclass

from . import db
from .sandbox import Sandbox

READ_LIMIT = 20_000


@dataclass
class TurnContext:
    turn: db.Turn
    bot: db.Bot
    chat: db.Chat
    project: db.Project
    requester: db.User
    sandbox: Sandbox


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
    _fn("list_files", "List a folder, path relative to /workspace (default: the workspace itself).",
        {"path": {"type": "string"}}, []),
]

# "never": no approval; "default": approval unless the bot auto-approves; "always": approval even then.
# A tool marked "Always allow" for this bot in this chat needs no approval at all.
APPROVAL = {"run_command": "default", "write_file": "default", "read_file": "never", "list_files": "never"}


def definitions(bot: db.Bot, project: db.Project) -> list[dict]:
    from .scm.tools import scm_definitions
    return BASE_TOOLS + scm_definitions(bot, project)


def approval_policy(name: str, args: dict) -> str:
    from .scm.tools import scm_approval_policy
    return APPROVAL.get(name) or scm_approval_policy(name, args)


def needs_approval(session, bot: db.Bot, chat_id: int, name: str, args: dict, requester_id: int) -> bool:
    from sqlmodel import select
    policy = approval_policy(name, args)
    if policy == "never":
        return False
    q = select(db.AlwaysAllow).where(db.AlwaysAllow.bot_id == bot.id, db.AlwaysAllow.chat_id == chat_id,
                                     db.AlwaysAllow.tool == name)
    if policy == "always":
        q = q.where(db.AlwaysAllow.user_id == requester_id)
    always = session.exec(q).first()
    if always:
        return False
    return policy == "always" or not bot.auto_approve


def git_identity(user: db.User) -> dict[str, str]:
    name = user.name or user.email
    return {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": user.email,
            "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": user.email}


async def execute(ctx: TurnContext, name: str, args: dict) -> str:
    pid = ctx.project.id
    try:
        if name == "run_command":
            timeout = max(1, min(int(args.get("timeout") or 60), 600))
            r = await ctx.sandbox.exec_in_session(pid, ctx.bot.id, args["command"], git_identity(ctx.requester),
                                                  timeout)
            if r.timed_out:
                return f"(gestopt na {timeout} s)\n{r.output}"
            return f"exit {r.exit_code}\n{r.output}"
        if name == "read_file":
            data = await ctx.sandbox.read_file(pid, args["path"])
            text = data.decode("utf-8", "replace")
            return text if len(text) <= READ_LIMIT else text[:READ_LIMIT] + f"\n... ({len(text)} tekens, ingekort)"
        if name == "write_file":
            content = args.get("content", "")
            await ctx.sandbox.write_file(pid, args["path"], content.encode())
            return f"{len(content.encode())} bytes geschreven naar {args['path']}"
        if name == "list_files":
            entries = await ctx.sandbox.list_files(pid, args.get("path") or ".")
            return json.dumps([{"path": e.path, "size": e.size, "dir": e.is_dir} for e in entries]) or "[]"
        from .scm.tools import execute_scm
        result = await execute_scm(ctx, name, args)
        if result is not None:
            return result
        return f"onbekende tool: {name}"
    except (ValueError, FileNotFoundError, KeyError) as e:
        return f"fout: {e}"
