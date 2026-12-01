"""Project overview for owners and admins: members, bots, model costs, and from the linked Azure DevOps or GitHub
the repos, pipeline runs (with a link to their log) and open work items or issues.

The provider part is read with the token of whoever looks, like the pull requests in v1: someone without access
there sees that per part, not someone else's data. Costs come from usage.py and start with this feature."""
import asyncio
import json
import logging
from datetime import timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import String, case, cast, func
from sqlmodel import Session, select

from .. import access, db
from ..admins import is_admin
from ..auth import ReloginRequired, current_user

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)

RUNS_MAX = 15
ISSUES_MAX = 25
REPOS_MAX = 10  # GitHub: runs and issues are read per repo


def overview_project(session: Session, user: db.User, project_id: int) -> db.Project:
    """Owners of the project, and admins for every project (archived too)."""
    if is_admin(user.email):
        p = session.get(db.Project, project_id)
        if p is None:
            raise HTTPException(404, "Project niet gevonden")
        return p
    return access.owner_project(session, user, project_id)


def _month_start(t):
    return t.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _sums(session: Session, where: list, group=None) -> list:
    cols = [func.count(db.Usage.id), func.coalesce(func.sum(db.Usage.input_tokens), 0),
            func.coalesce(func.sum(db.Usage.output_tokens), 0), func.coalesce(func.sum(db.Usage.cost_usd), 0.0),
            func.coalesce(func.sum(case((db.Usage.cost_usd == None, 1), else_=0)), 0)]  # noqa: E711
    q = select(*([group] if group is not None else []), *cols).where(*where)
    if group is not None:
        q = q.group_by(group)
    return session.exec(q).all()


def _cost(row) -> dict:
    """calls, tokens and USD of one sum row (without its group column)."""
    calls, inp, out, usd, unpriced = row
    return {"calls": int(calls or 0), "input_tokens": int(inp or 0), "output_tokens": int(out or 0),
            "cost_usd": round(float(usd or 0), 6), "unpriced_calls": int(unpriced or 0)}


def costs_data(session: Session, project_id: int) -> dict:
    now = db.now()
    this_month = _month_start(now)
    last_month = _month_start(this_month - timedelta(days=1))
    base = [db.Usage.project_id == project_id]
    first = session.exec(select(func.min(db.Usage.created_at)).where(*base)).one()
    month = func.substr(cast(db.Usage.created_at, String), 1, 7)  # 'YYYY-MM' in SQLite and Postgres
    return {
        "since": db.iso_z(first),
        "this_month": _cost(_sums(session, base + [db.Usage.created_at >= this_month])[0]),
        "last_month": _cost(_sums(session, base + [db.Usage.created_at >= last_month,
                                                   db.Usage.created_at < this_month])[0]),
        "total": _cost(_sums(session, base)[0]),
        "per_month": [{"month": r[0], **_cost(r[1:])} for r in _sums(session, base, month)][-12:],
        "per_model": sorted(({"model": r[0], **_cost(r[1:])} for r in _sums(session, base, db.Usage.model)),
                            key=lambda m: -m["cost_usd"]),
        "_per_bot": {r[0]: _cost(r[1:]) for r in _sums(session, base, db.Usage.bot_id)},
    }


