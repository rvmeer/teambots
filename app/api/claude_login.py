"""Logging in to Claude Code on your own Claude subscription for personal bots (besluit 038), in your own computer
for the project (the login volume is per person, so one login holds for all projects). TeamBots starts
`claude setup-token`, shows its sign-in URL, and types the code the person copies from claude.ai into the CLI."""
import asyncio
import re
import shlex

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, SecretStr
from sqlmodel import Session

from .. import access, claude_personal as cp, db
from ..auth import current_user
from ..sandbox import get_sandbox

router = APIRouter(prefix="/api")
URL_WAIT_SECONDS = 20  # how long a start waits for the CLI to print its sign-in URL


class CodeIn(BaseModel):
    code: str


class TokenIn(BaseModel):
    token: SecretStr


def _on_or_404() -> None:
    if not cp.enabled():
        raise HTTPException(404, "Claude op je eigen abonnement staat op deze server niet aan")


def _st() -> str:
    return f"{cp.home()}/.teambots-login"


async def _sh(project_id: int, user_id: int, script: str, stdin: bytes | None = None, timeout: float = 30):
    return await get_sandbox().run_personal(project_id, user_id, ["sh", "-c", script], stdin, {}, timeout)


async def _state(project_id: int, user_id: int) -> dict:
    st = _st()
    r = await _sh(project_id, user_id,
                  f"test -s {cp.token_path()} && echo LINKED; echo ---; "
                  f"test -f {st}/exit && cat {st}/exit; echo ---; "
                  f"test -s {st}/pid && kill -0 $(cat {st}/pid) 2>/dev/null && echo RUNNING; "
                  f"test -f {st}/code_sent && echo SENT; echo ---; "
                  f"tail -c 3000 {st}/out 2>/dev/null")
    linked, exit_code, running, out = (r.output.split("---\n", 3) + ["", "", "", ""])[:4]
    if "RUNNING" in running and not exit_code.strip():
        return cp.login_state(out, None, "SENT" in running)
    if "LINKED" in linked:
        return {"state": "linked"}
    if exit_code.strip() not in ("", "0"):
        return cp.login_state(out, exit_code.strip(), False)
    return {"state": "none"}


@router.get("/projects/{project_id}/claude")
async def login_state(project_id: int, user: db.User = Depends(current_user),
                      session: Session = Depends(db.get_session)):
    """Whether this person is logged in to Claude Code with their own subscription; {"state": "off"} when off."""
    p = access.member_project(session, user, project_id)
    if not cp.enabled():
        return {"state": "off"}
    return await _state(p.id, user.id)


@router.post("/projects/{project_id}/claude/login")
async def start_login(project_id: int, user: db.User = Depends(current_user),
                      session: Session = Depends(db.get_session)):
    """Starts `claude setup-token` in the person's own computer and returns the URL to sign in at."""
    p = access.member_project(session, user, project_id)
    _on_or_404()
    await _sh(p.id, user.id, "sh -c " + shlex.quote(cp.LOGIN_SCRIPT) + " tb-login "
              + " ".join(shlex.quote(a) for a in (cp.home(), _st())))
    state = {}
    for _ in range(URL_WAIT_SECONDS * 2):
        state = await _state(p.id, user.id)
        if state["state"] != "starting":
            break
        await asyncio.sleep(0.5)
    return state


@router.put("/projects/{project_id}/claude/login/token")
async def save_token(project_id: int, body: TokenIn, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    """Import a setup-token made on the person's own computer; never return it or put it in argv."""
    p = access.member_project(session, user, project_id)
    _on_or_404()
    token = body.token.get_secret_value().strip()
    if not re.fullmatch(r"sk-ant-oat\d+-[A-Za-z0-9_-]{20,4096}", token):
        raise HTTPException(400, "Plak het volledige OAuth-token uit claude setup-token (sk-ant-oat…)")
    try:
        if (await _state(p.id, user.id))["state"] in ("starting", "waiting", "checking"):
            raise HTTPException(409, "Annuleer eerst de browserlogin voordat je een setup-token plakt")
        result = await get_sandbox().run_personal(
            p.id, user.id, ["python3", "-c", cp.SAVE_TOKEN, cp.home(), cp.TOKEN_FILE], token.encode(), {}, 30)
    except (RuntimeError, ValueError, OSError, httpx.HTTPError):
        raise HTTPException(502, "Het Claude-token kon niet veilig worden opgeslagen; probeer het opnieuw")
    if result.exit_code:
        raise HTTPException(502, "Het Claude-token kon niet veilig worden opgeslagen; probeer het opnieuw")
    return {"state": "linked"}


@router.post("/projects/{project_id}/claude/login/code")
async def send_code(project_id: int, body: CodeIn, user: db.User = Depends(current_user),
                    session: Session = Depends(db.get_session)):
    """The code claude.ai shows after signing in; the login types it into the CLI, which then makes the token."""
    p = access.member_project(session, user, project_id)
    _on_or_404()
    code = body.code.strip()
    if not cp.valid_code(code):
        raise HTTPException(400, "Dat lijkt geen code van claude.ai; kopieer de hele code")
    if (await _state(p.id, user.id))["state"] != "waiting":
        raise HTTPException(409, "Er loopt geen login die op een code wacht; begin opnieuw met Inloggen")
    st = _st()
    await _sh(p.id, user.id, f"umask 077 && cat > {st}/code.tmp && mv {st}/code.tmp {st}/code", code.encode())
    state = {}
    for _ in range(URL_WAIT_SECONDS * 2):
        state = await _state(p.id, user.id)
        if state["state"] not in ("waiting", "checking"):
            break
        await asyncio.sleep(0.5)
    return state


@router.delete("/projects/{project_id}/claude/login")
async def logout(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    p = access.member_project(session, user, project_id)
    _on_or_404()
    st = _st()
    await _sh(p.id, user.id, f"test -s {st}/pid && kill $(cat {st}/pid) 2>/dev/null; "
                             f"rm -rf {cp.token_path()} {st}; true")
    return {"state": "none"}
