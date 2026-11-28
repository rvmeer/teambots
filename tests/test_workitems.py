"""Chats linked to work items / issues, and their status following the pull requests (app/workitems.py)."""
import asyncio
import json
from urllib.parse import unquote

import httpx
import pytest
from sqlmodel import Session

from app import auth, db, github_auth, workitems
from app.scm import azure_devops, github
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401


class FakeAdo:
    """Azure DevOps with one Scrum work item type and a project-wide PR list."""

    def __init__(self):
        self.items = {123: {"title": "Chat aan werkitem", "state": "New", "type": "Product Backlog Item",
                            "relations": []}}
        self.prs: list[dict] = []
        self.patches: list = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        if not request.headers.get("authorization", "").startswith("Bearer token-"):
            return httpx.Response(401)
        if path.endswith("/_apis/git/pullrequests"):
            return httpx.Response(200, json={"value": self.prs})
        if "/_apis/git/pullrequests/" in path:
            pr = next((p for p in self.prs if p["pullRequestId"] == int(path.rsplit("/", 1)[-1])), None)
            return httpx.Response(200, json=pr) if pr else httpx.Response(404)
        if path.endswith("/states"):
            return httpx.Response(200, json={"value": [
                {"name": "New", "category": "Proposed"}, {"name": "Approved", "category": "Proposed"},
                {"name": "Committed", "category": "InProgress"}, {"name": "Done", "category": "Completed"},
                {"name": "Removed", "category": "Removed"}]})
        if "/_apis/wit/workitems/" in path:
            wid = int(path.rsplit("/", 1)[-1])
            item = self.items.get(wid)
            if item is None:
                return httpx.Response(404)
            if request.method == "PATCH":
                ops = json.loads(request.content)
                self.patches.append(ops)
                item["state"] = next(o["value"] for o in ops if o["path"] == "/fields/System.State")
            return httpx.Response(200, json={"id": wid, "relations": item["relations"], "fields": {
                "System.Title": item["title"], "System.State": item["state"],
                "System.WorkItemType": item["type"]}})
        return httpx.Response(404)


@pytest.fixture
def ado(monkeypatch):
    fake = FakeAdo()
    monkeypatch.setenv("TB_DEVOPS_BASE_URL", "http://devops/")
    monkeypatch.setattr(azure_devops, "_transport", httpx.MockTransport(fake.handler))
    monkeypatch.setattr(auth, "get_devops_token", lambda uid: f"token-{uid}")
    return fake


def _set_scm(pid, provider="azure-devops", org="ictnv", project="Center of Innovation"):
    with Session(db.get_engine()) as s:
        p = s.get(db.Project, pid)
        p.scm_provider, p.scm_org, p.scm_project = provider, org, project
        s.add(p)
        s.commit()


def _pr(pid, status="active", title="Iets", description="", relation=False):
    return {"pullRequestId": pid, "status": status, "title": title, "description": description,
            "sourceRefName": "refs/heads/bot/code/x", "repository": {"name": "teambots"}}


@pytest.fixture(autouse=True)
def _no_claim_wait(monkeypatch):
    monkeypatch.setattr(workitems, "CLAIM_SECONDS", 0)


def test_claim_skips_an_item_synced_just_now(login, ado, monkeypatch):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _set_scm(pid)
    a.post(f"/api/chats/{chat}/work-items", json={"ref": "123"})
    ado.prs.append(_pr(5, title="AB#123"))
    monkeypatch.setattr(workitems, "CLAIM_SECONDS", 300)  # just linked: another process synced it
    _sync()
    assert ado.patches == []
    monkeypatch.setattr(workitems, "CLAIM_SECONDS", 0)
    _sync()
    assert ado.items[123]["state"] == "Committed"


def _sync():
    return asyncio.run(workitems.sync_all())


def _chat(c, pid, chat):
    return next(x for x in c.get(f"/api/projects/{pid}/chats").json() if x["id"] == chat)


