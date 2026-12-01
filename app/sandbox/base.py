"""The project computer. Every backend runs commands inside a project's workspace; the session and
file logic here is shared, so a backend only has to run one argv (`_exec`).

Each bot has one lasting shell per chat in the project's computer: tmux session `bot<id>-c<chat>`
(`bot<id>` without a chat). A command is sourced in that shell, so the working directory and exported
variables stay between commands, and a bot busy in two chats has two shells that do not mix.
"""
import json
import re
import secrets
import shlex
from dataclasses import dataclass
from typing import Protocol

OUTPUT_LIMIT = 16_000
POLL_SECONDS = 0.2


# One authorized_keys line as TeamBots writes it: key type, base64 blob and a plain comment, never options such as
# command= or from= (app/ssh_keys.py builds them; sandboxd checks again).
SSH_KEY_TYPES = ("ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
                 "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com", "ssh-rsa")
SSH_KEY_LINE = re.compile(r"^(" + "|".join(re.escape(t) for t in SSH_KEY_TYPES) + r") [A-Za-z0-9+/]{20,4000}={0,2}"
                          r" [A-Za-z0-9._@-]{1,80}$")


def cpus_for_memory(gb: int) -> int:
    """CPUs of a project computer follow its memory: 2 and 4 GB get 2, 8 GB gets 4."""
    return 4 if gb >= 8 else 2


def session_name(bot_id: int, chat_id: int | None = None) -> str:
    return f"bot{int(bot_id)}" + (f"-c{int(chat_id)}" if chat_id else "")


@dataclass
class ExecResult:
    output: str
    exit_code: int
    timed_out: bool = False


@dataclass
class FileEntry:
    path: str
    size: int
    is_dir: bool


class Sandbox(Protocol):
    async def ensure(self, project_id: int) -> None: ...
    async def stop(self, project_id: int) -> None: ...
    async def outdated(self, project_id: int) -> bool: ...
    async def set_memory(self, project_id: int, gb: int) -> None: ...
    async def set_image(self, project_id: int, image: str, token: str = "") -> dict: ...
    async def exec_in_session(self, project_id: int, bot_id: int, command: str, env: dict[str, str],
                              timeout: float, chat_id: int | None = None) -> ExecResult: ...
    async def run(self, project_id: int, argv: list[str], stdin: bytes | None, env: dict[str, str],
                  timeout: float) -> ExecResult: ...
    async def interrupt(self, project_id: int, bot_id: int, chat_id: int | None = None) -> None: ...
    async def git(self, project_id: int, op: str, repo: str, url: str, branch: str,
                  auth_header: str) -> ExecResult: ...
    async def read_file(self, project_id: int, path: str, shared: bool = False) -> bytes: ...
    async def write_file(self, project_id: int, path: str, data: bytes) -> None: ...
    async def list_files(self, project_id: int, path: str) -> list[FileEntry]: ...
    async def delete_file(self, project_id: int, path: str) -> None: ...
    async def set_ssh_keys(self, project_id: int, keys: list[str]) -> dict: ...
    async def ssh_sessions(self, project_id: int) -> int: ...
    async def run_personal(self, project_id: int, user_id: int, argv: list[str], stdin: bytes | None,
                           env: dict[str, str], timeout: float) -> ExecResult: ...


def clean_path(path: str) -> str:
    """A path relative to the workspace; refuses absolute paths and `..`."""
    path = (path or ".").strip()
    if path.startswith("/") or "\\" in path or "\0" in path:
        raise ValueError(f"pad moet relatief zijn aan /workspace: {path}")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError(f"pad mag niet buiten /workspace gaan: {path}")
    return "/".join(parts) or "."


# Runs inside the project computer: resolves a path (following symlinks) and refuses anything
# outside the workspace. argv: op, workspace, path. Data for "write" comes on stdin.
_FILE_OP = r'''
import json, os, shutil, sys
op, ws, rel = sys.argv[1], os.path.realpath(sys.argv[2]), sys.argv[3]
target = os.path.realpath(os.path.join(ws, rel))
if target != ws and not target.startswith(ws + os.sep):
    print("OUTSIDE"); sys.exit(3)
if op == "read_shared":  # a read for people in the app: never the project secrets, also not through a symlink
    secrets = os.path.join(ws, ".secrets")
    if target == secrets or target.startswith(secrets + os.sep):
        print("SECRET"); sys.exit(5)
    op = "read"
if op == "read":
    sys.stdout.buffer.write(open(target, "rb").read())
elif op == "write":
    os.makedirs(os.path.dirname(target), exist_ok=True)
    open(target, "wb").write(sys.stdin.buffer.read())
elif op == "list":
    out = []
    if os.path.isdir(target):
        for name in sorted(os.listdir(target)):
            full = os.path.join(target, name)
            out.append([os.path.relpath(full, ws), os.path.getsize(full) if os.path.isfile(full) else 0,
                        os.path.isdir(full)])
    print(json.dumps(out))
elif op == "delete":
    shutil.rmtree(target) if os.path.isdir(target) and not os.path.islink(target) else os.remove(target)
'''


