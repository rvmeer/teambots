"""Knowledge base sync: /workspace/knowledge of every project computer is backed up in one git repo per TeamBots
installation (TB_KNOWLEDGE_REPO, "org/project/repo" in Azure DevOps), with a branch per project
(Project.knowledge_branch, "project/<id>-<slug>"). Besluit 034.

- Restore: before the first turn of a project in this process, and whenever knowledge/.git is missing (a new or
  emptied project computer), TeamBots fetches the project's branch and checks it out in /workspace/knowledge. A
  branch that does not exist yet is created from what the computer has.
- Back up: after every turn and every skill change through the app, a sync is scheduled (debounced). It commits
  what is not committed yet, merges a newer remote branch and pushes to the project's branch. A failed sync never
  blocks a bot: it is logged and retried later.

TeamBots runs git with the DevOps token of the person whose turn or change triggered the sync; the token goes to
the network commands on stdin, which run in a fresh temporary repo (never in the knowledge repo itself, whose
.git/config a bot can change), and nothing is stored on the project computer. So a bot can't reach the remote, and a
project computer only ever gets its own branch: TeamBots picks the branch, not the computer.
"""
import asyncio
import json
import logging
import re
from typing import Optional

from sqlmodel import Session

from . import config, db

log = logging.getLogger("teambots.knowledge")

DEBOUNCE_SECONDS = 20.0
RETRY_SECONDS = 300.0
MAX_RETRIES = 3  # then the next turn or change tries again
RESTORE_TIMEOUT = 90.0
SYNC_TIMEOUT = 300.0

_restored: set[int] = set()
_pending: dict[int, asyncio.Task] = {}

# Runs inside the project computer. argv: workspace, url, branch, project name; stdin: the auth header line.
# Prints one JSON line. Runs under the same lock as skill changes (skills.py), so it never commits halfway one.
_SYNC = r'''
import fcntl, json, os, shutil, subprocess, sys, tempfile
ws, url, branch, project = sys.argv[1:5]
ws = os.path.realpath(ws); kb = os.path.join(ws, "knowledge")
header = sys.stdin.readline().rstrip("\n")
tmp = tempfile.mkdtemp(prefix="tb-kb-")
ENV = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": tmp, "GIT_CONFIG_GLOBAL": "/dev/null",
       "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
       "GIT_AUTHOR_NAME": "TeamBots", "GIT_AUTHOR_EMAIL": "teambots@teambots.local",
       "GIT_COMMITTER_NAME": "TeamBots", "GIT_COMMITTER_EMAIL": "teambots@teambots.local"}
SAFE = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "http.followRedirects=false",
        "-c", "protocol.file.allow=always", "-c", "commit.gpgsign=false"]
REMOTE = "refs/tb-sync/remote"

def git(where, *a, net=False):
    env = dict(ENV)
    if net:  # the token only ever goes to a fresh temporary repo, never to the knowledge repo
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraheader", GIT_CONFIG_VALUE_0=header)
    return subprocess.run(["git", *SAFE, "-C", where, *a], capture_output=True, text=True, env=env, timeout=240)
def done(**kw):
    shutil.rmtree(tmp, ignore_errors=True)
    print(json.dumps(kw)); sys.exit(0)
def fail(what, r):
    done(error=what + ": " + (r.stderr or r.stdout).strip()[-400:])

os.makedirs(os.path.join(ws, ".teambots"), exist_ok=True)
lock = open(os.path.join(ws, ".teambots", "knowledge.lock"), "w")
fcntl.flock(lock, fcntl.LOCK_EX)
created = not os.path.isdir(os.path.join(kb, ".git"))
if created:
    os.makedirs(kb, exist_ok=True)
    r = git(kb, "init", "-q", "-b", "main")
    if r.returncode:
        fail("init", r)

fetched = os.path.join(tmp, "f.git")
git(tmp, "init", "-q", "--bare", fetched)
r = git(fetched, "fetch", "-q", "--no-tags", url, f"+refs/heads/{branch}:refs/heads/remote", net=True)
if r.returncode and "remote ref" not in (r.stderr + r.stdout).lower():
    fail("ophalen", r)
remote = r.returncode == 0
if remote:
    r = git(kb, "fetch", "-q", "--no-tags", fetched, f"+refs/heads/remote:{REMOTE}")
    if r.returncode:
        fail("ophalen", r)

has_head = git(kb, "rev-parse", "-q", "--verify", "HEAD").returncode == 0
restored = False
if remote and not has_head:
    # A new or emptied computer: take the branch. Files git doesn't know stay, and are committed below.
    r = git(kb, "reset", "-q", "--hard", REMOTE)
    if r.returncode:
        fail("herstellen", r)
    restored = has_head = True

git(kb, "add", "-A")
if git(kb, "diff", "--cached", "--quiet").returncode:
    r = git(kb, "commit", "-q", "-m", f"Kennisbank {project}: wijzigingen vastgelegd door TeamBots")
    if r.returncode:
        fail("vastleggen", r)

if remote and git(kb, "merge-base", "--is-ancestor", REMOTE, "HEAD").returncode != 0:
    if git(kb, "merge-base", "--is-ancestor", "HEAD", REMOTE).returncode == 0:
        r = git(kb, "merge", "-q", "--ff-only", REMOTE)
    else:
        r = git(kb, "merge", "-q", "--no-edit", "--allow-unrelated-histories", "-m",
                f"Kennisbank {project}: samengevoegd met {branch}", REMOTE)
    if r.returncode:
        git(kb, "merge", "--abort")
        fail("samenvoegen", r)
    restored = True

if git(kb, "rev-parse", "-q", "--verify", "HEAD").returncode:
    r = git(kb, "commit", "-q", "--allow-empty", "-m", f"Kennisbank van {project}")
    if r.returncode:
        fail("vastleggen", r)
head = git(kb, "rev-parse", "HEAD").stdout.strip()
if remote and head == git(kb, "rev-parse", REMOTE).stdout.strip():
    done(pushed=False, restored=restored, created=created, head=head)
pushing = os.path.join(tmp, "p.git")
r = git(tmp, "clone", "-q", "--bare", "--no-local", kb, pushing)
if r.returncode:
    fail("pushen", r)
r = git(pushing, "push", "-q", url, f"{head}:refs/heads/{branch}", net=True)
if r.returncode:
    fail("pushen", r)
git(kb, "update-ref", REMOTE, head)
done(pushed=True, restored=restored, created=created, head=head)
'''