def test_parse_refs():
    ado = db.Project(name="P", owner_id=1, scm_provider="azure-devops", scm_org="o", scm_project="X")
    for text in ("AB#123", "#123", "123", "ab#123", "https://dev.azure.com/o/X/_workitems/edit/123/"):
        assert workitems.parse_ref(ado, text) == "123"
    gh = db.Project(name="P", owner_id=1, scm_provider="github", scm_org="acme", scm_project="web,api")
    assert workitems.parse_ref(gh, "web#12") == "web#12"
    assert workitems.parse_ref(gh, "acme/API#3") == "api#3"
    assert workitems.parse_ref(gh, "https://github.com/acme/web/issues/7") == "web#7"
    for bad in ("#12", "other#1", "evil/web#1", "nonsense"):
        with pytest.raises(ValueError):
            workitems.parse_ref(gh, bad)
    with pytest.raises(ValueError):
        workitems.parse_ref(db.Project(name="P", owner_id=1), "AB#1")


def test_mentions_are_precise():
    assert workitems._mentions("Fix AB#123: x", "azure-devops", "123")
    assert not workitems._mentions("Fix AB#1234", "azure-devops", "123")
    assert not workitems._mentions("chat #123", "azure-devops", "123")
    assert workitems._mentions("Closes #12", "github", "web#12", "web")
    assert not workitems._mentions("Closes #12", "github", "web#12", "api")
    assert workitems._mentions("Closes web#12", "github", "web#12", "api")
    assert not workitems._mentions("see #120 and x/#12", "github", "web#12", "web")


def test_link_status_follows_prs_to_done(login, ado):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _set_scm(pid)
    r = b.post(f"/api/chats/{chat}/work-items", json={"ref": "AB#123"})
    assert r.status_code == 200, r.text
    assert r.json()["label"] == "AB#123" and r.json()["state"] == "New"
    assert b.post(f"/api/chats/{chat}/work-items", json={"ref": "AB#999"}).status_code == 400
    (w,) = _chat(a, pid, chat)["work_items"]
    assert w["title"] == "Chat aan werkitem" and w["url"].endswith("/_workitems/edit/123")
    assert any(m["kind"] == "notice" and "koppelde" in m["content"] for m in messages(a, chat))

    _sync()  # no PR yet: nothing changes
    assert ado.patches == []
    ado.prs.append(_pr(5, title="Koppeling AB#123"))
    _sync()
    assert ado.items[123]["state"] == "Committed"
    assert "PR 5" in ado.patches[0][1]["value"] and f"chat={chat}" in ado.patches[0][1]["value"]
    _sync()
    assert len(ado.patches) == 1  # already in progress
    ado.prs[0]["status"] = "completed"
    ado.prs.append(_pr(6, status="active", description="ook AB#123"))
    _sync()
    assert len(ado.patches) == 1  # another PR is still open
    ado.prs[1]["status"] = "abandoned"
    _sync()
    assert ado.items[123]["state"] == "Done"
    w = _chat(a, pid, chat)["work_items"][0]
    assert w["done"] and w["state"] == "Done" and [x["status"] for x in w["prs"]] == ["completed", "abandoned"]
    notes = [m["content"] for m in messages(a, chat) if m["kind"] == "notice"]
    assert any("**Committed**" in n for n in notes) and any("**Done**" in n for n in notes)
    _sync()  # done items are no longer followed
    assert len(ado.patches) == 2


def test_pr_linked_in_devops_counts_without_mention(login, ado):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _set_scm(pid)
    a.post(f"/api/chats/{chat}/work-items", json={"ref": "123"})
    ado.prs.append(_pr(7, status="completed"))
    ado.items[123]["relations"] = [{"rel": "ArtifactLink", "url": "vstfs:///Git/PullRequestId/p%2Fr%2F7"}]
    _sync()
    assert ado.items[123]["state"] == "Done"


def test_item_done_by_hand_is_no_longer_followed(login, ado):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _set_scm(pid)
    a.post(f"/api/chats/{chat}/work-items", json={"ref": "123"})
    ado.items[123]["state"] = "Removed"
    _sync()
    assert _chat(a, pid, chat)["work_items"][0]["done"]
    assert ado.patches == []