# Clone, fetch and push with a person's DevOps token. Runs as its own short-lived process (in production
# its own container, so the bots' processes cannot see it) with an empty HOME and no global or system
# git config. The token arrives on stdin, is read when the network step starts, and only that one git
# process gets it. The network step always works in a fresh repo, so nothing the bot wrote in a
# repo's config or hooks applies; changes reach the bot's repo through a local step without the token
# and with hooks off. argv: op, workspace, repo, url, branch.
GIT_WORKER = r'''set -eu
op=$1; ws=$2; repo=$3; url=$4; branch=${5:-}
HOME=$(mktemp -d); export HOME GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0
tmp=$(mktemp -d)
SAFE="-c core.hooksPath=/dev/null -c core.fsmonitor=false -c http.followRedirects=false -c protocol.file.allow=always"
# shellcheck disable=SC2086
safe() { git $SAFE "$@"; }
net() {
  IFS= read -r tb_h
  GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.extraheader GIT_CONFIG_VALUE_0="$tb_h" safe "$@" || { tb_h=; return 1; }
  tb_h=
}
# shellcheck disable=SC2086
local_only() { env -i PATH="$PATH" HOME="$HOME" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 git $SAFE "$@"; }
case "$op" in
  clone)
    if [ -e "$ws/repos/$repo" ]; then echo "repos/$repo bestaat al; gebruik scm_fetch"; exit 3; fi
    if [ -n "$branch" ]; then net clone --branch "$branch" -- "$url" "$tmp/r"; else net clone -- "$url" "$tmp/r"; fi
    mkdir -p "$ws/repos"
    cp -R "$tmp/r" "$ws/repos/$repo"
    echo "gecloned naar repos/$repo" ;;
  fetch)
    git init -q --bare "$tmp/f.git"
    net -C "$tmp/f.git" fetch --prune "$url" "+refs/heads/*:refs/heads/*"
    local_only -C "$ws/repos/$repo" fetch -q --prune "$tmp/f.git" "+refs/heads/*:refs/remotes/origin/*"
    echo "origin/* bijgewerkt in repos/$repo" ;;
  push)
    local_only clone -q --bare --no-local "$ws/repos/$repo" "$tmp/p.git"
    net -C "$tmp/p.git" push "$url" "refs/heads/$branch:refs/heads/$branch" ;;
  *) echo "onbekende git-actie"; exit 2 ;;
esac
'''


