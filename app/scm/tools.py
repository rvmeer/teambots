"""Source-control tools for bots with "Repo's gebruiken" in a project with a repo link, the same for every provider
(app/scm/base.py).

The person who acts in the turn is who acts in the provider: every call uses their delegated token. Git
runs in a separate worker (see GIT_WORKER in app/sandbox/base.py) that gets the token on stdin and
ignores every config and hook the bots can write. Clone, fetch and push always go to the provider URL
built here, never to a remote a repo names.
"""
import json
import re

from .. import auth, config
from .base import get_provider

_REPO = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._ -]{0,99}$")
_BRANCH = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]{0,199}$")

SCM_TOOLS = {"scm_api", "scm_clone", "scm_fetch", "scm_push", "link_work_item", "work_item_note", "work_item_report"}


def _fn(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


def scm_enabled(bot, project) -> bool:
    return bool(bot.scm_enabled and project.scm_provider and project.scm_org and project.scm_project)


def scm_definitions(bot, project) -> list[dict]:
    if not scm_enabled(bot, project):
        return []
    p = get_provider(project.scm_provider)
    return [
        _fn("scm_api", f"Call the {p.label} REST API as the person who addressed you. {p.api_help()}"
            + (" Anything but GET needs approval." if config.APPROVALS else ""),
            {"method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
             "path": {"type": "string"}, "body": {"description": "JSON body (object or list)"}},
            ["method", "path"]),
        _fn("scm_clone", "Clone a repository of the linked project into /workspace/repos/<repo>.",
            {"repo": {"type": "string"}, "branch": {"type": "string"}}, ["repo"]),
        _fn("scm_fetch", f"Fetch the latest branches of a cloned repo from {p.label} into origin/*; merge or rebase "
            "yourself with run_command.", {"repo": {"type": "string"}}, ["repo"]),
        _fn("scm_push", f"Push a local branch of /workspace/repos/<repo> to the same branch in {p.label}."
            + (" Needs approval." if config.APPROVALS else ""),
            {"repo": {"type": "string"}, "branch": {"type": "string"}}, ["repo", "branch"]),
        _fn("link_work_item", f"Link this chat to a {p.label} "
            + ("work item (AB#123, 123 or its link)" if p.name == "azure-devops" else "issue (repo#12 or its link)")
            + ", for a chat about one feature or bug. TeamBots then shows it in the chat and moves it to in progress "
            "while a PR that refers to it is open and to done after the merge. Create the item first with scm_api "
            "if it does not exist yet.", {"ref": {"type": "string"}}, ["ref"]),
        _fn("work_item_note", f"Write a short summary to the {p.label} item(s) linked to this chat: a decision taken "
            "here, or what a merged PR brought. A few lines, what and why; TeamBots adds who and a link to the chat, "
            "where the full story stays." + (" Needs approval." if config.APPROVALS else ""),
            {"text": {"type": "string", "description": "the summary (plain text)"},
             "ref": {"type": "string", "description": "only this linked item (default: all items of the chat)"}},
            ["text"]),
        _fn("work_item_report", "The weekly check on chats and work items of this project: links that fail, archived "
            "chats with an open item, merged PRs whose item is still open, open items unchanged for 30 days, busy "
            "chats without an item. Returns markdown to post as your answer.",
            {"days": {"type": "integer", "description": "period in days, default 7"},
             "tag": {"type": "string", "description": "Azure DevOps: also check open items with this tag, e.g. "
                                                      "TeamBots"}}, []),
    ]


PROTECTED_BRANCHES = {"main", "master"}  # a push here always asks, also with "Always allow" or PushAllow


def protected_push(name: str, args: dict) -> bool:
    branch = str(args.get("branch") or "").strip().removeprefix("refs/heads/")
    return name == "scm_push" and branch in PROTECTED_BRANCHES


def scm_approval_policy(name: str, args: dict) -> str:
    if name == "scm_api":
        return "never" if str(args.get("method", "GET")).upper() == "GET" else "always"
    if name in ("scm_clone", "scm_fetch", "link_work_item", "work_item_report"):
        return "never"
    if name == "scm_push":
        return "always"
    return "default"


def scm_prompt(bot, project) -> str:
    if not scm_enabled(bot, project):
        return ""
    return get_provider(project.scm_provider).prompt(project.scm_org, project.scm_project)


def _check_repo(repo: str) -> str:
    if not _REPO.match(repo or "") or ".." in repo:
        raise ValueError(f"ongeldige repo-naam: {repo}")
    return repo


def _check_branch(branch: str) -> str:
    if not _BRANCH.match(branch or "") or ".." in branch or branch.endswith((".lock", "/")):
        raise ValueError(f"ongeldige branch: {branch}")
    return branch


async def _hint(ctx, provider, repo: str, status: int) -> str:
    """Explains a refusal (403/404) with what is missing, e.g. no access on GitHub or the app not installed."""
    hint = await provider.denied_hint(ctx.requester.id, ctx.project.scm_org, repo, status) if status else ""
    return f"\n\n{hint}" if hint else ""


def _repo_of(path: str, org: str) -> str:
    """The repo a REST path is about, for paths like repos/<org>/<repo>/...; "" otherwise."""
    parts = path.split("?", 1)[0].split("/")
    return parts[2] if len(parts) > 2 and parts[0] == "repos" and parts[1].lower() == (org or "").lower() else ""


async def _git(ctx, op: str, repo: str, url: str, branch: str = "") -> str:
    provider = get_provider(ctx.project.scm_provider)
    header = await provider.git_auth_header(ctx.requester.id)
    r = await ctx.sandbox.git(ctx.project.id, op, repo, url, branch, header)
    status = provider.denied(0, r.output) if r.exit_code else 0
    return f"exit {r.exit_code}\n{r.output}" + await _hint(ctx, provider, repo, status)


async def _relogin(ctx) -> str:
    from sqlmodel import Session
    from .. import agent, db
    who = ctx.requester.name or ctx.requester.email
    provider = get_provider(ctx.project.scm_provider)
    label = provider.label
    with Session(db.get_engine()) as session:
        agent.add_message(session, ctx.project.id, chat_id=ctx.chat.id, author_bot_id=ctx.bot.id, turn_id=ctx.turn.id,
                          kind="relogin", content=f"{who}, log opnieuw in om {label} te gebruiken",
                          meta={"user_id": ctx.requester.id, "login": provider.login_path, "label": label})
    return f"De {label}-login van {who} is verlopen of ontbreekt; vraag {who} om opnieuw in te loggen."


async def execute_scm(ctx, name: str, args: dict) -> str | None:
    if name not in SCM_TOOLS:
        return None
    if not scm_enabled(ctx.bot, ctx.project):
        return "fout: deze bot mag geen source control gebruiken, of het project is niet gekoppeld"
    p = ctx.project
    try:
        provider = get_provider(p.scm_provider)
        if name == "link_work_item":
            from sqlmodel import Session
            from .. import db, workitems
            with Session(db.get_engine()) as session:
                chat = session.get(db.Chat, ctx.chat.id)
                w = await workitems.link(session, chat, ctx.requester, args.get("ref", ""), by_bot=ctx.bot)
                return (f"gekoppeld: {workitems.label(w.provider, w.ref)} {w.title} ({w.state}), {w.url}\n"
                        + workitems.prompt(session, ctx.bot, ctx.project, chat.id))
        if name in ("work_item_note", "work_item_report"):
            from sqlmodel import Session
            from .. import db, workitem_report, workitems
            with Session(db.get_engine()) as session:
                chat = session.get(db.Chat, ctx.chat.id)
                if name == "work_item_report":
                    return await workitem_report.report(session, session.get(db.Project, p.id), ctx.requester,
                                                        int(args.get("days") or 7), str(args.get("tag") or ""))
                done = await workitems.add_note(session, chat, ctx.requester, ctx.bot, str(args.get("text") or ""),
                                                str(args.get("ref") or ""))
                return f"notitie geschreven bij {done}"
        if name == "scm_api":
            path = args.get("path", "")
            status, text = await provider.api(ctx.requester.id, p.scm_org, args.get("method", "GET"), path,
                                              args.get("body"))
            from .. import prwatch
            prwatch.note_api_call(ctx, args.get("method", "GET"), path, status, text)
            repo, denied = _repo_of(path, p.scm_org), provider.denied(status)
            if denied == 404 and not repo:  # a 404 outside a repo is usually just a wrong path
                denied = 0
            return f"HTTP {status}\n{text}" + await _hint(ctx, provider, repo, denied)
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
