"""The GitHub Copilot CLI as the engine of personal bots (besluit 033, workitem 333501).

A personal bot runs on its owner's own Copilot licence, so it runs in the owner's own computer for the project
(sandbox `run_personal`): same image and workspace, but the owner's Copilot login lives only there, in a volume per
person (`/home/bot/.copilot`), never in the shared project computer or in TeamBots. One login per GitHub host:
`COPILOT_HOME=/home/bot/.copilot/<host>`, with `GH_HOST` for GitHub Enterprise Cloud with data residency (ghe.com).

The owner logs in with the CLI's own device login (`copilot login --device-code`), started from the app: TeamBots
shows the code, the person enters it at <host>/login/device. No app registration of our own is needed (Ralf, 30-11).

Models: `copilot:<model>` (github.com) or `copilot:<host>/<model>` (e.g. copilot:ictgroup.ghe.com/gpt-5). Which ones
come from the person's own login: in their computer, MODELS_SCRIPT asks the Copilot API of the host for the models of
their plan (the token stays there); MODELS only until they log in. A personal
coding bot runs the CLI like Claude Code (coding.py); a personal chat bot on a ghe.com host does too, with the same
loop, because GitHub Models does not run there.

Approvals: a `preToolUse` hook asks the bridge (`/copilot/permission`), which shows the usual approval card. A hook
that times out lets the call run, so its timeout is longer than any approval wait; a hook that fails denies.
"""
import json
import os
import re
import shlex
import time
from dataclasses import dataclass

PREFIX = "copilot:"
HOME = "/home/bot/.copilot"  # the person's login volume in their own computer; TB_COPILOT_HOME replaces it (tests)
DEFAULT_HOST = "github.com"
LOGIN_TIMEOUT = 600  # seconds a device code stays usable at GitHub (15 min); our login process waits this long
_HOST = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")
_MODEL = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")

# Until the person logs in: a choice from the models Copilot CLI 1.0.117 offers (`copilot help config`, model); update
# together with the pin in sandbox/Dockerfile. After the login their own plan decides (account_models); "auto" lets
# Copilot choose.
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
    """The Copilot models a personal bot can choose without a login, per configured host; [] when off."""
    return [name(h, m) for h in hosts() for m in MODELS] if enabled() else []


# In the person's own computer: the models of their Copilot plan at a host, from the CLI's login (config.json, plain
# text, see LOGIN_SCRIPT). The Copilot API's endpoints differ per host (ghe.com has its own), /copilot_internal/user
# names them. Prints the API's model entries as JSON; exit 3 when not logged in. The token never leaves the computer.
MODELS_SCRIPT = r"""
import json, sys, urllib.request
home, host = sys.argv[1], sys.argv[2]
try:
    raw = open(home + "/config.json").read()
except OSError:
    sys.exit(3)
conf = json.loads("\n".join(l for l in raw.splitlines() if not l.lstrip().startswith("//")))
tokens = [v.get("token") for k, v in (conf.get("authTokens") or {}).items()
          if k.lower().startswith("https://" + host.lower()) and isinstance(v, dict) and v.get("token")]
if not tokens:
    sys.exit(3)
def get(url):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + tokens[0], "Accept": "application/json",
                                               "Copilot-Integration-Id": "copilot-developer-cli",
                                               "User-Agent": "teambots"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)
api = "https://api.github.com" if host == "github.com" else "https://api." + host
user = get(api + "/copilot_internal/user")
print(json.dumps(get(user["endpoints"]["api"].rstrip("/") + "/models").get("data", [])))
"""
ACCOUNT_CACHE_SECONDS = 600


@dataclass
class ModelGroups:
    standard: list[str]
    extra: list[str]


_account_cache: dict[tuple[int, str], tuple[float, ModelGroups]] = {}


def pick(data: list) -> ModelGroups:
    """Allowed chat models: Copilot's own picker ("auto" first), and those it does not offer in its picker."""
    out = ModelGroups(["auto"], [])
    for m in data if isinstance(data, list) else []:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not _MODEL.fullmatch(m["id"]):
            continue
        state = (m.get("policy") or {}).get("state")
        if (m.get("capabilities") or {}).get("type") == "chat" and state in (None, "enabled") \
                and m["id"] not in out.standard and m["id"] not in out.extra:
            if m.get("model_picker_enabled"):
                out.standard.append(m["id"])
            elif m.get("model_picker_enabled") is False:
                out.extra.append(m["id"])
    return out


