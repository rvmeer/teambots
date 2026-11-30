"""The GitHub Copilot CLI as the engine of personal bots (besluit 033, workitem 333501).

A personal bot runs on its owner's own Copilot licence, so it runs in the owner's own computer for the project
(sandbox `run_personal`): same image and workspace, but the owner's Copilot login lives only there, in a volume per
person (`/home/bot/.copilot`), never in the shared project computer or in TeamBots. One login per GitHub host:
`COPILOT_HOME=/home/bot/.copilot/<host>`, with `GH_HOST` for GitHub Enterprise Cloud with data residency (ghe.com).

The owner logs in with the CLI's own device login (`copilot login --device-code`), started from the app: TeamBots
shows the code, the person enters it at <host>/login/device. No app registration of our own is needed (Ralf, 30-11).

Models: `copilot:<model>` (github.com) or `copilot:<host>/<model>` (e.g. copilot:ictgroup.ghe.com/gpt-5). A personal
coding bot runs the CLI like Claude Code (coding.py); a personal chat bot on a ghe.com host does too, with the same
loop, because GitHub Models does not run there.

Approvals: a `preToolUse` hook asks the bridge (`/copilot/permission`), which shows the usual approval card. A hook
that times out lets the call run, so its timeout is longer than any approval wait; a hook that fails denies.
"""
import os
import re
import shlex

PREFIX = "copilot:"
HOME = "/home/bot/.copilot"  # the person's login volume in their own computer; TB_COPILOT_HOME replaces it (tests)
DEFAULT_HOST = "github.com"
LOGIN_TIMEOUT = 600  # seconds a device code stays usable at GitHub (15 min); our login process waits this long
_HOST = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")
_MODEL = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")

# A choice from the models Copilot CLI 1.0.117 offers (`copilot help config`, model); update together with the pin in
# sandbox/Dockerfile. Which ones a person may use depends on their plan; "auto" lets Copilot choose.
MODELS = ["auto", "claude-opus-5.5", "claude-sonnet-5.5", "claude-fable-5.2", "claude-haiku-5.5", "gpt-6.2-sol",
          "gpt-5.3-codex", "gemini-4-neon"]


def enabled() -> bool:
    """TB_COPILOT_CLI=1: personal bots may use the Copilot CLI (the project image must have `copilot`)."""
    return os.environ.get("TB_COPILOT_CLI") == "1"


def hosts() -> list[str]:
    """github.com and the GHE hosts of TB_GITHUB_HOSTS (github_auth.hosts)."""
    from . import github_auth
    return list(github_auth.hosts())


def models() -> list[str]:
    """The Copilot models a personal bot can choose, per configured host; [] when off."""
    return [name(h, m) for h in hosts() for m in MODELS] if enabled() else []


def parse(model: str) -> tuple[str, str]:
    """copilot:gpt-5 -> (github.com, gpt-5); copilot:ictgroup.ghe.com/gpt-5 -> (ictgroup.ghe.com, gpt-5)."""
    rest = model[len(PREFIX):]
    host, _, name = rest.rpartition("/")
    return (host or DEFAULT_HOST), name


def valid(model: str, hosts: list[str]) -> bool:
    if not model.startswith(PREFIX):
        return False
    host, name = parse(model)
    return host in hosts and bool(_MODEL.match(name))


def name(host: str, model: str) -> str:
    return PREFIX + (model if host == DEFAULT_HOST else f"{host}/{model}")


def home(host: str) -> str:
    if not _HOST.match(host):
        raise ValueError(f"ongeldige GitHub-host: {host}")
    return f"{os.environ.get('TB_COPILOT_HOME', HOME)}/{host}"


def env(host: str, workspace: str) -> dict[str, str]:
    e = {"COPILOT_HOME": home(host), "COPILOT_AUTO_UPDATE": "false", "NO_COLOR": "1", "TB_WORKSPACE": workspace}
    if host != DEFAULT_HOST:
        e["GH_HOST"] = host
    return e


def flags(model: str, d: str, resume: str | None) -> list[str]:
    """For `copilot -p`: JSON events, the bridge's MCP tools, every tool allowed (the hook asks for approval)."""
    _, m = parse(model)
    out = ["--output-format", "json", "--allow-all-tools", "--no-ask-user", "--no-auto-update",
           "--additional-mcp-config", f"@{d}/mcp.json", "--log-dir", f"{d}/logs"]
    if m != "auto":
        out += ["--model", m]
    if resume:
        out += ["--resume", resume]
    return out


