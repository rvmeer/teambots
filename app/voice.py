"""Voice (beta): talk to a bot in a chat through GPT-Live, a full-duplex speech model on Azure OpenAI.

The browser streams microphone audio (raw PCM16, 24 kHz, mono) over a websocket to the app; the app relays it to
GPT-Live and the audio GPT-Live speaks back to the browser. GPT-Live does the listening, talking and turn-taking
itself. When something needs the bot (a question, a task) it delegates: the app posts what the person said as their
message in the chat, starts a normal turn of the bot (marked `voice`, so without approval cards) and, when the turn
is done, gives the bot's answer back to GPT-Live (`session.commentary.append`), which says it. So the bot's own
model, tools and chat history are the backend; there is no extra model in between.

An admin turns it on per project (Project.voice_beta). TB_VOICE_ENDPOINT (default the Foundry resource) must have a
deployment TB_VOICE_MODEL (default gpt-live-1). Auth: Key Vault secret `teambots-voice-key` when set, else the
managed identity.
"""
import asyncio
import base64
import json
import logging
import os
import re
from typing import Optional

from sqlmodel import Session, select

from . import agent, config, db, llm

log = logging.getLogger(__name__)

MODEL = os.environ.get("TB_VOICE_MODEL", "gpt-live-1")
ENDPOINT = (os.environ.get("TB_VOICE_ENDPOINT") or config.FOUNDRY_ENDPOINT).rstrip("/")
VOICE = os.environ.get("TB_VOICE_VOICE", "marin")
TRANSCRIPT_SETTLE = 0.8   # seconds: the last words of the person arrive just after the delegation event
TRANSCRIPT_MAX = 4.0     # seconds to wait at most for that transcript
# Hanging up by voice. GPT-Live takes no function tools with client delegation, so the app listens itself: a short
# last sentence like "hang maar op" ends the call, after GPT-Live has said goodbye.
HANGUP = re.compile(r"\b(hang (maar |nu |jij |je )?(maar )?op|ophangen|(stop|beëindig|beeindig) (het|dit|ons) gesprek|"
                    r"gesprek (beëindigen|beeindigen|stoppen)|hang up|end the call)\b", re.I)
HANGUP_MAX_WORDS = 8     # a longer sentence that mentions hanging up is about it, not a request
HANGUP_QUIET = 1.2       # seconds without new words before the last sentence counts as finished
HANGUP_DELAY = 3.0       # seconds for the goodbye before the line closes
TURN_POLL = 0.5
TURN_TIMEOUT = 15 * 60
QUIET_EVENTS = {"session.usage.updated", "session.updated", "session.commentary.appended"}
SPOKEN_LIMIT = 1800       # characters; one commentary event takes up to 500 tokens
_connect = None           # replaced in tests: async context manager factory (url, headers) -> websocket


def url() -> str:
    host = ENDPOINT.replace("https://", "wss://").replace("http://", "ws://")
    return f"{host}/openai/v1/live/sessions"


async def _headers() -> dict:
    from . import settings
    from .secrets import get_secret
    if settings.foundry_blocked():  # also with its own key: it is the same Foundry resource
        raise llm.FoundryBlocked()
    try:
        key = get_secret("teambots-voice-key")
    except Exception:
        key = ""
    if key:
        return {"api-key": key}
    return await llm._auth_headers("api-key")


def instructions(bot: db.Bot, project: db.Project) -> str:
    about = f" ({bot.description})" if getattr(bot, "description", "") else ""
    return (f"Je bent de stem van {bot.name}{about}, een bot in het TeamBots-project {project.name}. "
            "Spreek Nederlands, tenzij de gebruiker een andere taal spreekt. Houd het kort en natuurlijk, zoals aan "
            "de telefoon. Zelf doe je alleen begroeten, doorvragen en kort bevestigen. Delegeer elke vraag, opdracht "
            "of iets dat je moet opzoeken of uitvoeren; zeg dan kort dat je ermee bezig bent. Als het resultaat "
            "binnenkomt, vat je het samen in gesproken taal: geen opmaak, geen lijstjes, geen code voorlezen. "
            "Verzin zelf geen antwoorden op inhoudelijke vragen. Wil de gebruiker ophangen of het gesprek stoppen, "
            "zeg dan alleen kort gedag; de app hangt daarna zelf op.")


