"""Source-control tools for bots with "DevOps gebruiken" in a linked project.

The person who addressed the bot is who acts in DevOps: every call uses their delegated token. For
git, the token arrives on stdin of one short-lived git process and lives only in that process's
environment (as an http.extraheader through GIT_CONFIG_*): never in argv, the bot's shell, the git
config or on disk. Fetch and push go to the provider URL built here, never to a remote the repo
names, and a repo whose local config could redirect or run anything is refused.
"""
import json
import re

from .. import auth
from .base import get_provider

_REPO = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._ -]{0,99}$")
_BRANCH = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]{0,199}$")
RISKY_CONFIG = (r"^(url\.|http|credential|include|protocol\.|core\.(sshcommand|gitproxy|hookspath|fsmonitor|askpass)"
                r"|remote\.[^.]*\.(proxy|pushurl|uploadpack|receivepack))")
GIT_WRAPPER = r'''IFS= read -r TB_H
cd "$1" || exit 2
shift
if [ "$TB_CHECK_CONFIG" = 1 ] && git config --local --name-only --get-regexp "$TB_RISKY" >/dev/null 2>&1; then
  echo "geweigerd: de git-config van deze repo bevat instellingen die verkeer kunnen omleiden of code uitvoeren"
  exit 90
fi
export GIT_CONFIG_COUNT=3 GIT_CONFIG_KEY_0=http.extraheader GIT_CONFIG_VALUE_0="$TB_H"
export GIT_CONFIG_KEY_1=core.hooksPath GIT_CONFIG_VALUE_1=/dev/null GIT_CONFIG_KEY_2=core.fsmonitor GIT_CONFIG_VALUE_2=false
unset TB_H
exec git "$@"
'''

SCM_TOOLS = {"scm_api", "scm_clone", "scm_fetch", "scm_push"}


def _fn(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


def scm_enabled(bot, project) -> bool:
    return bool(bot.scm_enabled and project.scm_provider and project.scm_org and project.scm_project)


def scm_definitions(bot, project) -> list[dict]:
    if not scm_enabled(bot, project):
        return []
    return [
        _fn("scm_api", "Call the Azure DevOps REST API as the person who addressed you. path is relative to the "
            "organisation, e.g. '<project>/_apis/git/repositories' or '<project>/_apis/wit/wiql'. api-version 7.1 "
            "is added. For work item create/update send body as a JSON Patch list. Anything but GET needs approval.",
            {"method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
             "path": {"type": "string"}, "body": {"description": "JSON body (object or list)"}},
            ["method", "path"]),
        _fn("scm_clone", "Clone a repository of the linked project into /workspace/repos/<repo>.",
            {"repo": {"type": "string"}, "branch": {"type": "string"}}, ["repo"]),
        _fn("scm_fetch", "Fetch the latest branches of a cloned repo from DevOps into origin/*; merge or rebase "
            "yourself with run_command.", {"repo": {"type": "string"}}, ["repo"]),
        _fn("scm_push", "Push a local branch of /workspace/repos/<repo> to the same branch in DevOps. Needs approval.",
            {"repo": {"type": "string"}, "branch": {"type": "string"}}, ["repo", "branch"]),
    ]


def scm_approval_policy(name: str, args: dict) -> str:
    if name == "scm_api":
        return "never" if str(args.get("method", "GET")).upper() == "GET" else "always"
    if name in ("scm_clone", "scm_fetch"):
        return "never"
    if name == "scm_push":
        return "always"
    return "default"


def scm_prompt(bot, project) -> str:
    if not scm_enabled(bot, project):
        return ""
    return (f"## Azure DevOps\nThis project is linked to Azure DevOps organisation `{project.scm_org}`, project "
            f"`{project.scm_project}` (https://dev.azure.com/{project.scm_org}). You act there as the person who "
            "addressed you, with their rights. Use scm_api for repos, branches, pull requests, work items and "
            "pipelines; scm_clone, scm_fetch and scm_push for git. Clones live in /workspace/repos/<repo>. Commits you "
            "make carry the name of the person who addressed you. Writes to DevOps wait for their approval.")


def _check_repo(repo: str) -> str:
    if not _REPO.match(repo or "") or ".." in repo:
        raise ValueError(f"ongeldige repo-naam: {repo}")
    return repo


def _check_branch(branch: str) -> str:
    if not _BRANCH.match(branch or "") or ".." in branch or branch.endswith((".lock", "/")):
        raise ValueError(f"ongeldige branch: {branch}")
    return branch


async def _git(ctx, workdir: str, git_args: list[str], check_config: bool) -> str:
    provider = get_provider(ctx.project.scm_provider)
    header = await provider.git_auth_header(ctx.requester.id)
    r = await ctx.sandbox.run(
        ctx.project.id, ["sh", "-c", GIT_WRAPPER, "tb-git", workdir, *git_args], (header + "\n").encode(),
        {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "TB_RISKY": RISKY_CONFIG,
         "TB_CHECK_CONFIG": "1" if check_config else "0"}, 600)
    return f"exit {r.exit_code}\n{r.output}"


async def _relogin(ctx) -> str:
    from sqlmodel import Session
    from .. import agent, db
    who = ctx.requester.name or ctx.requester.email
    with Session(db.get_engine()) as session:
        agent.add_message(session, ctx.project.id, chat_id=ctx.chat.id, author_bot_id=ctx.bot.id, turn_id=ctx.turn.id,
                          kind="relogin", content=f"{who}, log opnieuw in om DevOps te gebruiken",
                          meta={"user_id": ctx.requester.id})
    return f"De DevOps-login van {who} is verlopen of ontbreekt; vraag {who} om opnieuw in te loggen."


async def execute_scm(ctx, name: str, args: dict) -> str | None:
    if name not in SCM_TOOLS:
        return None
    if not scm_enabled(ctx.bot, ctx.project):
        return "fout: deze bot mag DevOps niet gebruiken, of het project is niet gekoppeld"
    p = ctx.project
    try:
        if name == "scm_api":
            status, text = await get_provider(p.scm_provider).api(ctx.requester.id, p.scm_org, args.get("method", "GET"),
                                                                   args.get("path", ""), args.get("body"))
            return f"HTTP {status}\n{text}"
        provider = get_provider(p.scm_provider)
        repo = _check_repo(args.get("repo", ""))
        url = provider.clone_url(p.scm_org, p.scm_project, repo)
        if name == "scm_clone":
            git_args = ["clone"] + (["--branch", _check_branch(args["branch"])] if args.get("branch") else [])
            return await _git(ctx, ".", git_args + ["--", url, f"repos/{repo}"], check_config=False)
        if name == "scm_fetch":
            return await _git(ctx, f"repos/{repo}", ["fetch", "--prune", url,
                                                     "+refs/heads/*:refs/remotes/origin/*"], check_config=True)
        branch = _check_branch(args.get("branch", ""))
        return await _git(ctx, f"repos/{repo}", ["push", url, f"refs/heads/{branch}:refs/heads/{branch}"],
                          check_config=True)
    except auth.ReloginRequired:
        return await _relogin(ctx)
    except ValueError as e:
        return f"fout: {e}"
    except (KeyError, json.JSONDecodeError) as e:
        return f"fout: {e}"
