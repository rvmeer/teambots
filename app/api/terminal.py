"""A terminal in the project computer for people, next to the screen (app/api/screen.py).

The viewer in the browser (xterm.js, /xterm/) talks over the websocket below; the app checks that the user is a member
and passes the bytes on to sandboxd, which runs a tmux session (one per user) in the container on a real pty. Binary
messages are keystrokes and output; a text message {"resize": [cols, rows]} resizes the pty. The tmux session
outlives the tab; `tmux attach -t tb-<user id>` picks it up again, also over SSH.
"""
import asyncio
import logging
import time

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from sqlmodel import Session

from .. import access, db, events
from ..auth import current_user
from ..sandbox import get_sandbox
from .screen import _same_origin

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)


def _has_terminal(sandbox) -> bool:
    """Only a sandbox that relays a pty (sandboxd, DockerSandbox.terminal) can; not TB_SANDBOX=local or docker-direct."""
    return callable(getattr(sandbox, "terminal", None))


@router.get("/projects/{project_id}/terminal")
async def terminal_status(project_id: int, user: db.User = Depends(current_user),
                          session: Session = Depends(db.get_session)):
    """`available` false means the app cannot offer a terminal here, so the button should stay away."""
    access.member_project(session, user, project_id)
    return {"available": _has_terminal(get_sandbox())}


@router.websocket("/projects/{project_id}/terminal/ws")
async def terminal_ws(ws: WebSocket, project_id: int):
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
        user_id, name = user.id, user.name or user.email
    sandbox = get_sandbox()
    if not _has_terminal(sandbox):
        await ws.close(1011, "geen terminal op deze computer")
        return
    await ws.accept()
    started = time.monotonic()
    log.info("project %s: terminal opened by user %s", project_id, user_id)
    events.publish(project_id, {"type": "terminal", "user": name, "open": True})
    try:
        async with sandbox.terminal(project_id, user_id) as upstream:
            await _relay(ws, upstream)
    except Exception:
        log.warning("terminal of project %s: stopped", project_id, exc_info=True)
    finally:
        log.info("project %s: terminal of user %s closed after %.0f s", project_id, user_id, time.monotonic() - started)
        events.publish(project_id, {"type": "terminal", "user": name, "open": False})
        try:
            await ws.close()
        except RuntimeError:
            pass


async def _relay(ws: WebSocket, upstream) -> None:
    """Like the screen's relay, but text (a resize) stays text: sandboxd tells keystrokes and resizes apart by it."""
    async def down():
        async for data in upstream:
            await ws.send_bytes(data if isinstance(data, bytes) else data.encode())

    async def up():
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            data = msg.get("bytes") if msg.get("bytes") is not None else msg.get("text")
            if data:
                await upstream.send(data)

    tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
