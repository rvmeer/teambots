"""Waking a bot when its pull request is merged or its build fails (app/prwatch.py)."""
import json
from urllib.parse import unquote

import httpx
import pytest
from sqlmodel import Session, select

from app import auth, config, db, prwatch
from app.scm import azure_devops
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401
from tests.test_workitems import _set_scm

PR_PATH = "Center of Innovation/_apis/git/repositories/teambots/pullrequests"


class FakeAdo:
    def __init__(self):
        self.prs: dict[int, dict] = {}
        self.builds: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        if path.endswith("/repositories/teambots/pullrequests") and request.method == "POST":
            pr = {"repository": {"id": "r1", "name": "teambots"}, "pullRequestId": 41, "status": "active",
                  **json.loads(request.content)}
            self.prs[41] = pr
            return httpx.Response(201, json=pr)
        if "/_apis/git/pullrequests/" in path:
            pr = self.prs.get(int(path.rsplit("/", 1)[-1]))
            return httpx.Response(200, json=pr) if pr else httpx.Response(404)
        if path.endswith("/_apis/build/builds"):
            branch = request.url.params.get("branchName", "")
            return httpx.Response(200, json={"value": [b for b in self.builds if b["branch"] == branch][-1:]})
        return httpx.Response(404)


@pytest.fixture
def ado(monkeypatch):
    fake = FakeAdo()
    monkeypatch.setenv("TB_DEVOPS_BASE_URL", "http://devops/")
    monkeypatch.setattr(azure_devops, "_transport", httpx.MockTransport(fake.handler))
    monkeypatch.setattr(auth, "get_devops_token", lambda uid: f"token-{uid}")
    monkeypatch.setattr(prwatch, "CLAIM_SECONDS", 0)
    monkeypatch.setattr(config, "APPROVALS", False)  # scm writes would wait for an approval card
    return fake


def _round(c):
    """One round on the app's own event loop, where the turns it starts run (as in the app)."""
    return c.portal.call(prwatch.check_all)


def _wakes(c, chat):
    return [m for m in messages(c, chat) if (m.get("meta") or {}).get("pr_watch")]


def _watches():
    with Session(db.get_engine()) as s:
        return s.exec(select(db.PrWatch)).all()


def _live(chat):
    with Session(db.get_engine()) as s:
        return s.exec(select(db.Turn).where(db.Turn.chat_id == chat, db.Turn.status.in_(db.LIVE_TURN))).all()


def _bot_creates_pr(a, pid, chat, ado):
    _set_scm(pid)
    make_bot(a, pid, scm_enabled=True, auto_approve=True)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "scm_api", method="POST", path=PR_PATH, body={"title": "Fix", "sourceRefName": "refs/heads/x"})})
    wait_for(lambda: bot_texts(a, chat))
    wait_for(lambda: not _live(chat))
    (w,) = _watches()
    assert (w.pr_id, w.repo, w.chat_id, w.done_at) == (41, "teambots", chat, None)
    assert w.url.endswith("/_git/teambots/pullrequest/41")


def test_bot_is_woken_once_when_its_pr_is_merged(login, ado, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _bot_creates_pr(a, pid, chat, ado)
    _round(a)
    assert _wakes(a, chat) == []  # still open, build not failed: nothing to say
    ado.prs[41]["status"] = "completed"
    _round(a)
    (wake,) = _wakes(a, chat)
    assert wake["content"].startswith("@dev [PR 41 (teambots)](") and "gemerged" in wake["content"]
    assert wake["meta"]["pr_watch"]["event"] == "merged"
    notes = a.get(f"/api/chats/{chat}/settings").json()  # the merge is in the chat's notes (chat_notes.py)
    assert notes["notes"].startswith("- [PR 41 (teambots)](") and "gemerged" in notes["notes"]
    wait_for(lambda: len(bot_texts(a, chat)) == 2 and not _live(chat))  # the bot started on the wake-up
    _round(a)
    assert len(_wakes(a, chat)) == 1 and _watches()[0].done_at is not None


def test_failed_build_wakes_once_per_build_and_abandoned_stops(login, ado, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _bot_creates_pr(a, pid, chat, ado)
    ado.builds.append({"id": 7, "buildNumber": "20261130.1", "branch": "refs/pull/41/merge", "status": "completed",
                       "result": "failed", "_links": {"web": {"href": "http://devops/build/7"}}})
    _round(a)
    (wake,) = _wakes(a, chat)
    assert "mislukt" in wake["content"] and "http://devops/build/7" in wake["content"]
    wait_for(lambda: len(bot_texts(a, chat)) == 2 and not _live(chat))
    _round(a)
    assert len(_wakes(a, chat)) == 1  # the same build is reported once
    ado.prs[41]["status"] = "abandoned"
    _round(a)
    assert len(_wakes(a, chat)) == 1 and _watches()[0].done_at is not None


def test_wake_waits_while_the_bot_is_busy_in_that_chat(login, ado, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _bot_creates_pr(a, pid, chat, ado)
    ado.prs[41]["status"] = "completed"
    with Session(db.get_engine()) as s:
        bot = s.exec(select(db.Bot).where(db.Bot.project_id == pid)).first()
        busy = db.Turn(bot_id=bot.id, chat_id=chat, requested_by=1, status="running")
        s.add(busy)
        s.commit()
        s.refresh(busy)
    _round(a)
    assert _wakes(a, chat) == [] and _watches()[0].done_at is None
    with Session(db.get_engine()) as s:
        t = s.get(db.Turn, busy.id)
        t.status = "done"
        s.add(t)
        s.commit()
    _round(a)
    assert len(_wakes(a, chat)) == 1


def test_which_api_calls_start_a_watch():
    ok = '{"repository":{"id":"g","name":"teambots"},"pullRequestId":97878,"status":"active"}'
    f = prwatch._pr_of_call
    assert f("azure-devops", "o", "POST", PR_PATH, 201, ok) == ("teambots", 97878)
    cut = '{"pullRequestId":97878,"status":"active","createdBy":{"displ'  # a cut-off answer: repo from the path
    assert f("azure-devops", "o", "PATCH", "P/_apis/git/repositories/33ec/pullrequests/97878", 200, cut) == \
        ("33ec", 97878)
    assert f("azure-devops", "o", "GET", PR_PATH, 200, ok) is None
    assert f("azure-devops", "o", "POST", PR_PATH, 400, ok) is None
    assert f("azure-devops", "o", "PATCH", PR_PATH + "/97878", 200, ok.replace("active", "completed")) is None
    assert f("azure-devops", "o", "POST", "P/_apis/wit/workitems/$Task", 200, ok) is None
    gh = json.dumps({"number": 3, "state": "open"})
    assert f("github", "acme", "POST", "repos/acme/web/pulls", 201, gh) == ("web", 3)
    assert f("github", "acme", "PUT", "repos/acme/web/pulls/3/merge", 200, gh) is None
    assert f("github", "acme", "POST", "repos/other/web/pulls", 201, gh) is None
