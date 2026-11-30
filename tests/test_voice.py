"""Voice (beta): GPT-Live in front of a bot. GPT-Live itself is faked; the bot's turn is real (mock LLM)."""
import asyncio
import base64
import json
from contextlib import asynccontextmanager

import pytest

from sqlmodel import Session, select

from app import db, tools, voice
from tests.helpers import agent_env, make_bot, messages, setup_project, wait_for  # noqa: F401

ORIGIN = {"origin": "http://testserver"}


class FakeLive:
    """Plays GPT-Live: records what the app sends, and sends what the test puts in `out`."""

    def __init__(self):
        self.sent: list[dict] = []
        self.out: asyncio.Queue | None = None

    async def send(self, raw):
        ev = json.loads(raw)
        self.sent.append(ev)
        if ev["type"] == "session.start":
            await self.out.put({"type": "session.started"})
        elif ev["type"] == "session.input_audio.append" and len([e for e in self.sent if "audio" in e]) == 1:
            await self.out.put({"type": "session.output_audio.delta", "audio": base64.b64encode(b"\x01\x00").decode()})
            await self.out.put({"type": "session.input_transcript.delta", "delta": "hoe gaat het"})
            await self.out.put({"type": "session.delegation.created", "delegation": {"id": "del_1", "target": "client"}})
        elif ev["type"] == "session.close":
            await self.out.put({"type": "session.closed"})

    def __aiter__(self):
        return self

    async def __anext__(self):
        ev = await self.out.get()
        if ev is None:
            raise StopAsyncIteration
        return json.dumps(ev)


@pytest.fixture
def live(monkeypatch):
    fake = FakeLive()

    @asynccontextmanager
    async def connect(url, headers):
        fake.url, fake.headers = url, headers
        fake.out = asyncio.Queue()
        yield fake

    monkeypatch.setattr(voice, "_connect", connect)
    monkeypatch.setattr(voice, "TRANSCRIPT_SETTLE", 0.05)
    monkeypatch.setattr(voice, "TRANSCRIPT_MAX", 0.3)
    monkeypatch.setattr(voice, "TURN_POLL", 0.05)
    monkeypatch.setenv("TB_SECRET_TEAMBOTS_VOICE_KEY", "voice-key")
    return fake


def _enable(login, pid, on=True):
    admin = login("admin@ict.nl")
    r = admin.patch(f"/api/admin/projects/{pid}", json={"voice_beta": on})
    assert r.status_code == 200 and r.json()["voice_beta"] is on, r.text


def test_only_admins_turn_voice_on_and_the_project_shows_it(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert a.get(f"/api/projects/{pid}").json()["voice"] == {"enabled": False}
    assert a.patch(f"/api/admin/projects/{pid}", json={"voice_beta": True}).status_code == 403
    _enable(login, pid)
    assert a.get(f"/api/projects/{pid}").json()["voice"] == {"enabled": True}
    admin = login("admin@ict.nl")
    row = next(r for r in admin.get("/api/admin/projects").json() if r["id"] == pid)
    assert row["voice_beta"] is True and row["memory_gb"] == 2  # memory untouched by a voice-only patch


def test_voice_is_refused_when_off_or_for_strangers(login, live):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    bot = make_bot(a, pid)
    stranger = login("x@ict.nl")
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):  # beta off
        with a.websocket_connect(f"/api/chats/{chat}/voice/ws?bot={bot['id']}", headers=ORIGIN) as ws:
            ws.receive_text()
    _enable(login, pid)
    for c, headers in ((stranger, ORIGIN), (a, {"origin": "https://evil.example"})):
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(f"/api/chats/{chat}/voice/ws?bot={bot['id']}", headers=headers) as ws:
                ws.receive_text()


def test_delegation_becomes_a_bot_turn_and_its_answer_is_spoken(login, live, agent_env):  # noqa: F811
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid, name="Dev")
    _enable(login, pid)
    with a.websocket_connect(f"/api/chats/{chat}/voice/ws?bot={bot['id']}", headers=ORIGIN) as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_bytes(b"\x00\x00" * 240)
        assert ws.receive_bytes() == b"\x01\x00"  # GPT-Live's audio goes to the browser as raw PCM
        seen = []
        while "answered" not in seen:
            seen.append(json.loads(ws.receive_text())["type"])
        assert {"heard", "working"} <= set(seen)
        ws.send_text(json.dumps({"type": "stop"}))
    start = live.sent[0]
    assert start["type"] == "session.start" and start["session"]["model"] == voice.MODEL
    assert start["session"]["delegation"] == {"type": "client"} and "Dev" in start["session"]["instructions"]
    assert live.headers == {"api-key": "voice-key"} and live.url.endswith("/openai/v1/live/sessions")
    audio = next(e for e in live.sent if e["type"] == "session.input_audio.append")
    assert base64.b64decode(audio["audio"]) == b"\x00\x00" * 240
    said = next(e for e in live.sent if e["type"] == "session.commentary.append")
    assert said["delegation_id"] == "del_1" and said["content"].startswith("ECHO[gpt-4o]") and "hoe gaat het" in said["content"]
    msgs = messages(a, chat)
    asked = next(m for m in msgs if m["author"]["type"] == "user")
    assert asked["content"] == "@dev hoe gaat het" and asked["meta"]["via"] == {"client": "spraak"}
    with Session(db.get_engine()) as s:
        turn = s.exec(select(db.Turn)).one()
        assert turn.voice and turn.status == "done"