def script(host: str, workspace: str, model: str, d: str, resume: str | None, extra_env: dict[str, str]) -> str:
    exports = {**env(host, workspace), **extra_env, "TB_TURN_DIR": d}
    return (f"cd {shlex.quote(workspace)}\n" + "".join(f"export {k}={shlex.quote(v)}\n" for k, v in exports.items())
            + f"mkdir -p \"$COPILOT_HOME/hooks\" && cp {d}/hooks.json \"$COPILOT_HOME/hooks/teambots.json\"\n"
            + f'exec copilot -p "$(cat {d}/prompt.txt)" ' + " ".join(shlex.quote(f) for f in flags(model, d, resume))
            + f" > {d}/out.jsonl 2> {d}/err.log\n")


def hooks(timeout_seconds: int) -> dict:
    """Installed in $COPILOT_HOME/hooks for every run; it acts only inside a TeamBots run (TB_TURN_DIR set)."""
    return {"version": 1, "hooks": {"preToolUse": [
        {"type": "command", "bash": 'test -n "$TB_TURN_DIR" && python3 "$TB_TURN_DIR/permission.py" || true',
         "timeoutSec": timeout_seconds}]}}


# The preToolUse hook: refuses long waits in shell commands (like Claude's NO_WAIT_HOOK), then asks the bridge,
# which applies the approval rules and shows the card. Reads the event on stdin; prints the decision.
PERMISSION_HOOK = r"""import json, os, re, sys, urllib.request
d = os.environ["TB_TURN_DIR"]
LIMIT = int(open(os.path.join(d, "max_wait")).read())
UNIT = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
def answer(decision, reason=""):
    print(json.dumps({"permissionDecision": decision, "permissionDecisionReason": reason}))
    sys.exit(0)
try:
    event = json.load(sys.stdin)
except ValueError:
    answer("deny", "TeamBots kon de aanvraag niet lezen")
args = event.get("toolArgs")
if isinstance(args, str):
    try:
        args = json.loads(args)
    except ValueError:
        args = {"value": args}
args = args if isinstance(args, dict) else {}
cmd = str(args.get("command") or "")
waits = [float(n) * UNIT[u] for n, u in re.findall(r"\bsleep\s+(\d+(?:\.\d+)?)([smhd]?)\b", cmd)]
if max(waits, default=0) > LIMIT or re.search(r"\btail\s+-[fF]\s+/dev/null", cmd):
    answer("deny", f"Do not wait longer than {LIMIT} seconds for builds, pipelines, deployments or PR autocomplete. "
           "Report the state in your answer and end your turn; TeamBots wakes you in this chat when your PR is "
           "merged or its build fails.")
body = json.dumps({"tool_name": str(event.get("toolName") or ""), "input": args,
                   "mcp_server": str(event.get("mcpServerName") or "")}).encode()
token = json.load(open(os.path.join(d, "mcp.json")))["mcpServers"]["teambots"]["headers"]["Authorization"]
url = open(os.path.join(d, "bridge_url")).read().strip() + "/copilot/permission"
req = urllib.request.Request(url, data=body, headers={"Authorization": token, "Content-Type": "application/json"})
try:
    out = json.load(urllib.request.urlopen(req, timeout=None))
except Exception as e:
    answer("deny", f"TeamBots gaf geen goedkeuring ({e})")
answer(out.get("decision", "deny"), out.get("reason", ""))
"""


