"""Logging in to the Copilot CLI for personal bots (besluit 033): per GitHub host, in the person's own computer for
the project (the login volume is per person, so one login holds for all projects). The CLI's device login shows a
code that the person enters at <host>/login/device; TeamBots only starts it and shows the code."""
import asyncio
import shlex

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from .. import access, copilot, db
from ..auth import current_user
from ..sandbox import get_sandbox

router = APIRouter(prefix="/api")
CODE_WAIT_SECONDS = 15  # how long a start waits for the CLI to print its code


def _host_or_404(host: str) -> str:
    if not copilot.enabled() or host not in copilot.hosts():
        raise HTTPException(404, f"Copilot voor {host} staat op deze server niet aan")
    return host


async def _sh(project_id: int, user_id: int, script: str, timeout: float = 30):
    return await get_sandbox().run_personal(project_id, user_id, ["sh", "-c", script], None, {}, timeout)


async def _state(project_id: int, user_id: int, host: str) -> dict:
    home = copilot.home(host)
    st = f"{home}/.teambots-login"
    r = await _sh(project_id, user_id,
                  f"test -f {home}/{copilot.MARKER} && echo LINKED; echo ---; "
                  f"test -f {st}/exit && cat {st}/exit; echo ---; "
                  f"test -s {st}/pid && kill -0 $(cat {st}/pid) 2>/dev/null && echo RUNNING; echo ---; "
                  f"tail -c 2000 {st}/out 2>/dev/null")
    linked, exit_code, running, out = (r.output.split("---\n", 3) + ["", "", "", ""])[:4]
    if "RUNNING" in running:  # the login waits for the code to be entered
        return {"host": host, **copilot.login_state(out, None, False)}
    if "LINKED" in linked:
        return {"host": host, "state": "linked"}
    if exit_code.strip() not in ("", "0"):
        return {"host": host, **copilot.login_state(out, exit_code.strip(), False)}
    return {"host": host, "state": "none"}


@router.get("/projects/{project_id}/copilot")
async def logins(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """Per host: whether this person is logged in to the Copilot CLI, or waiting for a code to be entered."""
    p = access.member_project(session, user, project_id)
    if not copilot.enabled():
        return []
    return [await _state(p.id, user.id, h) for h in copilot.hosts()]


@router.get("/projects/{project_id}/copilot/models")
async def models(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    """The Copilot models for this person's personal bots: per host those of their own plan once logged in there."""
    p = access.member_project(session, user, project_id)
    return [{"name": m, "model": m[len(copilot.PREFIX):], "format": "Copilot"}
            for m in await copilot.models_for(p.id, user.id)]


@router.post("/projects/{project_id}/copilot/{host}/login")
async def start_login(project_id: int, host: str, user: db.User = Depends(current_user),
                      session: Session = Depends(db.get_session)):
    """Starts `copilot login --device-code` in the person's own computer and returns the code to enter."""
    p = access.member_project(session, user, project_id)
    _host_or_404(host)
    copilot.forget(user.id, host)
    home = copilot.home(host)
    await _sh(p.id, user.id, "sh -c " + shlex.quote(copilot.LOGIN_SCRIPT) + " tb-login "
              + " ".join(shlex.quote(a) for a in (home, "" if host == copilot.DEFAULT_HOST else host,
                                                   f"{home}/.teambots-login")))
    state = {}
    for _ in range(CODE_WAIT_SECONDS * 2):
        state = await _state(p.id, user.id, host)
        if state["state"] != "starting":
            break
        await asyncio.sleep(0.5)
    return state


@router.delete("/projects/{project_id}/copilot/{host}/login")
async def logout(project_id: int, host: str, user: db.User = Depends(current_user),
                 session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    _host_or_404(host)
    copilot.forget(user.id, host)
    home = copilot.home(host)
    env = f"COPILOT_HOME={home} COPILOT_AUTO_UPDATE=false" + ("" if host == copilot.DEFAULT_HOST else f" GH_HOST={host}")
    await _sh(p.id, user.id, f"{env} timeout 20 copilot logout >/dev/null 2>&1; "
                             f"rm -rf {home}/{copilot.MARKER} {home}/.teambots-login; true")
    return {"host": host, "state": "none"}
