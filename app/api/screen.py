"""The project computer's screen, for people: turn it on or off and watch or use it in the app.

The screen itself lives in the project computer (sandbox/tb-browser, app/browser.py): off by default, a person or a
bot turns it on when someone has to log in or watch along. The viewer in the browser (noVNC, /novnc/) talks VNC over
the websocket below; the app checks that the user is a member and passes the bytes on to sandboxd, which reaches the
VNC server inside the container (only listening there) with `docker exec`.
"""
import asyncio
import logging
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from pydantic import BaseModel
from sqlmodel import Session

from .. import access, agent, browser, config, db, events, idle
from ..auth import current_user
from ..sandbox import get_sandbox

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)


class ScreenSet(BaseModel):
    on: bool


class ScreenShow(BaseModel):
    key: str | None = None  # a tab from the status; None: follow the tab that acted last


_TAB_KEY = re.compile(r"^bot(\d+)-c(\d+)$")


def _check(answer: dict) -> dict:
    if not answer.get("ok"):
        raise HTTPException(502, f"De projectcomputer reageerde niet: {answer.get('error')}")
    return answer


def _answer(answer: dict) -> dict:
    return {"on": bool(_check(answer).get("screen"))}


def _tabs(session: Session, project_id: int, tabs: dict) -> list[dict]:
    """The bots' tabs (key bot<id>-c<chat>, app/browser.py tab_key) with their chat and bot, for choosing what the
    screen shows. Tabs of chats outside this project or deleted ones are left out."""
    out = []
    for key, url in (tabs or {}).items():
        m = _TAB_KEY.match(key)
        if not m:
            continue
        bot, chat = session.get(db.Bot, int(m[1])), session.get(db.Chat, int(m[2]))
        if bot is None or chat is None or chat.deleted_at is not None or chat.project_id != project_id:
            continue
        out.append({"key": key, "url": url, "chat_id": chat.id, "chat": chat.name, "bot": bot.name})
    return sorted(out, key=lambda t: (t["chat"].lower(), t["bot"].lower()))


def _has_viewer(sandbox) -> bool:
    """Whether the app can show the screen: only a sandbox that relays VNC (sandboxd, DockerSandbox.screen) can.
    Without one (TB_SANDBOX=local or docker-direct) the screen can still run for the bots' screenshots."""
    return callable(getattr(sandbox, "screen", None))


@router.get("/projects/{project_id}/screen")
async def screen_status(project_id: int, user: db.User = Depends(current_user),
                        session: Session = Depends(db.get_session)):
    """The screen's state; `viewer` false means the app cannot show it here, so the viewer should not keep trying."""
    access.member_project(session, user, project_id)
    sandbox = get_sandbox()
    answer = _check(await browser.screen_status(sandbox, project_id))
    return {"on": bool(answer.get("screen")), "shown": answer.get("shown"),
            "tabs": _tabs(session, project_id, answer.get("tabs")), "viewer": _has_viewer(sandbox)}


@router.post("/projects/{project_id}/screen/show")
async def show_on_screen(project_id: int, body: ScreenShow, user: db.User = Depends(current_user),
                         session: Session = Depends(db.get_session)):
    """Choose which chat's tab the screen shows, so bots working in other chats do not take it over."""
    access.member_project(session, user, project_id)
    if body.key is not None and not _TAB_KEY.match(body.key):
        raise HTTPException(400, "Onbekend tabblad")
    answer = _check(await browser.call(get_sandbox(), project_id, {"op": "show", "show": body.key}, 30))
    return {"shown": answer.get("shown")}


@router.get("/projects/{project_id}/computer")
async def computer_status(project_id: int, user: db.User = Depends(current_user),
                          session: Session = Depends(db.get_session)):
    """Whether the project computer runs on an older image, and whether a bot works there now."""
    access.member_project(session, user, project_id)
    try:
        outdated = await get_sandbox().outdated(project_id)
    except Exception:
        outdated = False
    return {"outdated": outdated, "busy": idle.busy(session, project_id)}


@router.post("/projects/{project_id}/computer/restart")
async def restart_computer(project_id: int, user: db.User = Depends(current_user),
                           session: Session = Depends(db.get_session)):
    """Restart the project computer on the current image. Files stay; the bots' running work is stopped."""
    access.member_project(session, user, project_id)
    await agent.stop_project_turns(project_id)
    sandbox = get_sandbox()
    await sandbox.stop(project_id)
    await sandbox.ensure(project_id)
    events.publish(project_id, {"type": "screen", "on": False})
    log.info("project %s: computer restarted by user %s", project_id, user.id)
    return {"ok": True}


@router.post("/projects/{project_id}/screen")
async def set_screen(project_id: int, body: ScreenSet, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    return _answer(await browser.set_screen(get_sandbox(), project_id, body.on))


def _same_origin(ws: WebSocket) -> bool:
    """Browsers send cookies with cross-site websockets too; only our own pages may open one."""
    origin = ws.headers.get("origin")
    if not origin:
        return False
    host = urlsplit(origin).netloc
    return host in (urlsplit(config.PUBLIC_URL).netloc, ws.headers.get("host"))


@router.websocket("/projects/{project_id}/screen/ws")
async def screen_ws(ws: WebSocket, project_id: int):
    if not _same_origin(ws):
        await ws.close(1008)
        return
    with Session(db.get_engine()) as session:
        try:
            user = current_user(ws, session)
            access.member_project(session, user, project_id)
        except HTTPException:
            await ws.close(1008)
            return
    sandbox = get_sandbox()
    if not _has_viewer(sandbox):
        await ws.close(1011, "geen scherm op deze computer")
        return
    await ws.accept()
    try:
        async with sandbox.screen(project_id) as upstream:
            await _relay(ws, upstream)
    except Exception:
        log.warning("screen of project %s: viewer stopped", project_id, exc_info=True)
    finally:
        try:
            await ws.close()
        except RuntimeError:
            pass


async def _relay(ws: WebSocket, upstream) -> None:
    async def down():
        async for data in upstream:
            await ws.send_bytes(data if isinstance(data, bytes) else data.encode())

    async def up():
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            data = msg.get("bytes") or (msg.get("text") or "").encode()
            if data:
                await upstream.send(data)

    tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
