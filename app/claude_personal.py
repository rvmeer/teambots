"""Claude Code on the owner's own Claude subscription as the engine of personal bots (besluit 038).

Like the Copilot CLI (copilot.py, besluit 033): a personal bot runs in its owner's own computer for the project
(sandbox `run_personal`), with the owner's login only there, in a volume per person (`/home/bot/.claude-personal`).
No AI Foundry and no bridge proxy: Claude Code talks to Anthropic with the owner's own long-lived OAuth token.

Login: `claude setup-token` in the person's own computer, in a pseudo-terminal. TeamBots shows its sign-in URL; the
person signs in at claude.ai in their browser, copies the code shown there and pastes it in TeamBots, which types it
into the CLI. The CLI then prints a token (1 year), which the login helper stores in `<home>/oauth-token` (0600) and
removes from its output. Runs read it into CLAUDE_CODE_OAUTH_TOKEN; TeamBots itself never stores it.

Models: `claude:<model>`, with Claude Code's own names (opus, sonnet, haiku or a full model id). The run is the same
as a project coding bot's (coding.run): stream-json, approvals through the bridge's MCP server, resume.
"""
import os
import re
import shlex

PREFIX = "claude:"
HOME = "/home/bot/.claude-personal"  # the person's login volume in their own computer; TB_CLAUDE_PERSONAL_HOME (tests)
TOKEN_FILE = "oauth-token"
LOGIN_TIMEOUT = 900  # seconds the login waits for the code from the browser
MODELS = ["opus", "sonnet", "haiku"]
NO_LOGIN = ("Ik draai op jouw eigen Claude-abonnement, maar je bent nog niet ingelogd in TeamBots. Log in via "
            "Instellingen → Claude of plak daar je claude setup-token en spreek me daarna opnieuw aan.")
RELOGIN = "Claude accepteert je login niet (meer). Log opnieuw in via Instellingen → Claude en spreek me daarna opnieuw aan."
_MODEL = re.compile(r"^[A-Za-z0-9._\[\]-]{1,80}$")
_CODE = re.compile(r"^[A-Za-z0-9_#.~-]{8,512}$")


def enabled() -> bool:
    """TB_CLAUDE_PERSONAL=1: personal bots may use Claude Code on their owner's own subscription."""
    return os.environ.get("TB_CLAUDE_PERSONAL") == "1"


def models() -> list[str]:
    return [PREFIX + m for m in MODELS] if enabled() else []


def is_model(model: str) -> bool:
    return model.startswith(PREFIX)


def valid(model: str) -> bool:
    return is_model(model) and bool(_MODEL.match(model[len(PREFIX):]))


def model_name(model: str) -> str:
    """claude:opus -> opus (what `claude --model` takes)."""
    return model[len(PREFIX):]


def home() -> str:
    return os.environ.get("TB_CLAUDE_PERSONAL_HOME", HOME)


def config_dir() -> str:
    """CLAUDE_CONFIG_DIR of personal runs: sessions stay in the person's own volume, out of the shared workspace."""
    return f"{home()}/config"


def token_path() -> str:
    return f"{home()}/{TOKEN_FILE}"


def valid_code(code: str) -> bool:
    return bool(_CODE.match(code or ""))


def auth_failed(text: str) -> bool:
    return bool(re.search(r"OAuth token|authentication_error|Invalid API key|invalid.{0,20}token|token.{0,20}"
                          r"(expired|revoked)|/login|401", text or "", re.I))


def redact(text: str) -> str:
    return re.sub(r"sk-ant-oat\d+-[A-Za-z0-9_-]+", "[Claude-token afgeschermd]", text)


def subscription_limit(text: str) -> str | None:
    if not re.search(r"rate.?limit|usage limit|limit reached|hit your limit", text, re.I):
        return None
    reset = re.search(r"(?:resets?|retry.after|available again)[^\n]{0,160}", text, re.I)
    return ("Je Claude-abonnementslimiet is bereikt. Probeer het na de reset opnieuw."
            + (" " + reset.group(0) if reset else ""))


# stdin carries the token; neither the command line nor the output contains it.
SAVE_TOKEN = r"""import os, pathlib, sys, tempfile
home = pathlib.Path(sys.argv[1])
home.mkdir(mode=0o700, parents=True, exist_ok=True)
os.chmod(home, 0o700)
fd, name = tempfile.mkstemp(dir=home)
try:
    with os.fdopen(fd, "wb") as f:
        f.write(sys.stdin.buffer.read())
    os.replace(name, home / sys.argv[2])
finally:
    if os.path.exists(name):
        os.unlink(name)
"""


