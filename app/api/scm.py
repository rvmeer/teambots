"""Linking a project to a source-control project of one of the providers in app/scm/base.py."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from .. import access, auth, config, db, events
from ..auth import current_user
from ..scm.base import all_providers, get_provider

router = APIRouter(prefix="/api")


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
            item |= {"linked": github_auth.linked(user.id), "install_url": github_auth.install_url()}
        out.append(item)
    return out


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
    p.scm_provider, p.scm_org, p.scm_project = body.provider, body.org, value
    session.add(p)
    session.commit()
    events.publish(p.id, {"type": "project"})
    return {"ok": True}


@router.delete("/projects/{project_id}/scm")
def unlink(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.owner_project(session, user, project_id)
    p.scm_provider = p.scm_org = p.scm_project = None
    session.add(p)
    session.commit()
    events.publish(p.id, {"type": "project"})
    return {"ok": True}