def test_sync_error_is_kept_on_the_link(login, ado, monkeypatch):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _set_scm(pid)
    a.post(f"/api/chats/{chat}/work-items", json={"ref": "123"})
    monkeypatch.setattr(auth, "get_devops_token", lambda uid: "bad")
    _sync()
    w = _chat(a, pid, chat)["work_items"][0]
    assert w["error"] and not w["done"]


def test_unlink_and_access(login, ado):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _set_scm(pid)
    w = a.post(f"/api/chats/{chat}/work-items", json={"ref": "123"}).json()
    assert login("c@ict.nl").post(f"/api/chats/{chat}/work-items", json={"ref": "123"}).status_code == 404
    assert b.delete(f"/api/chats/{chat}/work-items/{w['id']}").status_code == 200
    assert _chat(a, pid, chat)["work_items"] == []


def test_chat_from_work_item_is_found_or_made(login, ado):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _set_scm(pid)
    c = a.post(f"/api/projects/{pid}/work-item-chat", json={"ref": "AB#123"}).json()
    assert c["name"] == "AB#123 Chat aan werkitem" and c["work_items"][0]["ref"] == "123"
    again = a.post(f"/api/projects/{pid}/work-item-chat", json={"ref": "https://x/_workitems/edit/123"}).json()
    assert again["id"] == c["id"]


def test_bot_links_and_gets_the_hint(login, ado, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _set_scm(pid)
    make_bot(a, pid, scm_enabled=True)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool("link_work_item", ref="AB#123")})
    wait_for(lambda: bot_texts(a, chat))
    (w,) = _chat(a, pid, chat)["work_items"]
    assert w["ref"] == "123"
    step = next(m for m in messages(a, chat) if m["kind"] == "step" and m["meta"]["tool"] == "link_work_item")
    assert "gekoppeld: AB#123" in step["meta"]["output"] and "workItemRefs" in step["meta"]["output"]
    with Session(db.get_engine()) as s:
        bot = s.get(db.Bot, 1)
        assert "AB#123 Chat aan werkitem" in workitems.prompt(s, bot, s.get(db.Project, pid), chat)


# --- GitHub ---

class FakeGitHub:
    def __init__(self):
        self.issue = {"number": 12, "title": "Issue", "state": "open", "html_url": "https://github.com/acme/web/issues/12"}
        self.pulls: list[dict] = []
        self.calls: list = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        if path == "/repos/acme/web/issues/12":
            if request.method == "PATCH":
                self.issue["state"] = json.loads(request.content)["state"]
            return httpx.Response(200, json=self.issue)
        if path == "/repos/acme/web/issues/12/comments":
            return httpx.Response(201, json={})
        if path == "/repos/acme/web/pulls":
            return httpx.Response(200, json=self.pulls)
        return httpx.Response(404)


@pytest.fixture
def gh(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setenv("TB_GITHUB_API_URL", "http://gh-api/")
    monkeypatch.setattr(github, "_transport", httpx.MockTransport(fake.handler))
    monkeypatch.setattr(github_auth, "get_token", lambda uid: "gh-token")
    return fake


def test_github_issue_closed_after_merge(login, gh):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _set_scm(pid, "github", "acme", "web")
    r = a.post(f"/api/chats/{chat}/work-items", json={"ref": "#12"})
    assert r.status_code == 200, r.text
    assert r.json()["label"] == "web#12"
    gh.pulls.append({"number": 3, "title": "Fix", "body": "Closes #12", "state": "open", "merged_at": None,
                     "html_url": "u"})
    _sync()
    assert gh.issue["state"] == "open"
    gh.pulls[0] |= {"state": "closed", "merged_at": "2026-11-28T10:00:00Z"}
    _sync()
    assert gh.issue["state"] == "closed"
    assert ("POST", "/repos/acme/web/issues/12/comments") in gh.calls
    assert _chat(a, pid, chat)["work_items"][0]["done"]