# Exported in run.sh before `exec claude`: the token from the person's own volume, and nothing that would send
# Claude Code elsewhere (Foundry, an API key).
def env_script() -> str:
    return ("unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL CLAUDE_CODE_USE_FOUNDRY "
            "CLAUDE_CODE_USE_BEDROCK CLAUDE_CODE_USE_VERTEX ANTHROPIC_FOUNDRY_BASE_URL ANTHROPIC_FOUNDRY_API_KEY "
            "ANTHROPIC_MODEL ANTHROPIC_DEFAULT_OPUS_MODEL ANTHROPIC_DEFAULT_SONNET_MODEL "
            "ANTHROPIC_DEFAULT_HAIKU_MODEL CLAUDE_CODE_SUBAGENT_MODEL\n"
            f'export CLAUDE_CODE_OAUTH_TOKEN="$(cat {shlex.quote(token_path())})"\n'
            '[ -n "$CLAUDE_CODE_OAUTH_TOKEN" ] || exit 1\n')


# The login helper: runs `claude setup-token` in a wide pseudo-terminal (so the URL and token are not wrapped),
# writes its output (token redacted) to <st>/out, types the code from <st>/code once it appears, and stores the
# token in <home>/oauth-token. argv: home, state dir, timeout.
LOGIN_HELPER = r"""import fcntl, os, pty, re, select, signal, struct, sys, termios, time
home, st, timeout = sys.argv[1], sys.argv[2], float(sys.argv[3])
TOKEN = re.compile(rb"sk-ant-oat\d*-[A-Za-z0-9_-]{20,}")
DROP = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_USE_FOUNDRY", "ANTHROPIC_FOUNDRY_BASE_URL", "ANTHROPIC_FOUNDRY_API_KEY")
env = {k: v for k, v in os.environ.items() if k not in DROP}
env.update(CLAUDE_CONFIG_DIR=home + "/config", DISABLE_AUTOUPDATER="1", BROWSER="true", TERM="xterm-256color")
os.makedirs(home + "/config", exist_ok=True)
pid, fd = pty.fork()
if pid == 0:
    fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 500, 0, 0))
    os.execvpe("claude", ["claude", "setup-token"], env)
buf, deadline, code_path = b"", time.time() + timeout, st + "/code"
def save():
    plain = re.sub(rb"\x1b\][^\x07]*\x07|\x1b\[[0-9;?>]*[A-Za-z]", b"", buf)
    with open(st + "/out.tmp", "wb") as f:
        f.write(TOKEN.sub(b"[token]", plain)[-20000:])
    os.replace(st + "/out.tmp", st + "/out")
while time.time() < deadline:
    if os.path.exists(code_path):
        code = open(code_path).read().strip()
        os.remove(code_path)
        open(st + "/code_sent", "w").close()
        os.write(fd, code.encode())
        time.sleep(0.5)
        os.write(fd, b"\r")
    try:
        ready = select.select([fd], [], [], 0.5)[0]
        data = os.read(fd, 65536) if ready else b""
    except OSError:
        break
    if ready and not data:
        break
    if data:
        buf += data
        save()
        if TOKEN.search(re.sub(rb"\x1b\[[0-9;?>]*[A-Za-z]", b"", buf)):
            time.sleep(0.5)
            break
try:
    os.kill(pid, signal.SIGTERM)
except OSError:
    pass
try:
    os.waitpid(pid, 0)
except OSError:
    pass
found = TOKEN.search(re.sub(rb"\x1b\[[0-9;?>]*[A-Za-z]", b"", buf))
if found:
    tmp = home + "/" + "TOKEN_FILE.tmp"
    f = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.write(f, found.group(0))
    os.close(f)
    os.replace(tmp, home + "/TOKEN_FILE")
save()
open(st + "/exit", "w").write("0" if found else "1")
""".replace("TOKEN_FILE", TOKEN_FILE)

# Starts the helper in the background (its own session, so it outlives the exec) unless one is running.
# argv: home, state dir.
LOGIN_SCRIPT = r"""set -u
home=$1; st=$2
mkdir -p "$home" "$st" && chmod 700 "$home" "$st"
[ -s "$st/pid" ] && kill -0 "$(cat "$st/pid")" 2>/dev/null && exit 0
rm -f "$st/out" "$st/exit" "$st/code" "$st/code_sent"
cat > "$st/login.py" <<'TB_EOF'
__HELPER__
TB_EOF
python3 -c 'import subprocess, sys; print(subprocess.Popen(sys.argv[1:], start_new_session=True,
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).pid)' \
  python3 "$st/login.py" "$home" "$st" __TIMEOUT__ > "$st/pid"
""".replace("__HELPER__", LOGIN_HELPER).replace("__TIMEOUT__", str(LOGIN_TIMEOUT))

_URL = re.compile(r"https://claude\.(?:ai|com)/\S*oauth/authorize\S*")


def login_state(out: str, exit_code: str | None, code_sent: bool) -> dict:
    """While the login runs: starting, waiting for the code (with the URL), or checking it. After: linked or failed."""
    out = out or ""
    if exit_code is None:
        found = _URL.search(out)
        if code_sent:
            return {"state": "checking"}
        return {"state": "waiting", "url": found.group(0).rstrip(")\x07")} if found else {"state": "starting"}
    if exit_code == "0":
        return {"state": "linked"}
    plain = re.sub(r"[ \t]+", " ", re.sub(r"[\r╭╮╰╯│─]", "", out)).strip()
    return {"state": "failed", "detail": plain[-300:]}
