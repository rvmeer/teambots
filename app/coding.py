"""Coding bots: a turn runs Claude Code or OpenCode in the project computer instead of TeamBots' own
tool loop.

`claude -p` runs in the background in the project container and writes stream-json to
/tmp/tb-cc/<turn>/out.jsonl, which this module reads every POLL_SECONDS: tool use becomes step messages, the
result becomes the bot's reply. In-between texts, thinking, tool heartbeats and the task list (TaskCreate/TaskUpdate,
or TodoWrite in older versions) become the turn's progress for the run bar (see db.Turn.progress).
Claude Code reaches the AI Foundry and TeamBots (approvals, DevOps) only through the bridge, with a token that is
valid for this turn alone (see bridge.py).
OpenCode uses the same runner, with its config, approval plugin and event normalization in opencode.py.

Coding runs of a project share its computer, so at most `coding_limit(project)` of them run at the same time;
the rest wait for a free slot (agent.py). Each chat works in its own git worktree (sandbox/tb-worktree).
"""
import asyncio
import json
import os
import re
import shlex
import threading
import time
import fcntl
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlmodel import Session, select

from . import bridge, claude_personal, config, copilot, db, llm, opencode, people, private_instance, project_secrets, telemetry, tools, trace, usage
from .sandbox.base import cpus_for_memory

BRIDGE_URL = os.environ.get("TB_BRIDGE_URL", f"http://172.30.0.1:{bridge.PORT}")
RUN_ROOT = "/tmp/tb-cc"
POLL_SECONDS = 1.0
MAX_MINUTES = 90
OPENCODE_IDLE_SECONDS = 10 * 60
OUTPUT_LIMIT = 4000  # characters of a tool result kept on its step message
NOTE_LIMIT = 500  # characters of an in-between text shown in the run bar
THINKING = "denkt na…"
FIRST_TURN_MESSAGES = 20  # chat context for the first turn in a chat
MAX_PARALLEL_CHOICES = range(1, 7)  # what a project owner may set
GB_PER_RUN, BASE_GB = 1.5, 1  # a Claude Code run with its builds and tests, and the computer itself
OOM_EXIT = 137  # killed (SIGKILL), in the project computer nearly always by the memory limit