class SandboxBase:
    """Shared session and file logic. Subclasses implement `_exec`, `workspace`, `ensure`, `stop`."""

    def workspace(self, project_id: int) -> str:
        raise NotImplementedError

    async def set_ssh_keys(self, project_id: int, keys: list[str]) -> dict:
        """SSH for people exists only in the Docker backend (docker.py); elsewhere the keys are only stored."""
        return {"host_key": ""}

    async def ssh_sessions(self, project_id: int) -> int:
        return 0

    async def _exec(self, project_id: int, argv: list[str], stdin: bytes | None, env: dict[str, str],
                    timeout: float) -> ExecResult:
        raise NotImplementedError

    def _tmux(self, project_id: int) -> str:
        return f"tmux -L tb-p{project_id}"

    async def _sh(self, project_id: int, script: str, stdin: bytes | None = None, timeout: float = 30) -> ExecResult:
        return await self._exec(project_id, ["bash", "-c", script], stdin, {}, timeout)

    async def run(self, project_id, argv, stdin, env, timeout) -> ExecResult:
        await self.ensure(project_id)
        return await self._exec(project_id, argv, stdin, env, timeout)

    async def run_personal(self, project_id, user_id, argv, stdin, env, timeout) -> ExecResult:
        """In the person's own computer for this project (personal bots, besluit 031): same image and workspace,
        but their login (Copilot CLI, Claude) lives only there, out of sight of the project computer's processes. The local
        backend has no isolation and runs it like `run`."""
        await self.ensure(project_id)
        return await self._exec(project_id, argv, stdin, env, timeout)

    async def exec_in_session(self, project_id, bot_id, command, env, timeout, chat_id=None) -> ExecResult:
        await self.ensure(project_id)
        tmux, ws, session = self._tmux(project_id), self.workspace(project_id), session_name(bot_id, chat_id)
        run_dir = f"/tmp/tb-p{project_id}/{session}"
        run = f"{run_dir}/{secrets.token_hex(6)}"
        exports = "".join(f"export {k}={shlex.quote(v)}\n" for k, v in env.items())
        # The command file arrives on stdin, so no quoting of the command itself is needed.
        start = (
            f"mkdir -p {run_dir} && cat > {run}.sh && "
            f"({tmux} has-session -t ={session} 2>/dev/null || "
            f"{tmux} new-session -d -s {session} -x 200 -y 50 -c {shlex.quote(ws)} 'bash --noprofile --norc') && "
            # An `exit` in the command ends the shell; the EXIT trap still records its code.
            f"{tmux} send-keys -t ={session}: "
            + shlex.quote(f"trap 'echo $? > {run}.rc' EXIT; . {run}.sh > {run}.out 2>&1 < /dev/null; "
                          f"echo $? > {run}.rc; trap - EXIT")
            + " Enter"
        )
        started = await self._sh(project_id, start, (exports + command + "\n").encode())
        if started.exit_code != 0:
            return ExecResult(f"kon de terminal niet starten: {started.output}", started.exit_code)
        polls = max(1, int(timeout / POLL_SECONDS))
        wait = (f"for i in $(seq {polls}); do [ -s {run}.rc ] && break; sleep {POLL_SECONDS}; done; "
                f"if [ -s {run}.rc ]; then echo \"RC=$(cat {run}.rc)\"; else {tmux} send-keys -t ={session}: C-c; "
                f"sleep 0.3; echo RC=timeout; fi; tail -c {OUTPUT_LIMIT} {run}.out 2>/dev/null; rm -f {run}.*")
        done = await self._sh(project_id, wait, None, timeout + 15)
        head, _, output = done.output.partition("\n")
        code = head.removeprefix("RC=")
        if code == "timeout":
            return ExecResult(output, -1, True)
        return ExecResult(output, int(code) if code.lstrip("-").isdigit() else -1)

    async def interrupt(self, project_id, bot_id, chat_id=None) -> None:
        """Ctrl-C in the bot's shell of that chat (Stop button); its shells in other chats keep running."""
        # `=` makes tmux match the session name exactly instead of as a prefix.
        await self._sh(project_id, f"{self._tmux(project_id)} send-keys -t ={session_name(bot_id, chat_id)}: C-c "
                                   "2>/dev/null; true")

    async def git(self, project_id, op, repo, url, branch, auth_header) -> ExecResult:
        await self.ensure(project_id)
        return await self._git_worker(project_id, [op, self.workspace(project_id), repo, url, branch],
                                      (auth_header + "\n").encode())

    async def _git_worker(self, project_id: int, args: list[str], stdin: bytes) -> ExecResult:
        return await self._exec(project_id, ["sh", "-c", GIT_WORKER, "tb-git", *args], stdin, {}, 600)

    async def _file_op(self, project_id: int, op: str, path: str, data: bytes | None = None) -> ExecResult:
        await self.ensure(project_id)
        r = await self._exec(project_id, ["python3", "-c", _FILE_OP, op, self.workspace(project_id),
                                          clean_path(path)], data, {}, 60)
        if r.exit_code == 3 and r.output.startswith("OUTSIDE"):
            raise ValueError(f"pad mag niet buiten /workspace gaan: {path}")
        if r.exit_code != 0:
            raise FileNotFoundError(r.output.strip().splitlines()[-1] if r.output.strip() else path)
        return r

    async def read_file(self, project_id, path, shared=False) -> bytes:
        """shared: the bytes go to a person in the app (Bestanden, Documenten, images), so /workspace/.secrets
        is refused (FileNotFoundError), also through a symlink. Bots read with shared=False."""
        op = "read_shared" if shared else "read"
        return (await self._file_op(project_id, op, path)).output.encode("utf-8", "surrogateescape")

    async def write_file(self, project_id, path, data) -> None:
        await self._file_op(project_id, "write", path, data)

    async def list_files(self, project_id, path) -> list[FileEntry]:
        rows = json.loads((await self._file_op(project_id, "list", path)).output)
        return [FileEntry(p, s, d) for p, s, d in rows]

    async def delete_file(self, project_id, path) -> None:
        await self._file_op(project_id, "delete", path)