@router.get("/projects/{project_id}/overview")
def overview(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = overview_project(session, user, project_id)
    members = session.exec(select(db.Membership, db.User).join(db.User, db.User.id == db.Membership.user_id).where(
        db.Membership.project_id == p.id, db.Membership.removed_at == None)  # noqa: E711
        .order_by(db.Membership.id)).all()
    costs = costs_data(session, p.id)
    per_bot = costs.pop("_per_bot")
    chats = select(db.Chat.id).where(db.Chat.project_id == p.id)
    turns = dict(session.exec(select(db.Turn.bot_id, func.count(db.Turn.id)).where(db.Turn.chat_id.in_(chats))
                              .group_by(db.Turn.bot_id)).all())
    last = dict(session.exec(select(db.Turn.bot_id, func.max(db.Turn.created_at)).where(db.Turn.chat_id.in_(chats))
                             .group_by(db.Turn.bot_id)).all())
    bots = session.exec(select(db.Bot).where(db.Bot.project_id == p.id).order_by(db.Bot.id)).all()
    empty = _cost((0, 0, 0, 0.0, 0))
    return {
        "generated_at": db.iso_z(db.now()),
        "project": {"id": p.id, "name": p.name, "description": p.description, "archived": p.archived_at is not None,
                    "created_at": db.iso_z(p.created_at), "last_used_at": db.iso_z(p.last_used_at),
                    "memory_gb": p.memory_gb, "scm_provider": p.scm_provider, "scm_org": p.scm_org,
                    "scm_project": p.scm_project},
        "members": [{"user_id": u.id, "name": u.name, "email": u.email, "handle": m.handle,
                     "role": "owner" if m.role == "owner" else "member"} for m, u in members],
        "bots": [{"id": b.id, "name": b.name, "handle": b.handle, "kind": b.kind, "model": b.model,
                  "deleted": b.deleted_at is not None, "disabled": b.disabled_at is not None, "turns": int(turns.get(b.id, 0)),
                  "last_turn_at": db.iso_z(last.get(b.id)), **per_bot.get(b.id, empty)}
                 for b in bots if b.deleted_at is None or b.id in per_bot or b.id in turns],
        "costs": costs,
    }


# --- Azure DevOps / GitHub, with the viewer's own token ---

class _Denied(Exception):
    pass


async def _get(p: db.Project, user: db.User, path: str, method: str = "GET", body=None):
    from ..scm.base import get_provider
    provider = get_provider(p.scm_provider)
    try:
        if p.scm_provider == "azure-devops":
            code, text = await provider._request(user.id, p.scm_org, method, path, body)
        else:
            code, text = await provider._request(user.id, method, path, body)
    except ReloginRequired:
        raise _Denied(f"Log opnieuw in bij {provider.label} in TeamBots; je token is verlopen")
    except ValueError as e:
        raise _Denied(str(e))
    if code in (401, 403):
        raise _Denied(f"{provider.label} weigert de toegang met jouw account")
    if code == 404:
        raise _Denied("Niet gevonden (of geen toegang)")
    if code != 200:
        raise _Denied(f"{provider.label} gaf HTTP {code}")
    return json.loads(text)


async def _part(fn) -> dict:
    """One part of the provider overview; a failure stays in that part."""
    try:
        return {"items": await fn()}
    except _Denied as e:
        return {"items": [], "error": str(e)}
    except Exception:
        log.exception("project overview part failed")
        return {"items": [], "error": "Ophalen mislukt"}


def _ado_web(p: db.Project) -> str:
    return f"https://dev.azure.com/{quote(p.scm_org)}/{quote(p.scm_project)}"


async def _ado_repos(p, user):
    data = await _get(p, user, f"{quote(p.scm_project)}/_apis/git/repositories")
    return sorted(({"name": r.get("name", ""), "default_branch": (r.get("defaultBranch") or "").removeprefix(
        "refs/heads/"), "url": r.get("webUrl", "")} for r in data.get("value", []) if not r.get("isDisabled")),
        key=lambda r: r["name"].lower())


async def _ado_runs(p, user):
    data = await _get(p, user, f"{quote(p.scm_project)}/_apis/build/builds?$top={RUNS_MAX}"
                               "&queryOrder=queueTimeDescending")
    web = _ado_web(p)
    return [{"id": b.get("id"), "pipeline": (b.get("definition") or {}).get("name", ""),
             "number": b.get("buildNumber", ""), "status": b.get("status", ""), "result": b.get("result") or "",
             "branch": (b.get("sourceBranch") or "").removeprefix("refs/heads/"),
             "by": (b.get("requestedFor") or {}).get("displayName", ""), "reason": b.get("reason", ""),
             "started_at": b.get("startTime") or b.get("queueTime"), "finished_at": b.get("finishTime"),
             "url": f"{web}/_build/results?buildId={b.get('id')}",
             "log_url": f"{web}/_build/results?buildId={b.get('id')}&view=logs"} for b in data.get("value", [])]


async def _ado_issues(p, user):
    wiql = {"query": "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project AND [System.State] "
                     "NOT IN ('Closed', 'Done', 'Removed', 'Resolved', 'Completed') "
                     "ORDER BY [System.ChangedDate] DESC"}
    found = await _get(p, user, f"{quote(p.scm_project)}/_apis/wit/wiql?$top={ISSUES_MAX}", "POST", wiql)
    ids = [w["id"] for w in found.get("workItems", [])][:ISSUES_MAX]
    if not ids:
        return []
    fields = "System.Id,System.Title,System.State,System.WorkItemType,System.AssignedTo,System.ChangedDate"
    data = await _get(p, user, f"_apis/wit/workitems?ids={','.join(map(str, ids))}&fields={fields}")
    order = {i: n for n, i in enumerate(ids)}
    out = []
    for w in sorted(data.get("value", []), key=lambda w: order.get(w.get("id"), 0)):
        f = w.get("fields") or {}
        out.append({"id": w.get("id"), "title": f.get("System.Title", ""), "state": f.get("System.State", ""),
                    "type": f.get("System.WorkItemType", ""),
                    "assigned_to": (f.get("System.AssignedTo") or {}).get("displayName", ""),
                    "updated_at": f.get("System.ChangedDate"), "url": f"{_ado_web(p)}/_workitems/edit/{w.get('id')}"})
    return out


def _gh_repos(p) -> list[str]:
    from ..scm.base import get_provider
    return (get_provider("github").repos(p.scm_project) or [])[:REPOS_MAX]


async def _gh_repo_list(p, user):
    out = []
    for r in _gh_repos(p):
        data = await _get(p, user, f"repos/{p.scm_org}/{r}")
        out.append({"name": data.get("name", r), "default_branch": data.get("default_branch", ""),
                    "url": data.get("html_url", "")})
    return out


async def _gh_runs(p, user):
    runs = []
    for r in _gh_repos(p):
        data = await _get(p, user, f"repos/{p.scm_org}/{r}/actions/runs?per_page={RUNS_MAX}")
        runs += [{"id": w.get("id"), "pipeline": f"{r}: {w.get('name', '')}", "number": str(w.get("run_number", "")),
                  "status": w.get("status", ""), "result": w.get("conclusion") or "", "branch": w.get("head_branch", ""),
                  "by": (w.get("actor") or {}).get("login", ""), "reason": w.get("event", ""),
                  "started_at": w.get("run_started_at") or w.get("created_at"), "finished_at": w.get("updated_at")
                  if w.get("status") == "completed" else None,
                  "url": w.get("html_url", ""), "log_url": w.get("html_url", "")}
                 for w in data.get("workflow_runs", [])]
    return sorted(runs, key=lambda w: w["started_at"] or "", reverse=True)[:RUNS_MAX]


async def _gh_issues(p, user):
    issues = []
    for r in _gh_repos(p):
        data = await _get(p, user, f"repos/{p.scm_org}/{r}/issues?state=open&sort=updated&per_page={ISSUES_MAX}")
        issues += [{"id": i.get("number"), "title": f"{r}#{i.get('number')} {i.get('title', '')}",
                    "state": i.get("state", ""), "type": "issue",
                    "assigned_to": ", ".join(a.get("login", "") for a in i.get("assignees") or []),
                    "updated_at": i.get("updated_at"), "url": i.get("html_url", "")}
                   for i in data if "pull_request" not in i]
    return sorted(issues, key=lambda i: i["updated_at"] or "", reverse=True)[:ISSUES_MAX]


@router.get("/projects/{project_id}/overview/scm")
async def overview_scm(project_id: int, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    p = overview_project(session, user, project_id)
    if not p.scm_provider or not p.scm_org or not p.scm_project:
        return {"provider": None}
    if p.scm_provider == "azure-devops":
        repos, runs, issues = await asyncio.gather(_part(lambda: _ado_repos(p, user)), _part(lambda: _ado_runs(p, user)),
                                                   _part(lambda: _ado_issues(p, user)))
        web = _ado_web(p)
    else:
        repos, runs, issues = await asyncio.gather(_part(lambda: _gh_repo_list(p, user)),
                                                   _part(lambda: _gh_runs(p, user)), _part(lambda: _gh_issues(p, user)))
        web = f"https://github.com/{quote(p.scm_org)}"
    return {"provider": p.scm_provider, "org": p.scm_org, "project": p.scm_project, "url": web,
            "repos": repos, "runs": runs, "issues": issues}