def test_voice_turns_need_no_approval():
    bot = db.Bot(project_id=1, name="Dev", handle="dev", model="gpt-4o")
    with Session(db.get_engine()) as s:
        assert tools.needs_approval(s, bot, 1, "run_command", {"command": "ls"}, 1)  # TB_APPROVALS=1 in the tests
        assert not tools.needs_approval(s, bot, 1, "run_command", {"command": "ls"}, 1, voice=True)


def test_long_answers_are_cut_for_speech():
    assert voice.spoken("") == "De bot gaf geen antwoord."
    long = voice.spoken("woord " * 1000)
    assert len(long) < voice.SPOKEN_LIMIT + 60 and long.endswith("Het volledige antwoord staat in de chat.")


def test_delegation_without_transcript_asks_again(login, live, agent_env):  # noqa: F811
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid, name="Dev")
    _enable(login, pid)
    real_send = live.send

    async def no_transcript(raw):  # GPT-Live delegates but never sends what it heard
        ev = json.loads(raw)
        if ev["type"] == "session.input_audio.append" and not any("audio" in e for e in live.sent):
            live.sent.append(ev)
            await live.out.put({"type": "session.delegation.created", "delegation": {"id": "del_2"}})
            return
        await real_send(raw)
    live.send = no_transcript
    with a.websocket_connect(f"/api/chats/{chat}/voice/ws?bot={bot['id']}", headers=ORIGIN) as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_bytes(b"\x00\x00" * 240)
        wait_for(lambda: any(e["type"] == "session.commentary.append" for e in live.sent), timeout=5)
        ws.send_text(json.dumps({"type": "stop"}))
    said = next(e for e in live.sent if e["type"] == "session.commentary.append")
    assert said["delegation_id"] == "del_2" and "herhalen" in said["content"]
    assert not [m for m in messages(a, chat) if m["author"]["type"] == "user"]  # no empty task for the bot


def test_hangup_phrases_only_in_a_short_last_sentence():
    assert voice.wants_hangup("hang maar op")
    assert voice.wants_hangup("Dank je. Je mag nu ophangen.")
    assert voice.wants_hangup("Oké, stop het gesprek!")
    assert not voice.wants_hangup("Het lijkt erop dat als ik vraag of je wil ophangen, je dat niet zelf kan. Klopt dat")
    assert not voice.wants_hangup("wat is het weer morgen")


def _say(live, monkeypatch, text, delegate):
    """GPT-Live hears `text` after the first audio, and delegates it or not."""
    real_send = live.send

    async def send(raw):
        ev = json.loads(raw)
        if ev["type"] == "session.input_audio.append" and not any("audio" in e for e in live.sent):
            live.sent.append(ev)
            await live.out.put({"type": "session.input_transcript.delta", "delta": text})
            if delegate:
                await live.out.put({"type": "session.delegation.created", "delegation": {"id": "del_h"}})
            return
        await real_send(raw)
    live.send = send
    monkeypatch.setattr(voice, "HANGUP_QUIET", 0.1)
    monkeypatch.setattr(voice, "HANGUP_DELAY", 0.1)


@pytest.mark.parametrize("delegate", [False, True])
def test_saying_hang_up_ends_the_call_after_a_goodbye(login, live, agent_env, monkeypatch, delegate):  # noqa: F811
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid, name="Dev")
    _enable(login, pid)
    _say(live, monkeypatch, "Hang maar op.", delegate)
    with a.websocket_connect(f"/api/chats/{chat}/voice/ws?bot={bot['id']}", headers=ORIGIN) as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_bytes(b"\x00\x00" * 240)
        seen = []
        while "hangup" not in seen:
            seen.append(json.loads(ws.receive_text())["type"])
    bye = [e for e in live.sent if e["type"] == "session.commentary.append"]
    assert len(bye) == 1 and bye[0]["content"] == "Tot ziens!"
    assert bye[0]["delegation_id"] == ("del_h" if delegate else None)
    assert live.sent[-1]["type"] == "session.close"
    assert not [m for m in messages(a, chat) if m["author"]["type"] == "user"]  # no turn for the bot
