"""Voice (beta) websocket: the browser's microphone to GPT-Live and back, for one bot in one chat (app/voice.py)."""
import json
import logging

from fastapi import APIRouter, HTTPException, WebSocket
from sqlmodel import Session

from .. import access, db, voice
from ..auth import current_user
from .screen import _same_origin

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)


@router.websocket("/chats/{chat_id}/voice/ws")
async def voice_ws(ws: WebSocket, chat_id: int, bot: int):
    if not _same_origin(ws):
        await ws.close(1008)
        return
    with Session(db.get_engine()) as session:
        try:
            user = current_user(ws, session)
            c, p = access.member_chat(session, user, chat_id)
        except HTTPException:
            await ws.close(1008)
            return
        b = session.get(db.Bot, bot)
        if not voice.enabled(p) or c.archived_at is not None or b is None or b.project_id != p.id \
                or b.deleted_at is not None or b.disabled_at is not None or not access.may_use_bot(b, user.id):
            await ws.close(1008, "spraak staat niet aan voor dit project")
            return
        instr = voice.instructions(b, p)
        ids = (p.id, c.id, b.id, user.id)
    await ws.accept()
    try:
        async with voice.connect(await voice._headers()) as up:
            relay = voice.Relay(ws, up, *ids)
            await relay.start(instr)
            await relay.run()
    except Exception as e:
        log.warning("voice in chat %s stopped", chat_id, exc_info=True)
        await ws.send_text(json.dumps({"type": "error", "message": f"Spraak gestopt: {e}"}))
    finally:
        try:
            await ws.close()
        except RuntimeError:
            pass
