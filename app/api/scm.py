"""Linking a project to a source-control project of one of the providers in app/scm/base.py."""
import asyncio

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .. import access, auth, config, db, events, people
from ..auth import current_user
from ..scm.base import all_providers, get_provider
from ..scm.github import AppNotInstalled, GitHubAppRequired
from ..scm import file_prs
from ..workitems import LinkError
from .docs import REPO_DOC
from ..deliverables import clean_path

router = APIRouter(prefix="/api")


@router.get("/projects/{project_id}/scm/file-prs")
async def file_pull_requests(project_id: int, path: str, user: db.User = Depends(current_user),
                             session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    try:
        match = REPO_DOC.fullmatch(clean_path(path))
        if not match:
            raise ValueError("Kies een bestand onder repos/<repo>/")
        if not p.scm_provider:
            raise ValueError("Dit project heeft geen repo-koppeling")
        async with asyncio.timeout(25):
            return await file_prs.for_file(p, user.id, match[1], match[2])
    except auth.ReloginRequired:
        raise HTTPException(401, "relogin")
    except LinkError as e:
        raise HTTPException(502, f"Kon de open PR's niet volledig controleren: {e}")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except (RuntimeError, httpx.HTTPError, TimeoutError) as e:
        raise HTTPException(502, f"Kon de open PR's niet volledig controleren: {e or 'time-out'}")


class LinkIn(BaseModel):
    provider: str = "azure-devops"
    org: str = config.DEVOPS_ORG
    project: str


async def _projects(provider: str, user: db.User, org: str) -> list[str]:
    try:
        p = get_provider(provider)
    except ValueError as e:
        raise HTTPException(400, str(e))
    try:
        return await p.list_projects(user.id, org)
    except auth.ReloginRequired:
        raise HTTPException(401, "relogin")
    except (AppNotInstalled, GitHubAppRequired) as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Kon de {p.label}-projecten niet ophalen: {e}")


@router.get("/scm/providers")
def scm_providers(user: db.User = Depends(current_user)):
    """The providers a project can link to, and whether this person has linked their account where that is
    separate from the Entra sign-in (GitHub)."""
    from .. import github_auth
    out = []
    for p in all_providers():
        if not p.configured:
            continue
        item = {"name": p.name, "label": p.label, "login": p.login_path}
        if p.name == "github":
            account = github_auth.account(user.id)
            item |= {"linked": account is not None, "account": account or "", "install_url": github_auth.install_url()}
        out.append(item)
    return out


@router.get("/scm/github/accounts")
async def github_accounts(user: db.User = Depends(current_user)):
    """Where the TeamBots GitHub App is installed, as this person sees it: the choices for a project link."""
    try:
        return await get_provider("github").accounts(user.id)
    except auth.ReloginRequired:
        raise HTTPException(401, "relogin")
    except GitHubAppRequired as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        raise HTTPException(502, f"Kon de GitHub-installaties niet ophalen: {e}")


@router.get("/scm/projects")
async def scm_projects(org: str = config.DEVOPS_ORG, provider: str = "azure-devops",
                       user: db.User = Depends(current_user)):
    return await _projects(provider, user, org)


@router.put("/projects/{project_id}/scm")
async def link(project_id: int, body: LinkIn, user: db.User = Depends(current_user),
               session: Session = Depends(db.get_session)):
    p = access.owner_project(session, user, project_id)
    try:
        provider = get_provider(body.provider)
        value = await provider.check_link(user.id, body.org, body.project)
    except auth.ReloginRequired:
        raise HTTPException(401, "relogin")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Kon {body.org} niet controleren: {e}")
    if not p.scm_provider:  # a first link turns "Repo's gebruiken" on for the bots already there, as for new ones
        for b in session.exec(select(db.Bot).where(db.Bot.project_id == p.id, db.Bot.deleted_at == None)):  # noqa: E711
            b.scm_enabled = True
            session.add(b)
    p.scm_provider, p.scm_org, p.scm_project = body.provider, body.org, value
    session.add(p)
    session.commit()
    events.publish(p.id, {"type": "project"})
    return {"ok": True}


async def _check_link(p: db.Project, user_id: int) -> dict:
    """Whether the project's link works with this person's own token. ok is None when it cannot be checked."""
    try:
        await get_provider(p.scm_provider).check_link(user_id, p.scm_org, p.scm_project)
    except auth.ReloginRequired:
        return {"ok": None, "relogin": True}
    except ValueError as e:
        return {"ok": False, "message": str(e)}
    except Exception as e:
        return {"ok": None, "message": f"Kon {p.scm_org} niet controleren: {e}"}
    return {"ok": True}


@router.get("/projects/{project_id}/scm/check")
async def check(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """Whether the project's link still works for this person: on GitHub the app may have been removed from the
    account, or a repo from its selection, and then every bot call fails. ok is None when it cannot be checked."""
    p = access.member_project(session, user, project_id)
    if not p.scm_provider:
        return {"ok": None}
    return await _check_link(p, user.id)


@router.get("/projects/{project_id}/scm/members-check")
async def members_check(project_id: int, user: db.User = Depends(current_user),
                        session: Session = Depends(db.get_session)):
    """The same check for every member, each with their own stored token (read-only: the provider's project or
    repo list), so the team sees who cannot reach the linked repo. relogin: TeamBots has no valid token for that
    person, they sign in (again) to TeamBots or link their GitHub account."""
    p = access.member_project(session, user, project_id)
    if not p.scm_provider:
        return {"linked": False, "members": []}
    team = [{"user_id": u.id, "name": u.name, "email": u.email} for u, _ in people.team(session, p.id)]
    results = await asyncio.gather(*(_check_link(p, m["user_id"]) for m in team))
    return {"linked": True, "members": [m | r for m, r in zip(team, results)]}


@router.delete("/projects/{project_id}/scm")
def unlink(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.owner_project(session, user, project_id)
    p.scm_provider = p.scm_org = p.scm_project = None
    session.add(p)
    session.commit()
    events.publish(p.id, {"type": "project"})
    return {"ok": True}