def coding_advice(memory_gb: int, cpus: int | None = None) -> int:
    """Coding runs that fit in a project computer: 2 GB -> 1, 4 GB -> 2, 8 GB -> 4."""
    cpus = cpus_for_memory(memory_gb) if cpus is None else cpus
    return max(1, min(int((memory_gb - BASE_GB) // GB_PER_RUN), cpus))


def coding_limit(project: db.Project) -> int:
    if private_instance.enabled():
        return 1
    return project.max_parallel_coding or coding_advice(project.memory_gb)


def coding_out(project: db.Project) -> dict:
    return {"max_parallel": project.max_parallel_coding, "advised": coding_advice(project.memory_gb),
            "limit": coding_limit(project), "memory_gb": project.memory_gb, "cpus": cpus_for_memory(project.memory_gb)}


# Slots: which turns of a project run a coding agent now, and which wait for one. A plain lock and polling
# instead of asyncio primitives: the limit is read from the database on every try, so a raised limit lets
# waiting turns start right away, and turns started from different event loops share the same count.
_slot_lock = threading.Lock()
_busy: dict[int, set[int]] = defaultdict(set)     # project id -> turn ids holding a slot
_waiting: dict[int, set[int]] = defaultdict(set)  # project id -> turn ids waiting for one, oldest first
_private_fds: dict[tuple[int, int], int] = {}


def try_slot(project_id: int, turn_id: int, limit: int) -> bool:
    """Takes a slot when one is free and no older turn of the project is waiting for it."""
    with _slot_lock:
        if private_instance.enabled():
            key = (project_id, turn_id)
            if key in _private_fds:
                return True
            older = any(t < turn_id for waiting in _waiting.values() for t in waiting)
            if any(_busy.values()) or private_instance.deleted():
                _waiting[project_id].add(turn_id)
                return False
            fd = os.open(os.path.join(config.DATA_DIR, ".private-coding.lock"),
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    _waiting[project_id].add(turn_id)
                    return False
                # A coding process survives an app restart. Keep its persisted
                # reservation until that turn resumes or reaches a terminal state.
                previous = os.read(fd, 128).decode("ascii", errors="ignore").split()
                prior_live = False
                if len(previous) == 2 and all(value.isdigit() for value in previous):
                    prior = tuple(map(int, previous))
                    if prior != key:
                        with Session(db.get_engine()) as session:
                            turn = session.get(db.Turn, prior[1])
                            prior_live = turn is not None and turn.status in db.LIVE_TURN
                    else:
                        older = False
                if prior_live or older:
                    _waiting[project_id].add(turn_id)
                    return False
                os.ftruncate(fd, 0)
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, f"{project_id} {turn_id}".encode())
                os.fsync(fd)
                _private_fds[key], fd = fd, -1
            finally:
                if fd != -1:
                    os.close(fd)
            _waiting[project_id].discard(turn_id)
            _busy[project_id].add(turn_id)
            return True
        older = [t for t in _waiting[project_id] if t < turn_id]
        if len(_busy[project_id]) >= limit or older:
            _waiting[project_id].add(turn_id)
            return False
        _waiting[project_id].discard(turn_id)
        _busy[project_id].add(turn_id)
        return True


def busy(project_id: int) -> int:
    with _slot_lock:
        return len(_busy[project_id])


def release_slot(project_id: int, turn_id: int) -> None:
    with _slot_lock:
        fd = _private_fds.pop((project_id, turn_id), None)
        if fd is not None:
            try:
                from . import agent
                keep = False
                if agent.shutting_down():
                    with Session(db.get_engine()) as session:
                        turn = session.get(db.Turn, turn_id)
                        keep = turn is not None and turn.status in db.LIVE_TURN
                if not keep:
                    os.ftruncate(fd, 0)
            finally:
                os.close(fd)
        _busy[project_id].discard(turn_id)
        _waiting[project_id].discard(turn_id)


def reset_slots() -> None:
    with _slot_lock:
        for fd in _private_fds.values():
            os.ftruncate(fd, 0)
            os.close(fd)
        _private_fds.clear()
        _busy.clear()
        _waiting.clear()

CODING_RULES = """You are {name}, a coding bot in the project "{project}" of TeamBots, working in the project's \
shared computer (folder {workspace}). People and bots talk in shared project chats that every project member can \
see. You were addressed by {requester} with @{handle}; your final answer is posted in the chat.
- Reply in the language of the person who addressed you. Keep the final answer short: what you did and where.
- Other bots of this project use the same computer and files, and you may run in several chats at once.
- Work in a git worktree of this chat: `cd "$(tb-worktree <repo> <branch>)"`, never directly in \
{workspace}/repos/<repo>. For new work, name the branch after what it does, e.g. bot/{handle}/fix-login-timeout \
(short, lowercase, hyphens); without a branch it falls back to the meaningless bot/{handle}/chat-<id>. An existing \
branch is checked out. The worktree is {workspace}/work/chat-<id>/<repo>; commits there are in repos/<repo> too, \
so scm_push works as usual.
- When you lack information or need a decision, ask the person whose role fits with their @handle in your final \
answer and stop there; their next message in the chat comes back to you.
- Azure DevOps works through the teambots MCP tools (scm_*), never with git credentials of your own.
- Secrets the team set under Instellingen > Geheimen (API keys, passwords) are in {workspace}/.secrets/<name>.env. \
Load them in your script (`set -a; . <file>; set +a`, or dotenv) and never print, copy or commit them. Missing a \
key? Ask for it with request_secret (a card where a member types it), never in the chat.
- Other chats of this project: list them with the teambots MCP tool list_chats, read one with read_chat and place a \
message in one with post_chat. Naming another bot with @handle in your final answer or a posted message starts \
that bot for the same person; only do that when you want it to act.
- Check your own work with the teambots MCP tools browser_screenshot (a URL, also localhost) and drawio_render \
(.drawio to PNG); operate a site with browser_open / browser_click / browser_type. The browser's logins are \
shared with the whole project. The tool screen turns on a screen project members can watch and use in the app; \
turn it on only when someone has to log in or watch, and off afterwards.
- The team follows your work live: for multi-step work, keep a task list with TaskCreate/TaskUpdate (or TodoWrite) \
and write a short line of text when you move to the next part.
- Never wait for builds, pipelines, deployments or PR autocomplete (no sleep or polling loops longer than \
{max_wait} seconds, also not in the background): the people see a bot that hangs. Once a PR has autocomplete on, \
say so in your answer and end your turn. TeamBots follows every pull request you create or change with scm_api: \
when it is merged or its build fails, a message with your @handle wakes you in this chat."""

# Longest wait (seconds) a coding bot may put in one shell command; see NO_WAIT_HOOK.
MAX_WAIT_SECONDS = 30

# A PreToolUse hook (passed with --settings) that refuses shell commands that wait for something for long:
# `sleep N` above MAX_WAIT_SECONDS (also in the background) and `tail -f /dev/null`. The bot sees the reason.
NO_WAIT_HOOK = r"""import json, re, sys
LIMIT = int(sys.argv[1])
UNIT = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
try:
    data = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
cmd = str((data.get("tool_input") or {}).get("command") or "")
waits = [float(n) * UNIT[u] for n, u in re.findall(r"\bsleep\s+(\d+(?:\.\d+)?)([smhd]?)\b", cmd)]
if max(waits, default=0) > LIMIT or re.search(r"\btail\s+-[fF]\s+/dev/null", cmd):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": f"Do not wait longer than {LIMIT} seconds for builds, pipelines, deployments or "
        "PR autocomplete. Report the state in your answer and end your turn; TeamBots wakes you in this chat when "
        "your PR is merged or its build fails."}}))
"""


def _system(session: Session, ctx: tools.TurnContext, workspace: str, skills_section: str = "") -> str:
    members = people.team(session, ctx.project.id)
    owner = ctx.task_owner or ctx.requester
    handle = next((m.handle for u, m in members if u.id == owner.id), "")
    who = (owner.name or owner.email) + (f" (@{handle})" if handle else "")
    parts = [CODING_RULES.format(name=ctx.bot.name, project=ctx.project.name, workspace=workspace, requester=who,
                                 handle=ctx.bot.handle, max_wait=MAX_WAIT_SECONDS),
             "## Team (people in this project)\n" + "\n".join(
                 f"- {u.name or u.email} (@{m.handle})" + (f": {m.description}" if m.description else "")
                 for u, m in members)]
    if ctx.bot.engine == "copilot":
        parts.insert(1, copilot.TOOLS_NOTE)
    if ctx.task_owner is not None:
        parts.append(people.continuation_note(members, ctx.requester, ctx.task_owner))
    if ctx.bot.instructions.strip():
        parts.append("## Your instructions\n" + ctx.bot.instructions.strip())
    if ctx.project.agents_md.strip():
        parts.append("## Project instructions (AGENTS.md)\n" + ctx.project.agents_md.strip())
    if skills_section:
        parts.append(skills_section.replace("use_skill", "the teambots MCP tool use_skill")
                     .replace("with skill_manage", "with the teambots MCP tool skill_manage"))
    from . import workitems
    items = workitems.prompt(session, ctx.bot, ctx.project, ctx.chat.id)
    if items:
        parts.append(items)
    from . import chat_notes, deliverables
    chat = session.get(db.Chat, ctx.chat.id)
    if chat is not None:
        parts.append(chat_notes.prompt(chat))
    parts.append(deliverables.prompt(session, ctx.chat.id))
    now = datetime.now(ZoneInfo(config.TIMEZONE))
    parts.append(f"Current date and time: {now:%A %d %B %Y %H:%M} ({config.TIMEZONE}).")
    return "\n\n".join(parts)


def _via(m) -> str:
    from .agent import via_label
    return via_label(m)


def _prompt(session: Session, ctx: tools.TurnContext, fresh: bool = False) -> str:
    """The chat since this bot's previous turn here, newest last. A fresh Claude Code session (first turn, or the
    old one is gone) gets the last messages instead, including the bot's own replies."""
    prev = session.exec(select(db.Turn).where(db.Turn.bot_id == ctx.bot.id, db.Turn.chat_id == ctx.chat.id,
                                              db.Turn.id < ctx.turn.id).order_by(db.Turn.id.desc())).first()
    q = select(db.Message).where(db.Message.chat_id == ctx.chat.id, db.Message.kind == "text",
                                 db.Message.id <= ctx.turn.trigger_message_id)
    if prev and prev.trigger_message_id and not fresh:
        q = q.where(db.Message.id > prev.trigger_message_id)
    rows = list(reversed(session.exec(q.order_by(db.Message.id.desc()).limit(FIRST_TURN_MESSAGES)).all()))
    lines = []
    for m in rows:
        if m.author_bot_id == ctx.bot.id:
            if fresh:
                lines.append(f"jij (eerder): {m.content}")
            continue
        if m.author_bot_id:
            other = session.get(db.Bot, m.author_bot_id)
            lines.append(f"{other.name if other else 'bot'} (bot): {m.content}")
        else:
            user = session.get(db.User, m.author_user_id)
            lines.append(f"{(user.name or user.email) if user else '?'}{_via(m)}: {m.content}")
    return "Chat:\n" + "\n\n".join(lines)


# Removes the chat's worktrees (tb-worktree) when the chat is deleted. `git worktree remove` without --force
# keeps a worktree with uncommitted changes; the branches stay. argv: workspace, chat id.
REMOVE_WORKTREES = r"""d="$1/work/chat-$2"
[ -d "$d" ] || exit 0
for w in "$d"/*/; do
  w=${w%/}
  common=$(git -C "$w" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || continue
  git --git-dir="$common" worktree remove "$w" || echo "bewaard: $w"
done
rmdir "$d" 2>/dev/null || true
"""


async def remove_worktrees(sandbox, project_id: int, chat_id: int) -> None:
    workspace = sandbox.workspace(project_id) if hasattr(sandbox, "workspace") else "/workspace"
    await sandbox.run(project_id, ["sh", "-c", REMOVE_WORKTREES, "tb-clean", workspace, str(int(chat_id))], None, {},
                      60)


def _oom_text(project: db.Project) -> str:
    c = coding_out(project)
    return (f"Claude Code is gestopt door geheugentekort (exit {OOM_EXIT}). De projectcomputer heeft {c['memory_gb']} GB "
            f"en draait tot {c['limit']} coding-runs tegelijk (advies: {c['advised']}). Zet bij Instellingen minder "
            "runs tegelijk of vraag een admin om meer geheugen.")


# Ends every process in a session (pkill -s is not on every platform); python3 is in the sandbox image.
KILL_SESSION = """import os, subprocess, sys
sid = int(sys.argv[1])
for pid in map(int, subprocess.run(["ps", "-A", "-o", "pid="], capture_output=True, text=True).stdout.split()):
    try:
        if pid != os.getpid() and os.getsid(pid) == sid:
            os.kill(pid, 9)
    except OSError:
        pass
"""


def _when(seconds_ago: float = 0) -> str:
    return datetime.fromtimestamp(time.time() - seconds_ago, ZoneInfo("UTC")).isoformat()


class Progress:
    """The turn's progress, built from Claude Code's stream-json events."""

    def __init__(self, started: str | None = None):
        self.data = {"started": started or _when(), "steps": 0, "activity": "start Claude Code…", "since": _when()}
        self.changed = False
        self.tasks: dict[str, dict] = {}         # task id -> {"text", "status"} (TaskCreate/TaskUpdate)
        self.creating: dict[str, dict] = {}      # tool_use id of a TaskCreate -> its task, until the result names its id

    def set(self, **changes) -> None:
        if any(self.data.get(k) != v for k, v in changes.items()):
            self.data.update(changes)
            self.changed = True

    def _todos(self) -> None:
        self.set(todos=[{"text": t["text"], "status": t["status"]} for t in self.tasks.values()
                        if t["status"] != "deleted"])

    def thinking(self) -> None:
        if self.data.get("activity") != THINKING:
            self.set(activity=THINKING, tool=None, since=_when())

    def note(self, text: str) -> None:
        self.set(note=text.strip()[:NOTE_LIMIT])

    def tool_use(self, block_id: str, name: str, args: dict) -> None:
        self.set(activity=f"{name}: {tools.summary(args, 200)}", tool=name, since=_when(), steps=self.data["steps"] + 1)
        if name == "TodoWrite" and isinstance(args.get("todos"), list):
            self.tasks = {str(i): {"text": str(t.get("content", "")), "status": t.get("status", "pending")}
                          for i, t in enumerate(args["todos"]) if isinstance(t, dict)}
            self._todos()
        elif name == "TaskCreate":
            self.creating[block_id] = {"text": str(args.get("subject") or args.get("description") or "")[:120],
                                       "status": "pending"}
        elif name == "TaskUpdate" and str(args.get("taskId")) in self.tasks:
            task = self.tasks[str(args["taskId"])]
            task["status"] = args.get("status") or task["status"]
            task["text"] = str(args.get("subject") or task["text"])[:120]
            self._todos()

    def tool_result(self, tool_use_id: str, output: str) -> None:
        task = self.creating.pop(tool_use_id, None)
        found = re.search(r"#(\d+)", output) if task else None
        if found:
            self.tasks[found.group(1)] = task
            self._todos()
        self.thinking()

    def tool_progress(self, event: dict) -> None:
        """A heartbeat of a running tool: its own clock is the better one."""
        seconds = event.get("elapsed_time_seconds")
        if event.get("tool_name") == self.data.get("tool") and isinstance(seconds, (int, float)) and seconds > 0:
            self.set(since=_when(seconds))


def _record_result(model: str, event: dict) -> None:
    """Claude Code's totals for the run (its model calls go through the bridge as a stream, unread there)."""
    span = telemetry.trace.get_current_span()
    cost = event.get("total_cost_usd")
    usage.record(model, event.get("usage"), span, cost if isinstance(cost, (int, float)) else None)
    attrs = {"teambots.coding.num_turns": event.get("num_turns"), "teambots.coding.cost_usd": event.get("total_cost_usd"),
             "teambots.coding.duration_api_ms": event.get("duration_api_ms"),
             "teambots.coding.is_error": event.get("is_error")}
    span.set_attributes({k: v for k, v in attrs.items() if isinstance(v, (int, float, bool))})


async def _sh(ctx: tools.TurnContext, script: str, stdin: bytes | None = None, timeout: float = 60):
    """In the project computer; a personal bot on its owner's own login (Copilot CLI, besluit 033, or Claude, besluit
    038) works in its owner's own computer."""
    if ctx.bot.engine in db.PERSONAL_ENGINES:
        return await ctx.sandbox.run_personal(ctx.project.id, ctx.bot.owner_user_id, ["sh", "-c", script], stdin, {},
                                              timeout)
    return await ctx.sandbox.run(ctx.project.id, ["sh", "-c", script], stdin, {}, timeout)


def _copilot_setup(ctx: tools.TurnContext, d: str, workspace: str, token: str, resume: str | None) -> tuple[str, list]:
    """run.sh and the files of a Copilot run (copilot.py): the bridge's MCP tools and the approval hook."""
    host, _ = copilot.parse(ctx.bot.model)
    script = copilot.script(host, workspace, ctx.bot.model, d, resume,
                            {"TB_CHAT_ID": str(ctx.chat.id), "TB_BOT_HANDLE": ctx.bot.handle})
    mcp = {"mcpServers": {"teambots": {"type": "http", "url": f"{BRIDGE_URL}/mcp", "tools": ["*"],
                                       "headers": {"Authorization": f"Bearer {token}"}}}}
    files = [("mcp.json", json.dumps(mcp)), ("hooks.json", json.dumps(copilot.hooks(MAX_MINUTES * 60 + 120))),
             ("permission.py", copilot.PERMISSION_HOOK), ("max_wait", str(MAX_WAIT_SECONDS)),
             ("bridge_url", BRIDGE_URL), ("tb_mcp.py", copilot.MCP_CLIENT), ("run.sh", script)]
    return script, files


async def run(session: Session, ctx: tools.TurnContext, cancel: asyncio.Event) -> str:
    # Copilot normally bypasses agent.py's per-project slots. A private instance
    # shares its single slot with those runs too, without changing normal instances.
    if not private_instance.enabled():
        return await _run(session, ctx, cancel)
    key = (ctx.project.id, ctx.turn.id)
    with _slot_lock:
        acquired_by_agent = key in _private_fds
    if acquired_by_agent:
        return await _run(session, ctx, cancel)
    try:
        while not try_slot(*key, 1):
            if cancel.is_set():
                return "stopped"
            session.refresh(ctx.project)
            if ctx.project.archived_at is not None:
                return "stopped"
            await asyncio.sleep(POLL_SECONDS)
        if cancel.is_set():
            return "stopped"
        return await _run(session, ctx, cancel)
    finally:
        release_slot(*key)


async def _run(session: Session, ctx: tools.TurnContext, cancel: asyncio.Event) -> str:
    from . import agent
    from .agent import add_message, set_progress, _publish_message
    pid, bot = ctx.project.id, ctx.bot
    d = f"{RUN_ROOT}/{ctx.turn.id}"
    # After an app restart, take over a claude that kept running (or already ended) in the project computer:
    # its output is read on from where the previous app process stopped, and its bridge token is accepted again.
    reattach = bool(ctx.turn.resumes and ctx.turn.bridge_key) and (await _sh(
        ctx, f"test -s {d}/pid && test -f {d}/run.sh && (test -f {d}/exit || kill -0 $(cat {d}/pid))")).exit_code == 0
    if reattach:
        token, key = "", ctx.turn.bridge_key
        bridge.adopt(key, ctx.turn.id, cancel)
    else:
        token = bridge.issue(ctx.turn.id, cancel)
        key = bridge._key(token)
        ctx.turn.bridge_key, ctx.turn.cc_offset = key, 0
        session.add(ctx.turn)
        session.commit()
    workspace = ctx.sandbox.workspace(pid) if hasattr(ctx.sandbox, "workspace") else "/workspace"
    from .sandbox.targets import bridge_url as target_bridge_url
    bridge_url = target_bridge_url(ctx.project.compute_target, BRIDGE_URL)  # a host elsewhere reaches it otherwise
    stored = session.exec(select(db.CodingSession).where(db.CodingSession.bot_id == bot.id,
                                                         db.CodingSession.chat_id == ctx.chat.id)).first()
    is_copilot = bot.engine == "copilot"
    resume = stored.session_id if stored else None
    if is_copilot:  # the owner's own Copilot CLI, in their own computer (copilot.py)
        conf = copilot.home(copilot.parse(bot.model)[0])
        if resume and (await _sh(ctx, f"test -d {conf}/session-state/{shlex.quote(resume)}")).exit_code:
            resume = None
        files = _copilot_setup(ctx, d, workspace, token, resume)[1]
        return await _run_copilot(session, ctx, cancel, d, key, reattach, stored, resume, workspace, conf, files)
    # The owner's own Claude subscription runs in their own computer (claude_personal.py), with its sessions in their
    # own volume; a project bot's sessions are on the workspace volume, so they survive a recreated container.
    own_claude = bot.engine == "claude-personal"
    is_opencode = bot.engine == "opencode"
    label = "OpenCode" if is_opencode else "Claude Code"
    conf = (claude_personal.config_dir() if own_claude
            else f"{workspace}/.teambots/{'opencode' if is_opencode else 'claude'}")
    model = claude_personal.model_name(bot.model) if own_claude else bot.model
    if is_opencode and resume and not reattach and (await _sh(ctx, opencode.session_exists(conf, resume))).exit_code:
        resume = None
    if not is_opencode and resume and (await _sh(ctx, f"find {shlex.quote(conf)}/projects -name {shlex.quote(resume + '.jsonl')} "
                                  "2>/dev/null | grep -q .")).exit_code:
        resume = None  # Claude Code no longer has that session: start a new one with the chat as context
    flags = ["--output-format", "stream-json", "--verbose", "--model", model, "--mcp-config", f"{d}/mcp.json"]
    flags += ["--settings", f"{d}/settings.json"]
    flags += ["--dangerously-skip-permissions"] if bot.auto_approve or not config.APPROVALS or ctx.turn.voice else [
        "--permission-prompt-tool", "mcp__teambots__approve"]
    if resume:
        flags += ["--resume", resume]
    telemetry.trace.get_current_span().set_attribute("teambots.coding.resumed", bool(resume))
    foundry = {} if own_claude else {
        "CLAUDE_CODE_USE_FOUNDRY": "1", "ANTHROPIC_FOUNDRY_BASE_URL": f"{bridge_url}/anthropic",
        "ANTHROPIC_FOUNDRY_API_KEY": token, "ANTHROPIC_MODEL": bot.model, "ANTHROPIC_DEFAULT_OPUS_MODEL": bot.model,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": bot.model, "ANTHROPIC_DEFAULT_HAIKU_MODEL": bot.model}
    env = {"CLAUDE_CONFIG_DIR": conf, **foundry, "DISABLE_AUTOUPDATER": "1",
           # MCP calls wait for a person's approval: Claude Code's default would give up after about a minute
           "MCP_TOOL_TIMEOUT": str(MAX_MINUTES * 60 * 1000),
           "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT": str(MAX_MINUTES * 60 * 1000), "DISABLE_TELEMETRY": "1",
           "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "CLAUDE_CODE_ENABLE_TODO_TOOLS": "1",
           "TB_WORKSPACE": workspace, "TB_CHAT_ID": str(ctx.chat.id), "TB_BOT_HANDLE": bot.handle}
    script = (f"cd {shlex.quote(workspace)}\n" + "".join(f"export {k}={shlex.quote(v)}\n" for k, v in env.items())
              + (claude_personal.env_script() if own_claude else "")
              + f'exec claude -p "$(cat {d}/prompt.txt)" --append-system-prompt "$(cat {d}/system.txt)" '
              + " ".join(shlex.quote(f) for f in flags) + f" > {d}/out.jsonl 2> {d}/err.log\n")
    settings = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
        {"type": "command", "command": f"python3 {d}/no_wait.py {MAX_WAIT_SECONDS}", "timeout": 10}]}]}}
    mcp = {"mcpServers": {"teambots": {"type": "http", "url": f"{bridge_url}/mcp",
                                       "headers": {"Authorization": f"Bearer {token}"}}}}
    files = [("mcp.json", json.dumps(mcp)), ("settings.json", json.dumps(settings)), ("no_wait.py", NO_WAIT_HOOK)]
    events = opencode.Events() if is_opencode else None
    if is_opencode and not reattach:
        try:
            info = next((m for m in await llm.list_deployments() if m.name == bot.model), None)
            if info is None:
                raise RuntimeError(f"OpenCode-model {bot.model} is niet meer beschikbaar in AI Foundry")
            oc_config = opencode.configuration(info, bridge_url, token, d)
            script = opencode.script(workspace, d, conf, bridge_url, bot.model, resume, ctx.chat.id, bot.handle)
            files = [("opencode.json", json.dumps(oc_config)), ("permission.mjs", opencode.PERMISSION_PLUGIN)]
        except BaseException:
            bridge.drop(key)
            raise
    steps: dict[str, db.Message] = {}
    calls: dict[str, db.ToolCall] = {}  # tool_use id -> its row in the trace (trace.py)
    final, session_id, offset, buffer = None, None, 0, ""
    if reattach:
        offset = ctx.turn.cc_offset
        if events:
            previous = (await _sh(ctx, f"head -c {offset} {d}/out.jsonl 2>/dev/null")).output
            for line in previous.splitlines():
                try:
                    for event in events.handle(json.loads(line)):
                        if event.get("type") == "result":
                            final = event.get("result") or ""
                            if event.get("is_error"):
                                ctx.turn.error = final[:2000]
                except ValueError:
                    continue
            session_id = events.session_id
        for m in session.exec(select(db.Message).where(db.Message.turn_id == ctx.turn.id, db.Message.kind == "step")):
            if (m.meta or {}).get("tool_use_id"):
                steps[m.meta["tool_use_id"]] = m
        for c in session.exec(select(db.ToolCall).where(db.ToolCall.turn_id == ctx.turn.id,
                                                        db.ToolCall.status == "running")):
            if c.tool_use_id:
                calls[c.tool_use_id] = c
    progress = Progress((ctx.turn.progress or {}).get("started"))
    if is_opencode:
        progress.set(activity="start OpenCode…")
    note = None  # the latest in-between text; it becomes a step once more work follows (else it is the answer)
    no_login = False  # a personal bot whose owner has not logged in to Claude: answer that, run nothing
    try:
        if own_claude and not reattach and (await _sh(ctx, f"test -s {claude_personal.token_path()}")).exit_code:
            final = claude_personal.NO_LOGIN
            ctx.turn.error, no_login = final, True
        elif not reattach:
            await _sh(ctx, f"rm -rf {d} && mkdir -p {d} && chmod 700 {d}")
            system = _system(session, ctx, workspace, await agent.skills_prompt(session, ctx))
            if ctx.turn.resumes:  # resumed, but its claude was gone: a new run that knows what was done
                system += "\n\n" + agent.resume_note(session, ctx.turn)
            for name, data in [("prompt.txt", _prompt(session, ctx, fresh=resume is None)), ("system.txt", system),
                               *files, ("run.sh", script)]:
                await _sh(ctx, f"cat > {d}/{name}", data.encode())
            # A new session (process group), so a stop ends claude and everything it started. python3 is in the
            # sandbox image and works the same on a development machine without setsid.
            await _sh(ctx, "python3 -c 'import subprocess, sys; print(subprocess.Popen([\"sh\", \"-c\", sys.argv[1]], "
                           "start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
                           "stderr=subprocess.DEVNULL).pid)' "
                           + shlex.quote(f"sh {d}/run.sh; echo $? > {d}/exit") + f" > {d}/pid")
        deadline = time.monotonic() + MAX_MINUTES * 60
        last_event = time.monotonic()
        while not no_login:
            if cancel.is_set() or time.monotonic() > deadline:
                await _sh(ctx, f"kill -TERM -- -$(cat {d}/pid) 2>/dev/null; sleep 1; kill -KILL -- -$(cat {d}/pid) "
                               "2>/dev/null; true")
                if cancel.is_set():
                    return "stopped"
                final = f"Gestopt na {MAX_MINUTES} minuten zonder eindantwoord."
                break
            ended = await _sh(ctx, f"test -f {d}/exit && cat {d}/exit")
            done = ended.exit_code == 0
            exit_code = ended.output.strip() if done else ""
            chunk = (await _sh(ctx, f"tail -c +{offset + 1} {d}/out.jsonl 2>/dev/null")).output
            offset += len(chunk.encode("utf-8", "surrogateescape"))
            buffer += chunk
            *lines, buffer = buffer.split("\n")
            parsed = []
            for line in lines:
                try:
                    event = json.loads(claude_personal.redact(line) if own_claude else line)
                except ValueError:
                    continue
                last_event = time.monotonic()
                parsed.extend(events.handle(event) if events else [event])
            for event in parsed:
                session_id = event.get("session_id") or session_id
                kind = event.get("type")
                if kind == "tool_progress":
                    progress.tool_progress(event)
                elif kind == "system" and event.get("subtype") == "thinking_tokens":
                    progress.thinking()
                for block in (event.get("message") or {}).get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    if kind == "assistant" and block.get("type") == "text" and (block.get("text") or "").strip():
                        note = block["text"].strip()
                        progress.note(note)
                    elif kind == "assistant" and block.get("type") in ("thinking", "redacted_thinking"):
                        progress.thinking()
                    elif kind == "assistant" and block.get("type") == "tool_use":
                        if note:
                            add_message(session, pid, chat_id=ctx.chat.id, author_bot_id=bot.id, turn_id=ctx.turn.id,
                                        kind="step", content=note,
                                        meta={"note": True, "tool": "", "args": {}, "output": ""})
                            note = None
                        args = block.get("input") or {}
                        progress.tool_use(block.get("id", ""), str(block.get("name")), args)
                        steps[block.get("id", "")] = add_message(
                            session, pid, chat_id=ctx.chat.id, author_bot_id=bot.id, turn_id=ctx.turn.id, kind="step",
                            content=f"{block.get('name')}: {tools.summary(args, 200)}",
                            meta={"tool": block.get("name"), "args": args, "output": "",
                                  "tool_use_id": block.get("id", "")})
                        calls[block.get("id", "")] = trace.start_tool_call(
                            session, ctx.turn.id, pid, str(block.get("name")), args, block.get("id", ""),
                            steps[block.get("id", "")].id)
                    elif kind == "user" and block.get("type") == "tool_result":
                        out = block.get("content")
                        if isinstance(out, list):
                            out = "\n".join(p.get("text", "") for p in out if isinstance(p, dict))
                        progress.tool_result(block.get("tool_use_id", ""), str(out))
                        trace.finish_tool_call(session, calls.pop(block.get("tool_use_id", ""), None), pid,
                                               "error" if block.get("is_error") else "ok", str(out))
                        step = steps.get(block.get("tool_use_id", ""))
                        if step is not None:
                            step.meta = {**step.meta, "output": project_secrets.mask(session, pid, str(out)[:OUTPUT_LIMIT])}
                            session.add(step)
                            session.commit()
                            _publish_message(session, pid, step, "message_update")
                if event.get("type") == "result":
                    if own_claude:  # on the owner's subscription: not a cost of the project
                        telemetry.trace.get_current_span().set_attribute("gen_ai.system", "anthropic_subscription")
                    else:
                        _record_result(bot.model, event)
                    final = event.get("result") or ""
                    detail = " ".join(str(event.get(k) or "") for k in ("result", "errors", "subtype"))
                    limit = claude_personal.subscription_limit(detail) if own_claude and event.get("is_error") else None
                    if limit:
                        final, ctx.turn.error = limit, limit
                    elif event.get("is_error") and own_claude and claude_personal.auth_failed(detail):
                        await _sh(ctx, f"rm -f {claude_personal.token_path()}")
                        final = claude_personal.RELOGIN
                        ctx.turn.error = final
                    elif not final and event.get("is_error"):
                        err = (await _sh(ctx, f"tail -c 1500 {d}/err.log 2>/dev/null")).output.strip()
                        if own_claude:
                            err = claude_personal.redact(err)
                        final = ((claude_personal.subscription_limit(err) if own_claude else None)
                                 or f"{label} stopte met een fout." + (f"\n\n```\n{err}\n```" if err else ""))
                    if event.get("is_error"):
                        ctx.turn.error = final[:2000]
            read = offset - len(buffer.encode("utf-8", "surrogateescape"))  # up to the last whole line
            if read != ctx.turn.cc_offset:
                ctx.turn.cc_offset = read
                session.add(ctx.turn)
                session.commit()
            if progress.changed:  # at most once per poll, so the database stays calm
                set_progress(session, pid, ctx.turn, **progress.data)
                progress.changed = False
            if done and final is None and not chunk:
                telemetry.trace.get_current_span().set_attribute("teambots.coding.exit_code", exit_code)
                err = (await _sh(ctx, f"tail -c 1500 {d}/err.log 2>/dev/null")).output.strip()
                if own_claude:
                    err = claude_personal.redact(err)
                if own_claude and claude_personal.auth_failed(err):
                    await _sh(ctx, f"rm -f {claude_personal.token_path()}")
                    final = claude_personal.RELOGIN
                    ctx.turn.error = final
                    break
                final = ((claude_personal.subscription_limit(err) if own_claude else None)
                         or (_oom_text(ctx.project).replace("Claude Code", label) if exit_code == str(OOM_EXIT)
                             else f"{label} stopte zonder antwoord."
                             ) + (f"\n\n```\n{err}\n```" if err else ""))
                ctx.turn.error = final[:2000]
            if final is not None and (done or not chunk):
                break
            if events:
                # The hook reports tool starts before waiting for approval or running a long command.
                if events.running:
                    last_event = time.monotonic()
                elif not done and time.monotonic() - last_event >= OPENCODE_IDLE_SECONDS:
                    err = (await _sh(ctx, f"tail -c 1500 {d}/err.log 2>/dev/null")).output.strip()
                    final = (f"OpenCode is gestopt: {OPENCODE_IDLE_SECONDS:g} seconden geen events ontvangen. "
                             "De modelprovider reageert mogelijk niet of blijft opnieuw proberen."
                             + (f"\n\n```\n{err}\n```" if err else ""))
                    ctx.turn.error = final[:2000]
                    break
            await asyncio.sleep(POLL_SECONDS)
        if session_id:
            if stored is None:
                stored = db.CodingSession(bot_id=bot.id, chat_id=ctx.chat.id, session_id=session_id)
            stored.session_id, stored.updated_at = session_id, db.now()
            session.add(stored)
            session.commit()
        from .agent import _record_questions
        reply = add_message(session, pid, chat_id=ctx.chat.id, author_bot_id=bot.id, turn_id=ctx.turn.id,
                            kind="text", content=final or "")
        _record_questions(session, ctx, reply)
        from .agent import on_bot_message
        on_bot_message(session, ctx, reply)
        return "done"
    finally:
        if not agent.shutting_down():  # tools still running when claude ended or was stopped
            for c in calls.values():
                trace.finish_tool_call(session, c, pid, "stopped")
        # When the app stops (a deploy), claude is left running: the next app process takes it over.
        if not agent.shutting_down():
            bridge.drop(key)
            try:
                # Background tasks claude started may sit in their own process group, but they stay in its session:
                # end them all so they cannot pile up across turns.
                await _sh(ctx, f"test -s {d}/pid && python3 -c {shlex.quote(KILL_SESSION)} $(cat {d}/pid); "
                               f"rm -rf {d}")
            except Exception:
                pass