def wants_hangup(heard: str) -> bool:
    """The last sentence the person said asks to end the call ("hang maar op", "stop het gesprek")."""
    sentences = [x.strip() for x in re.split(r"[.?!]+", heard or "") if x.strip()]
    last = sentences[-1] if sentences else ""
    return bool(last) and len(last.split()) <= HANGUP_MAX_WORDS and bool(HANGUP.search(last))


def spoken(text: str) -> str:
    text = (text or "").strip() or "De bot gaf geen antwoord."
    if len(text) > SPOKEN_LIMIT:
        text = text[:SPOKEN_LIMIT].rsplit(" ", 1)[0] + " … Het volledige antwoord staat in de chat."
    return text


def start_voice_turn(session: Session, project: db.Project, bot: db.Bot, user: db.User, chat_id: int,
                     text: str) -> db.Turn:
    """What the person said becomes their message to the bot, and the bot starts a turn without approvals."""
    m = agent.add_message(session, project.id, chat_id=chat_id, author_user_id=user.id, kind="text",
                          content=f"@{bot.handle} {text}", meta={"via": {"client": "spraak"}})
    return agent.start_turn(session, project, bot, m, voice=True)


async def wait_for_answer(turn_id: int, timeout: float = TURN_TIMEOUT) -> str:
    """The bot's last text message of the turn, once the turn has ended."""
    waited = 0.0
    while waited < timeout:
        with Session(db.get_engine()) as session:
            turn = session.get(db.Turn, turn_id)
            if turn.status in ("done", "stopped", "error"):
                msgs = session.exec(select(db.Message).where(
                    db.Message.turn_id == turn_id, db.Message.kind.in_(("text", "error")))
                    .order_by(db.Message.id)).all()
                if turn.status == "stopped" and not msgs:
                    return "De bot is gestopt."
                return msgs[-1].content if msgs else ""
        await asyncio.sleep(TURN_POLL)
        waited += TURN_POLL
    return "Dit duurt langer dan verwacht; het antwoord komt in de chat."