async def account_models(project_id: int, user_id: int, host: str) -> ModelGroups | None:
    """The models of this person's own Copilot plan at host; None when not logged in there or the lookup failed."""
    from .sandbox import get_sandbox
    cached = _account_cache.get((user_id, host))
    if cached and time.monotonic() - cached[0] < ACCOUNT_CACHE_SECONDS:
        return cached[1]
    try:
        r = await get_sandbox().run_personal(project_id, user_id, ["python3", "-c", MODELS_SCRIPT, home(host), host],
                                             None, {}, 40)
        found = pick(json.loads(r.output.strip().splitlines()[-1])) if r.exit_code == 0 else None
    except Exception:
        found = None
    if found and len(found.standard) + len(found.extra) > 1:
        _account_cache[(user_id, host)] = (time.monotonic(), found)
        return found
    return None  # not cached: a login later on should show at once


async def model_choices_for(project_id: int, user_id: int) -> list[dict]:
    """Per host: the plan's model groups, or explicitly marked defaults until a login."""
    if not enabled():
        return []
    out = []
    for h in hosts():
        found = await account_models(project_id, user_id, h)
        groups = (("standard", found.standard), ("extra", found.extra)) if found else (("default", MODELS),)
        for group, models in groups:
            out += [{"name": name(h, m), "model": name(h, m)[len(PREFIX):], "format": "Copilot", "group": group}
                    for m in models]
    return out


async def models_for(project_id: int, user_id: int) -> list[str]:
    """All allowed choices, including the extra subscription models and the defaults before login."""
    return [m["name"] for m in await model_choices_for(project_id, user_id)]


def forget(user_id: int, host: str) -> None:
    """After a login or logout: look up the person's models again."""
    _account_cache.pop((user_id, host), None)


def parse(model: str) -> tuple[str, str]:
    """copilot:gpt-5 -> (github.com, gpt-5); copilot:ictgroup.ghe.com/gpt-5 -> (ictgroup.ghe.com, gpt-5)."""
    rest = model[len(PREFIX):]
    host, _, name = rest.rpartition("/")
    return (host or DEFAULT_HOST), name


def valid(model: str, hosts: list[str]) -> bool:
    if not model.startswith(PREFIX):
        return False
    host, name = parse(model)
    return host in hosts and bool(_MODEL.fullmatch(name))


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


# The GitHub policy of ictgroup.ghe.com only loads MCP servers from its own registry, so the CLI drops the teambots
# server of --additional-mcp-config ("blocked by policy"). A local call to the bridge is allowed (Ralf, 30-11): the
# bot calls the same tools with this client, $TB_TURN_DIR/tb_mcp.py, which reads the URL and token from mcp.json.
MCP_CLIENT = r"""import json, os, sys, urllib.request
d = os.environ.get("TB_TURN_DIR") or os.path.dirname(os.path.abspath(__file__))
conf = json.load(open(d + "/mcp.json"))["mcpServers"]["teambots"]
def rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(conf["url"], body, {"Content-Type": "application/json", **conf["headers"]})
    with urllib.request.urlopen(req, timeout=7200) as r:
        out = json.load(r)
    if "error" in out:
        sys.exit("error: " + str(out["error"].get("message")))
    return out["result"]
a = sys.argv[1:]
if a[:1] == ["list"]:
    for t in rpc("tools/list", {})["tools"]:
        print(f"{t['name']}: {t['description']}")
elif a[:1] == ["schema"] and len(a) == 2:
    t = [t for t in rpc("tools/list", {})["tools"] if t["name"] == a[1]]
    sys.exit(f"unknown tool {a[1]}") if not t else print(json.dumps(t[0]["inputSchema"], indent=1))
elif a[:1] == ["call"] and len(a) in (2, 3):
    args = json.loads(sys.stdin.read() if a[2:] == ["-"] else (a[2] if len(a) == 3 else "{}"))
    res = rpc("tools/call", {"name": a[1], "arguments": args})
    for c in res.get("content", []):
        print(c.get("text", "") if c.get("type") == "text" else f"[{c.get('type')} {c.get('mimeType', '')}]")
    sys.exit(1 if res.get("isError") else 0)
else:
    sys.exit("usage: tb_mcp.py list | schema <tool> | call <tool> ['<json arguments>' | -]")
"""

TOOLS_NOTE = """## The teambots tools (Copilot)
Every mention of the teambots MCP tools below (scm_*, list_chats, read_chat, post_chat, request_secret, browser_*, \
drawio_render, ...) means: call them directly at the TeamBots bridge with the shell, they are not loaded as tools \
in your session. `python3 "$TB_TURN_DIR/tb_mcp.py" list` shows them, `... schema <tool>` its arguments, and \
`python3 "$TB_TURN_DIR/tb_mcp.py" call <tool> '<json arguments>'` (or `call <tool> -` with the JSON on stdin) runs \
one. This is the only way to use them; never look for another route to the bridge or print its token."""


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