def _copilot_auth_failed(err: str) -> bool:
    return bool(re.search(r"Authentication failed|not logged in|/login|Copilot Requests|401", err or "", re.I))


async def _run_copilot(session: Session, ctx: tools.TurnContext, cancel: asyncio.Event, d: str, key: str,
                       reattach: bool, stored, resume: str | None, workspace: str, home: str, files: list) -> str:
    """A turn of a personal bot on the owner's Copilot CLI (copilot.py): the same background run, polling, steps and
    restart survival as Claude Code in `run`, with the CLI's own JSONL events."""
    from . import agent
    from .agent import _publish_message, _record_questions, add_message, on_bot_message, set_progress
    pid, bot = ctx.project.id, ctx.bot
    steps: dict[str, db.Message] = {}
    calls: dict[str, db.ToolCall] = {}
    state = {"note": None}
    progress = Progress((ctx.turn.progress or {}).get("started"))
    progress.set(activity="start Copilot…")

    def on_text(text: str) -> None:
        state["note"] = text
        progress.note(text)

    def on_tool(tool_id: str, name: str, args: dict) -> None:
        if state["note"]:
            add_message(session, pid, chat_id=ctx.chat.id, author_bot_id=bot.id, turn_id=ctx.turn.id, kind="step",
                        content=state["note"], meta={"note": True, "tool": "", "args": {}, "output": ""})
            state["note"] = None
        progress.tool_use(tool_id, name, args)
        steps[tool_id] = add_message(session, pid, chat_id=ctx.chat.id, author_bot_id=bot.id, turn_id=ctx.turn.id,
                                     kind="step", content=f"{name}: {tools.summary(args, 200)}",
                                     meta={"tool": name, "args": args, "output": "", "tool_use_id": tool_id})
        calls[tool_id] = trace.start_tool_call(session, ctx.turn.id, pid, name, args, tool_id, steps[tool_id].id)

    def on_result(tool_id: str, out: str, is_error: bool) -> None:
        progress.tool_result(tool_id, out)
        trace.finish_tool_call(session, calls.pop(tool_id, None), pid, "error" if is_error else "ok", out)
        step = steps.get(tool_id)
        if step is not None:
            step.meta = {**step.meta, "output": project_secrets.mask(session, pid, out[:OUTPUT_LIMIT])}
            session.add(step)
            session.commit()
            _publish_message(session, pid, step, "message_update")

    events = copilot.Events(on_tool, on_result, on_text, progress.thinking)
    final, offset, buffer = None, 0, ""
    if reattach:
        offset = ctx.turn.cc_offset
        for m in session.exec(select(db.Message).where(db.Message.turn_id == ctx.turn.id, db.Message.kind == "step")):
            if (m.meta or {}).get("tool_use_id"):
                steps[m.meta["tool_use_id"]] = m
        for c in session.exec(select(db.ToolCall).where(db.ToolCall.turn_id == ctx.turn.id,
                                                        db.ToolCall.status == "running")):
            if c.tool_use_id:
                calls[c.tool_use_id] = c
    try:
        if not reattach:
            if (await _sh(ctx, f"test -f {home}/{copilot.MARKER}")).exit_code:
                host = copilot.parse(bot.model)[0]
                final = (f"Ik draai op jouw eigen Copilot-account op {host}, maar je bent daar nog niet ingelogd in "
                         "TeamBots. Log in via Instellingen → Copilot (inloggen met een code) en spreek me daarna "
                         "opnieuw aan.")
                ctx.turn.error = final
            else:
                await _sh(ctx, f"rm -rf {d} && mkdir -p {d} && chmod 700 {d}")
                system = _system(session, ctx, workspace)
                if ctx.turn.resumes:
                    system += "\n\n" + agent.resume_note(session, ctx.turn)
                prompt = _prompt(session, ctx, fresh=resume is None)
                # The CLI has no flag for extra system instructions: they lead the prompt (and stay in a resumed
                # session's history).
                for name, data in [("prompt.txt", f"{system}\n\n---\n\n{prompt}")] + files:
                    await _sh(ctx, f"cat > {d}/{name}", data.encode())
                await _sh(ctx, "python3 -c 'import subprocess, sys; print(subprocess.Popen([\"sh\", \"-c\", sys.argv[1]], "
                               "start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
                               "stderr=subprocess.DEVNULL).pid)' "
                               + shlex.quote(f"sh {d}/run.sh; echo $? > {d}/exit") + f" > {d}/pid")
        deadline = time.monotonic() + MAX_MINUTES * 60
        while final is None:
            if cancel.is_set() or time.monotonic() > deadline:
                await _sh(ctx, f"kill -TERM -- -$(cat {d}/pid) 2>/dev/null; sleep 1; kill -KILL -- -$(cat {d}/pid) "
                               "2>/dev/null; true")
                if cancel.is_set():
                    return "stopped"
                final = f"Gestopt na {MAX_MINUTES} minuten zonder eindantwoord."
                break
            ended = await _sh(ctx, f"test -f {d}/exit && cat {d}/exit")
            done = ended.exit_code == 0
            chunk = (await _sh(ctx, f"tail -c +{offset + 1} {d}/out.jsonl 2>/dev/null")).output
            offset += len(chunk.encode("utf-8", "surrogateescape"))
            buffer += chunk
            *lines, buffer = buffer.split("\n")
            for line in lines:
                try:
                    events.handle(json.loads(line))
                except ValueError:
                    continue
            read = offset - len(buffer.encode("utf-8", "surrogateescape"))
            if read != ctx.turn.cc_offset:
                ctx.turn.cc_offset = read
                session.add(ctx.turn)
                session.commit()
            if progress.changed:
                set_progress(session, pid, ctx.turn, **progress.data)
                progress.changed = False
            if events.final is not None or (done and not chunk):
                err = (await _sh(ctx, f"tail -c 1500 {d}/err.log 2>/dev/null")).output.strip()
                if events.final is not None and events.final == events.answer:
                    final = events.final
                elif _copilot_auth_failed(err + " " + events.error):
                    await _sh(ctx, f"rm -f {home}/{copilot.MARKER}")
                    final = ("Copilot accepteert je login niet (meer). Log opnieuw in via Instellingen → Copilot en "
                             "spreek me daarna opnieuw aan.")
                else:
                    final = (events.final or "Copilot stopte zonder antwoord.") + (
                        f"\n\n```\n{err}\n```" if err else "")
                if final != events.answer:
                    ctx.turn.error = final[:2000]
                break
            await asyncio.sleep(POLL_SECONDS)
        span = telemetry.trace.get_current_span()
        span.set_attributes({"gen_ai.system": "github_copilot",
                             "teambots.copilot.premium_requests": float(events.usage.get("premiumRequests") or 0)})
        if events.session_id:
            if stored is None:
                stored = db.CodingSession(bot_id=bot.id, chat_id=ctx.chat.id, session_id=events.session_id)
            stored.session_id, stored.updated_at = events.session_id, db.now()
            session.add(stored)
            session.commit()
        reply = add_message(session, pid, chat_id=ctx.chat.id, author_bot_id=bot.id, turn_id=ctx.turn.id,
                            kind="text", content=final or "")
        _record_questions(session, ctx, reply)
        on_bot_message(session, ctx, reply)
        return "done"
    finally:
        if not agent.shutting_down():
            for c in calls.values():
                trace.finish_tool_call(session, c, pid, "stopped")
            bridge.drop(key)
            try:
                await _sh(ctx, f"test -s {d}/pid && python3 -c {shlex.quote(KILL_SESSION)} $(cat {d}/pid); rm -rf {d}")
            except Exception:
                pass