class SyncError(RuntimeError):
    pass


def enabled() -> bool:
    return len(config.KNOWLEDGE_REPO.split("/")) == 3


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:40].strip("-")


def branch_of(session: Session, project: db.Project) -> str:
    """The project's branch, fixed the first time (a renamed project keeps its branch)."""
    if not project.knowledge_branch:
        s = slug(project.name)
        project.knowledge_branch = f"project/{project.id}" + (f"-{s}" if s else "")
        session.add(project)
        session.commit()
    return project.knowledge_branch


def own_branch(project_id: int, branch: str) -> bool:
    """A project computer only ever gets its own branch."""
    return bool(re.fullmatch(rf"project/{int(project_id)}(-[a-z0-9-]+)?", branch or ""))


async def _remote(user_id: int) -> tuple[str, str]:
    """(git URL, auth header) of the knowledge repo, as the person. Replaced in tests."""
    from .scm import PROVIDERS
    org, project, repo = config.KNOWLEDGE_REPO.split("/")
    provider = PROVIDERS["azure-devops"]
    return provider.clone_url(org, project, repo), await provider.git_auth_header(user_id)


async def sync(project_id: int, user_id: int) -> dict:
    """Restore and back up the project's knowledge base now; raises SyncError when it failed."""
    from .sandbox import get_sandbox
    with Session(db.get_engine()) as session:
        project = session.get(db.Project, project_id)
        if project is None:
            raise SyncError("project bestaat niet")
        branch, name = branch_of(session, project), project.name
    if not own_branch(project_id, branch):
        raise SyncError(f"branch {branch} hoort niet bij project {project_id}")
    try:
        url, header = await _remote(user_id)
    except Exception as e:
        raise SyncError(f"geen toegang tot {config.KNOWLEDGE_REPO}: {type(e).__name__}") from e
    sandbox = get_sandbox()
    # Two syncs of one project wait for each other on the lock in the project computer.
    r = await sandbox.run(project_id, ["python3", "-c", _SYNC, sandbox.workspace(project_id), url, branch, name],
                          (header + "\n").encode(), {}, SYNC_TIMEOUT)
    try:
        out = json.loads(r.output.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise SyncError(f"kennisbank-sync gaf geen antwoord: {r.output.strip()[-300:]}")
    if out.get("error"):
        raise SyncError(out["error"])
    _restored.add(project_id)
    return out


async def _has_repo(project_id: int) -> bool:
    from .sandbox import get_sandbox
    sandbox = get_sandbox()
    r = await sandbox.run(project_id, ["test", "-d", f"{sandbox.workspace(project_id)}/knowledge/.git"], None, {}, 30)
    return r.exit_code == 0


async def restore(project_id: int, user_id: Optional[int]) -> None:
    """Before a turn: get the knowledge base back on a project computer that doesn't have it (yet). Never raises."""
    if not enabled() or not user_id:
        return
    try:
        if project_id in _restored and await _has_repo(project_id):
            return
        await asyncio.wait_for(sync(project_id, user_id), RESTORE_TIMEOUT)
    except Exception as e:
        log.warning("knowledge restore of project %s failed: %s", project_id, e)


def schedule(project_id: int, user_id: Optional[int], delay: Optional[float] = None, attempt: int = 0) -> None:
    """Back up the knowledge base shortly (debounced: changes close together become one sync). Never raises."""
    if not enabled() or not user_id:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    old = _pending.get(project_id)
    if old and not old.done():
        old.cancel()
    _pending[project_id] = loop.create_task(_later(project_id, user_id, DEBOUNCE_SECONDS if delay is None else delay,
                                                         attempt))


async def _later(project_id: int, user_id: int, delay: float, attempt: int) -> None:
    await asyncio.sleep(delay)
    try:
        out = await sync(project_id, user_id)
        if out.get("pushed"):
            log.info("knowledge of project %s pushed (%s)", project_id, out.get("head", "")[:8])
    except asyncio.CancelledError:
        raise
    except Exception as e:
        retry = attempt < MAX_RETRIES
        log.warning("knowledge sync of project %s failed%s: %s", project_id,
                    f", retry in {RETRY_SECONDS:.0f}s" if retry else "", e)
        if retry and _pending.get(project_id) is asyncio.current_task():
            _pending.pop(project_id, None)
            schedule(project_id, user_id, RETRY_SECONDS, attempt + 1)