class Events:
    """Turns the CLI's JSONL events into what coding.run shows: steps, notes, thinking, the final answer.
    The callbacks get (tool_use id, name, args), (tool_use id, output, is_error), (text), () and (text)."""

    def __init__(self, on_tool, on_result, on_text, on_thinking):
        self.on_tool, self.on_result, self.on_text, self.on_thinking = on_tool, on_result, on_text, on_thinking
        self.session_id: str | None = None
        self.answer: str | None = None   # the last top-level assistant text
        self.final: str | None = None    # set once the run ended (result event)
        self.error: str = ""
        self.usage: dict = {}

    def handle(self, event: dict) -> None:
        kind, data = event.get("type"), event.get("data") or {}
        if kind == "session.start":
            self.session_id = data.get("sessionId") or self.session_id
        elif kind == "assistant.reasoning" or kind == "assistant.turn_start":
            self.on_thinking()
        elif kind == "assistant.message" and not data.get("parentToolCallId"):
            text = (data.get("content") or "").strip()
            if text:
                self.answer = text
                self.on_text(text)
        elif kind == "tool.execution_start":
            args = data.get("arguments")
            self.on_tool(str(data.get("toolCallId") or ""), str(data.get("toolName") or data.get("mcpToolName") or "tool"),
                         args if isinstance(args, dict) else {"value": args} if args is not None else {})
        elif kind == "tool.execution_complete":
            result = data.get("result") or {}
            error = data.get("error") or {}
            out = result.get("content") if isinstance(result, dict) else ""
            if not data.get("success", True):
                out = (out or "") + (("\n" if out else "") + str(error.get("message") or "") if error else "")
            self.on_result(str(data.get("toolCallId") or ""), str(out or ""), not data.get("success", True))
        elif kind == "session.error":
            self.error = str(data.get("message") or data.get("errorType") or "fout")
        elif kind == "result":
            self.session_id = event.get("sessionId") or self.session_id
            self.usage = event.get("usage") or {}
            failed = event.get("exitCode") not in (0, None)
            if self.answer and not failed:
                self.final = self.answer
            else:
                self.final = "Copilot stopte met een fout." + (f" {self.error}" if self.error else "")


# Device login in the person's own computer: runs `copilot login --device-code` in the background and writes its
# output to a file the app reads for the code. argv: host home, GH_HOST value ("" for github.com), state dir.
# The computer has no system keychain, so after the code is entered the CLI asks "Store token in plaintext config
# file? (y/N)" and only reads the answer from a terminal: the login runs in a pseudo-terminal with "y" already typed.
# The token then lands in $COPILOT_HOME/config.json, in the person's own login volume (besluit 033).
LOGIN_SCRIPT = r"""set -u
home=$1; host=$2; st=$3
mkdir -p "$home" "$st" && chmod 700 "$st"
[ -s "$st/pid" ] && kill -0 "$(cat "$st/pid")" 2>/dev/null && exit 0
rm -f "$st/out" "$st/exit"
printf 'y\n' > "$st/answer"
python3 -c 'import subprocess, sys; print(subprocess.Popen(["sh", "-c", sys.argv[1]], start_new_session=True,
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).pid)' \
  "env -u GH_TOKEN -u GITHUB_TOKEN -u COPILOT_GITHUB_TOKEN COPILOT_HOME='$home' ${host:+GH_HOST='$host'} \
   COPILOT_AUTO_UPDATE=false timeout __TIMEOUT__ python3 -c 'import os, pty, sys; \
   sys.exit(os.waitstatus_to_exitcode(pty.spawn(sys.argv[1:])))' copilot login --device-code > '$st/out' 2>&1 \
   < '$st/answer'; \
   rc=\$?; [ \$rc = 0 ] && touch '$home/.teambots-linked'; echo \$rc > '$st/exit'" > "$st/pid"
""".replace("__TIMEOUT__", str(LOGIN_TIMEOUT))

_TERMINAL = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\r")
_CODE = re.compile(r"(https://\S+/login/device)\S*.*?\b([A-Z0-9]{4}-[A-Z0-9]{4})\b", re.S)


def login_state(out: str, exit_code: str | None, logged_in: bool) -> dict:
    """What the app shows: logged in, waiting for the code to be entered (with url and code), or failed."""
    out = _TERMINAL.sub("", out or "")  # the login runs in a pseudo-terminal: drop its escape codes and \r
    if logged_in:
        return {"state": "linked"}
    found = _CODE.search(out or "")
    if exit_code is None and found:
        return {"state": "waiting", "url": found.group(1), "code": found.group(2)}
    if exit_code is None:
        return {"state": "starting"}
    return {"state": "failed" if exit_code not in ("", "0") else "linked", "detail": (out or "").strip()[-300:]}


# Logged in: the login process ended well and left this marker (the CLI itself keeps the token in $COPILOT_HOME).
# A run that fails on authentication removes it (coding.run), so the person sees "log in again".
MARKER = ".teambots-linked"
