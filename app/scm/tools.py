"""Source-control tools for bots with "DevOps gebruiken" in a linked project.

The person who addressed the bot is who acts in DevOps: every call uses their delegated token. Git
runs in a separate worker (see GIT_WORKER in app/sandbox/base.py) that gets the token on stdin and
ignores every config and hook the bots can write. Clone, fetch and push always go to the provider URL
built here, never to a remote a repo names.
"""
import json
import re

from .. import auth
from .base import get_provider

_REPO = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._ -]{0,99}$")
_BRANCH = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]{0,199}$")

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


PROTECTED_BRANCHES = {"main", "master"}  # a push here always asks, also with "Always allow" or PushAllow


def protected_push(name: str, args: dict) -> bool:
    branch = str(args.get("branch") or "").strip().removeprefix("refs/heads/")
    return name == "scm_push" and branch in PROTECTED_BRANCHES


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


async def _git(ctx, op: str, repo: str, url: str, branch: str = "") -> str:
    header = await get_provider(ctx.project.scm_provider).git_auth_header(ctx.requester.id)
    r = await ctx.sandbox.git(ctx.project.id, op, repo, url, branch, header)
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
            return await _git(ctx, "clone", repo, url, _check_branch(args["branch"]) if args.get("branch") else "")
        if name == "scm_fetch":
            return await _git(ctx, "fetch", repo, url)
        return await _git(ctx, "push", repo, url, _check_branch(args.get("branch", "")))
    except auth.ReloginRequired:
        return await _relogin(ctx)
    except ValueError as e:
        return f"fout: {e}"
    except (KeyError, json.JSONDecodeError) as e:
        return f"fout: {e}"