class Relay:
    """One voice conversation: a browser websocket on one side, GPT-Live on the other."""

    def __init__(self, browser, upstream, project_id: int, chat_id: int, bot_id: int, user_id: int):
        self.browser, self.up = browser, upstream
        self.project_id, self.chat_id, self.bot_id, self.user_id = project_id, chat_id, bot_id, user_id
        self.heard = ""         # what the person said since the last delegation
        self.tasks: set[asyncio.Task] = set()
        # For the log line at the end: how many events of each type came from GPT-Live, and how much audio went in.
        self.counts: dict[str, int] = {}
        self.audio_in = 0
        self.done = asyncio.Event()  # set when the call ends from this side (hanging up by voice)
        self.hanging_up = False
        self._quiet: Optional[asyncio.Task] = None

    async def send_browser(self, event: dict) -> None:
        try:
            await self.browser.send_text(json.dumps(event))
        except Exception:
            pass

    async def start(self, instr: str) -> None:
        await self.up.send(json.dumps({"type": "session.start", "session": {
            "model": MODEL, "instructions": instr, "audio": {"output": {"voice": VOICE}},
            "delegation": {"type": "client"}}}))

    async def from_browser(self) -> None:
        while True:
            msg = await self.browser.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes"):
                self.audio_in += len(msg["bytes"])
                await self.up.send(json.dumps({"type": "session.input_audio.append",
                                               "audio": base64.b64encode(msg["bytes"]).decode()}))
            elif msg.get("text") and json.loads(msg["text"]).get("type") == "stop":
                return

    async def from_upstream(self) -> None:
        async for raw in self.up:
            ev = json.loads(raw)
            t = ev.get("type", "")
            self.counts[t] = self.counts.get(t, 0) + 1
            if t == "session.output_audio.delta":
                await self.browser.send_bytes(base64.b64decode(ev.get("audio") or ev.get("delta") or ""))
            elif t == "session.input_transcript.delta":
                self.heard += ev.get("delta", "")
                await self.send_browser({"type": "heard", "delta": ev.get("delta", "")})
                if self._quiet:
                    self._quiet.cancel()
                self._quiet = asyncio.create_task(self.check_hangup())
            elif t == "session.output_transcript.delta":
                await self.send_browser({"type": "said", "delta": ev.get("delta", "")})
            elif t == "session.started":
                await self.send_browser({"type": "ready"})
            elif t == "session.delegation.created":
                task = asyncio.create_task(self.delegate(ev["delegation"]["id"]))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)
            elif t == "session.closed":
                return
            elif "error" in t:
                log.warning("voice: %s", ev)
                await self.send_browser({"type": "error", "message": (ev.get("error") or {}).get("message", t)})
            elif self.counts[t] == 1 and t not in QUIET_EVENTS:
                log.info("voice: unhandled GPT-Live event %s: %s", t, json.dumps(ev)[:500])

    async def check_hangup(self) -> None:
        await asyncio.sleep(HANGUP_QUIET)
        if wants_hangup(self.heard):
            await self.hangup()

    async def hangup(self, delegation_id: Optional[str] = None) -> None:
        """Say goodbye, then end the call as the Ophangen button does."""
        if self.hanging_up:
            return
        self.hanging_up, self.heard = True, ""
        log.info("voice: hung up by voice (chat %s)", self.chat_id)
        await self.up.send(json.dumps({"type": "session.commentary.append", "delegation_id": delegation_id,
                                       "content": "Tot ziens!"}))
        await asyncio.sleep(HANGUP_DELAY)
        await self.send_browser({"type": "hangup"})
        self.done.set()

    async def delegate(self, delegation_id: str) -> None:
        # The transcript of what the person said trails the delegation event: wait until it stops growing.
        await asyncio.sleep(TRANSCRIPT_SETTLE)
        waited, last = TRANSCRIPT_SETTLE, None
        while waited < TRANSCRIPT_MAX and (not self.heard.strip() or self.heard != last):
            last = self.heard
            await asyncio.sleep(TRANSCRIPT_SETTLE / 2)
            waited += TRANSCRIPT_SETTLE / 2
        if self.hanging_up or wants_hangup(self.heard):
            await self.hangup(delegation_id)
            return
        text, self.heard = self.heard.strip(), ""
        if not text:  # no transcript at all: ask again instead of giving the bot an empty task
            log.info("voice: delegation without a transcript (chat %s)", self.chat_id)
            await self.up.send(json.dumps({"type": "session.commentary.append", "delegation_id": delegation_id,
                                           "content": "Ik heb de vraag niet goed verstaan. Kun je hem herhalen?"}))
            return
        with Session(db.get_engine()) as session:
            project, bot = session.get(db.Project, self.project_id), session.get(db.Bot, self.bot_id)
            user = session.get(db.User, self.user_id)
            turn = start_voice_turn(session, project, bot, user, self.chat_id, text)
            turn_id = turn.id
        await self.send_browser({"type": "working"})
        answer = await wait_for_answer(turn_id)
        await self.up.send(json.dumps({"type": "session.commentary.append", "delegation_id": delegation_id,
                                       "content": spoken(answer)}))
        await self.send_browser({"type": "answered"})

    async def run(self) -> None:
        a, b = asyncio.create_task(self.from_browser()), asyncio.create_task(self.from_upstream())
        c = asyncio.create_task(self.done.wait())
        try:
            await asyncio.wait([a, b, c], return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (a, b, c):
                t.cancel()
            if self._quiet:
                self._quiet.cancel()
            try:
                await self.up.send(json.dumps({"type": "session.close"}))
            except Exception:
                pass
            # Turns already started keep running; their answers land in the chat.
            log.info("voice session ended (chat %s, bot %s): %.1f s audio in, events %s", self.chat_id, self.bot_id,
                     self.audio_in / 48000, self.counts)


def connect(headers: dict):
    if _connect is not None:
        return _connect(url(), headers)
    import websockets
    return websockets.connect(url(), additional_headers=headers, max_size=None, open_timeout=20)


def enabled(project: Optional[db.Project]) -> bool:
    return bool(project and project.voice_beta)
