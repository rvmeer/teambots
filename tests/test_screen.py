"""The project computer's browser and screen: the bots' tools (app/browser.py), the people's API and viewer
websocket (app/api/screen.py) and sandboxd's VNC relay. The browser itself (sandbox/tb-browser) only runs in the
project image; here the sandbox is faked."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import browser, events, tools
from app.api import screen as screen_api
from app.sandbox import ExecResult
from tests.helpers import setup_project

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


class FakeSandbox:
    """Answers `tb-browser call` like the daemon does and keeps the requests."""

    def __init__(self):
        self.requests, self.on, self.files = [], False, {}
        self.tabs, self.shown = {}, None
        self.viewer = []  # bytes the viewer sent upstream

    async def run(self, project_id, argv, stdin, env, timeout):
        assert argv == ["tb-browser", "call"]
        req = json.loads(stdin)
        self.requests.append(req)
        op = req["op"]
        if op == "screen":
            self.on = req["on"]
            answer = {"screen": self.on}
        elif op == "status":
            answer = {"screen": self.on, "shown": self.shown, "tabs": self.tabs}
        elif op == "show":
            self.shown = req.get("show")
            answer = {"shown": self.shown}
        elif op in ("screenshot", "drawio"):
            self.files[req.get("out") or req["path"]] = PNG
            answer = {"path": req.get("out") or req["path"], "url": req.get("url"), "title": "T"}
        elif op == "open" and "unreachable" in req["url"]:
            return ExecResult(json.dumps({"ok": False, "error": "net::ERR_NAME_NOT_RESOLVED"}) + "\n", 0)
        else:
            answer = {"url": req.get("url", "https://example.org/"), "title": "Voorbeeld",
                      "snapshot": "- button \"Inloggen\""}
        return ExecResult(json.dumps({"ok": True, **answer}) + "\n", 0)

    async def read_file(self, project_id, path, shared=False):
        return self.files[path]

    def screen(self, project_id):
        sandbox = self

        class Upstream:
            async def __aenter__(self):
                self.sent = asyncio.Queue()
                await self.sent.put(b"RFB 003.008\n")
                return self

            async def __aexit__(self, *exc):
                return False

            def __aiter__(self):
                return self

            async def __anext__(self):
                return await self.sent.get()

            async def send(self, data):
                sandbox.viewer.append(data)
                await self.sent.put(b"echo:" + data)
        return Upstream()


@pytest.fixture
def fake(monkeypatch):
    sb = FakeSandbox()
    monkeypatch.setattr(screen_api, "get_sandbox", lambda: sb)
    return sb


def _ctx(sb):
    return SimpleNamespace(project=SimpleNamespace(id=5), bot=SimpleNamespace(id=3), chat=SimpleNamespace(id=9),
                           sandbox=sb)


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- the bots' tools

def test_tools_are_offered_with_their_approval():
    names = [d["function"]["name"] for d in browser.BROWSER_DEFINITIONS]
    assert set(names) == browser.BROWSER_TOOLS
    assert tools.approval_policy("drawio_render", {"path": "a.drawio"}) == "never"
    assert tools.approval_policy("browser_screenshot", {}) == "never"
    assert tools.approval_policy("browser_screenshot", {"url": "https://example.org"}) == "default"
    assert tools.approval_policy("browser_open", {"url": "https://example.org"}) == "default"
    assert tools.approval_policy("screen", {"action": "on"}) == "default"


def test_screenshot_returns_the_image_to_the_model():
    sb = FakeSandbox()
    out = run(browser.execute_browser(_ctx(sb), "browser_screenshot",
                                      {"url": "http://localhost:3000", "path": "shots/home.png"}))
    assert isinstance(out, tools.ToolImage) and out.data == PNG and out.media_type == "image/png"
    req = sb.requests[-1]
    assert req["op"] == "screenshot" and req["url"] == "http://localhost:3000" and req["key"] == "bot3-c9"
    assert req["path"] == "shots/home.png"


def test_drawio_render_writes_the_png_next_to_the_diagram():
    sb = FakeSandbox()
    out = run(browser.execute_browser(_ctx(sb), "drawio_render", {"path": "/workspace/docs/arch.drawio"}))
    assert isinstance(out, tools.ToolImage)
    assert sb.requests[-1] == {"op": "drawio", "path": "docs/arch.drawio", "out": "docs/arch.png", "page": 0,
                               "timeout": browser.TIMEOUT}
    assert "moet een .drawio" in run(browser.execute_browser(_ctx(sb), "drawio_render", {"path": "a.png"}))


def test_paths_stay_inside_the_workspace():
    sb = FakeSandbox()
    with pytest.raises(ValueError):
        run(browser.execute_browser(_ctx(sb), "drawio_render", {"path": "../../etc/x.drawio"}))
    assert sb.requests == []


def test_open_click_and_errors_come_back_as_text():
    sb = FakeSandbox()
    text = run(browser.execute_browser(_ctx(sb), "browser_open", {"url": "https://example.org/"}))
    assert "Voorbeeld" in text and 'button "Inloggen"' in text
    run(browser.execute_browser(_ctx(sb), "browser_click", {"text": "Inloggen"}))
    assert sb.requests[-1]["op"] == "click" and sb.requests[-1]["text"] == "Inloggen"
    run(browser.execute_browser(_ctx(sb), "browser_type", {"label": "E-mail", "value": "a@b.nl", "submit": True}))
    assert sb.requests[-1] | {} == {"op": "type", "label": "E-mail", "value": "a@b.nl", "submit": True,
                                    "key": "bot3-c9", "timeout": browser.TIMEOUT}
    assert "ERR_NAME_NOT_RESOLVED" in run(browser.execute_browser(_ctx(sb), "browser_open",
                                                                    {"url": "https://unreachable.invalid"}))
    assert run(browser.execute_browser(_ctx(sb), "list_files", {})) is None


def test_screen_tool_turns_it_on_and_tells_the_project():
    sb = FakeSandbox()
    seen = []
    orig = events.publish
    events.publish = lambda pid, e: seen.append((pid, e))
    try:
        assert "staat aan" in run(browser.execute_browser(_ctx(sb), "screen", {"action": "on"}))
        assert "staat aan" in run(browser.execute_browser(_ctx(sb), "screen", {"action": "status"}))
        assert "staat uit" in run(browser.execute_browser(_ctx(sb), "screen", {"action": "off"}))
    finally:
        events.publish = orig
    assert seen == [(5, {"type": "screen", "on": True}), (5, {"type": "screen", "on": False})]


# ---------------------------------------------------------------- people: API and viewer

def test_members_turn_the_screen_on_and_off(login, fake):
    (a, outsider), pid, _ = setup_project(login, "a@ict.nl", "x@ict.nl")
    outsider.post(f"/api/projects/{pid}/leave")
    assert a.get(f"/api/projects/{pid}/screen").json() == {"on": False, "shown": None, "tabs": [], "viewer": True}
    assert a.post(f"/api/projects/{pid}/screen", json={"on": True}).json() == {"on": True}
    assert a.get(f"/api/projects/{pid}/screen").json()["on"] is True
    assert a.post(f"/api/projects/{pid}/screen", json={"on": False}).json() == {"on": False}
    other = login("y@ict.nl")
    assert other.get(f"/api/projects/{pid}/screen").status_code in (403, 404)
    assert other.post(f"/api/projects/{pid}/screen", json={"on": True}).status_code in (403, 404)
    assert fake.on is False


def test_viewer_relays_vnc_for_members_only(login, fake):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    with a.websocket_connect(f"/api/projects/{pid}/screen/ws", headers={"origin": "http://testserver"}) as ws:
        assert ws.receive_bytes() == b"RFB 003.008\n"
        ws.send_bytes(b"RFB 003.008\n")
        assert ws.receive_bytes() == b"echo:RFB 003.008\n"
    assert fake.viewer == [b"RFB 003.008\n"]

    # another site cannot open it with the user's cookie
    with pytest.raises(WebSocketDisconnect):
        with a.websocket_connect(f"/api/projects/{pid}/screen/ws", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_bytes()
    # nor someone outside the project, nor someone not logged in
    for c in (login("y@ict.nl"), TestClient(a.app)):
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(f"/api/projects/{pid}/screen/ws", headers={"origin": "http://testserver"}) as ws:
                ws.receive_bytes()


def test_without_a_relay_the_status_says_so_and_the_viewer_is_refused(login, fake):
    """TB_SANDBOX=local or docker-direct: the screen runs for the bots, but the app cannot show it. The status tells
    the viewer, so it shows a message instead of reconnecting every two seconds."""
    fake.screen = None
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    a.post(f"/api/projects/{pid}/screen", json={"on": True})
    st = a.get(f"/api/projects/{pid}/screen").json()
    assert st["on"] is True and st["viewer"] is False
    with pytest.raises(WebSocketDisconnect):
        with a.websocket_connect(f"/api/projects/{pid}/screen/ws", headers={"origin": "http://testserver"}) as ws:
            ws.receive_bytes()


# ---------------------------------------------------------------- sandboxd

def test_sandboxd_relays_the_screen_through_docker_exec(monkeypatch):
    import app.sandboxd as sandboxd
    seen = {}

    class Proc:
        returncode = None

        def __init__(self):
            self.stdout = asyncio.StreamReader()
            self.stdout.feed_data(b"RFB 003.008\n")
            self.stdin = SimpleNamespace(write=lambda d: seen.setdefault("in", []).append(d), drain=self._drain)

        async def _drain(self):
            self.stdout.feed_eof()

        def kill(self):
            self.returncode = -9

        async def wait(self):
            return self.returncode

    async def fake_exec(*argv, **kw):
        seen["argv"] = argv
        return Proc()
    monkeypatch.setattr(sandboxd.asyncio, "create_subprocess_exec", fake_exec)
    with TestClient(sandboxd.create_app()) as c:
        with c.websocket_connect("/vnc/7") as ws:
            assert ws.receive_bytes() == b"RFB 003.008\n"
            ws.send_bytes(b"hello")
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/vnc/0") as ws:
                ws.receive_bytes()
    assert seen["argv"] == ("docker", "exec", "-i", "tb-p7", "tb-browser", "vnc-pipe")


# ---------------------------------------------------------------- moving to a new image

def test_restart_moves_the_computer_to_the_new_image(login, fake):
    calls = []

    async def outdated(pid):
        return True

    async def stop(pid):
        calls.append(("stop", pid))

    async def ensure(pid):
        calls.append(("ensure", pid))
    fake.outdated, fake.stop, fake.ensure = outdated, stop, ensure
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert a.get(f"/api/projects/{pid}/computer").json() == {"outdated": True, "busy": False}
    assert a.post(f"/api/projects/{pid}/computer/restart").json() == {"ok": True}
    assert calls == [("stop", pid), ("ensure", pid)]
    other = login("y@ict.nl")
    assert other.post(f"/api/projects/{pid}/computer/restart").status_code in (403, 404)
    assert len(calls) == 2


def test_outdated_computers_move_over_only_when_no_bot_is_busy(login):
    from app import db, idle
    from sqlmodel import Session
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    stopped = []

    class Sb:
        async def outdated(self, p):
            return p == pid

        async def stop(self, p):
            stopped.append(p)
    with Session(db.get_engine()) as s:
        bot = db.Bot(project_id=pid, name="b", handle="b", created_by=1)
        s.add(bot)
        s.commit()
        turn = db.Turn(bot_id=bot.id, chat_id=chat, requested_by=1, status="running")
        s.add(turn)
        s.commit()
        tid = turn.id
    assert run(idle.refresh_outdated_projects(Sb())) == [] and stopped == []
    with Session(db.get_engine()) as s:
        s.get(db.Turn, tid).status = "done"
        s.commit()
    assert run(idle.refresh_outdated_projects(Sb())) == [pid] and stopped == [pid]


def test_people_choose_which_chats_tab_the_screen_shows(login, fake):
    from app import db
    from sqlmodel import Session
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    with Session(db.get_engine()) as s:
        bot = db.Bot(project_id=pid, name="Code", handle="code")
        s.add(bot)
        s.commit()
        bid = bot.id
    key = f"bot{bid}-c{chat}"
    fake.on = True
    fake.tabs = {key: "http://localhost:3000/", "default": "about:blank", f"bot{bid}-c999999": "https://x/"}
    st = a.get(f"/api/projects/{pid}/screen").json()
    assert st["shown"] is None and [t["key"] for t in st["tabs"]] == [key]
    assert st["tabs"][0]["bot"] == "Code" and st["tabs"][0]["chat_id"] == chat
    assert a.post(f"/api/projects/{pid}/screen/show", json={"key": key}).json() == {"shown": key}
    assert a.get(f"/api/projects/{pid}/screen").json()["shown"] == key
    assert a.post(f"/api/projects/{pid}/screen/show", json={"key": None}).json() == {"shown": None}
    assert a.post(f"/api/projects/{pid}/screen/show", json={"key": "../x"}).status_code == 400
    assert login("y@ict.nl").post(f"/api/projects/{pid}/screen/show", json={"key": key}).status_code in (403, 404)


# ---------------------------------------------------------------- the terminal

def _terminal_fake(fake):
    fake.typed = []

    def terminal(project_id, user_id):
        class Upstream:
            async def __aenter__(self):
                self.q = asyncio.Queue()
                await self.q.put(b"$ ")
                return self

            async def __aexit__(self, *exc):
                return False

            def __aiter__(self):
                return self

            async def __anext__(self):
                return await self.q.get()

            async def send(self, data):
                fake.typed.append(data)
                await self.q.put(b"echo")
        return Upstream()
    fake.terminal = terminal


def test_terminal_relays_keys_and_resizes_for_members_only(login, fake):
    from app.api import terminal as terminal_api
    terminal_api.get_sandbox = lambda: fake
    _terminal_fake(fake)
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert a.get(f"/api/projects/{pid}/terminal").json() == {"available": True}
    url = f"/api/projects/{pid}/terminal/ws"
    with a.websocket_connect(url, headers={"origin": "http://testserver"}) as ws:
        assert ws.receive_bytes() == b"$ "
        ws.send_text('{"resize":[100,30]}')
        ws.receive_bytes()
        ws.send_bytes(b"ls\r")
        ws.receive_bytes()
    assert fake.typed == ['{"resize":[100,30]}', b"ls\r"]
    with pytest.raises(WebSocketDisconnect):
        with a.websocket_connect(url, headers={"origin": "https://evil.example"}) as ws:
            ws.receive_bytes()
    for c in (login("y@ict.nl"), TestClient(a.app)):
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(url, headers={"origin": "http://testserver"}) as ws:
                ws.receive_bytes()
    fake.terminal = None
    assert a.get(f"/api/projects/{pid}/terminal").json() == {"available": False}
