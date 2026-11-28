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
        self.tagged: list[int] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        if not request.headers.get("authorization", "").startswith("Bearer token-"):
            return httpx.Response(401)
        if path.endswith("/_apis/git/pullrequests"):
            status = request.url.params.get("searchCriteria.status", "all")
            return httpx.Response(200, json={"value": [p for p in self.prs if status in ("all", p["status"])]})
        if path.endswith("/workitems") and "/pullRequests/" in path:
            pid = int(path.split("/pullRequests/")[1].split("/")[0])
            pr = next(p for p in self.prs if p["pullRequestId"] == pid)
            return httpx.Response(200, json={"value": [{"id": str(i)} for i in pr.get("refs", [])]})
        if path.endswith("/_apis/wit/wiql"):
            return httpx.Response(200, json={"workItems": [{"id": i} for i in self.tagged]})
        if path.endswith("/_apis/wit/workitems"):
            ids = [int(i) for i in request.url.params.get("ids", "").split(",") if i]
            return httpx.Response(200, json={"value": [
                {"id": i, "fields": {"System.Title": self.items[i]["title"], "System.State": self.items[i]["state"],
                                     "System.WorkItemType": self.items[i]["type"],
                                     "System.ChangedDate": self.items[i].get("changed", "2026-11-28T09:00:00Z")}}
                if i in self.items else None for i in ids]})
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
                item["state"] = next((o["value"] for o in ops if o["path"] == "/fields/System.State"), item["state"])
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


def _pr(pid, status="active", title="Iets", description="", refs=(), closed="2026-11-28T08:00:00Z"):
    return {"pullRequestId": pid, "status": status, "title": title, "description": description,
            "sourceRefName": "refs/heads/bot/code/x", "repository": {"name": "teambots", "id": "r1"},
            "refs": list(refs), "closedDate": closed if status != "active" else None}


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


# --- notes, archive, weekly report (steps 3 and 5) ---

def test_bot_writes_a_note_to_the_item(login, ado, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _set_scm(pid)
    make_bot(a, pid, scm_enabled=True, auto_approve=True)
    a.post(f"/api/chats/{chat}/work-items", json={"ref": "AB#123"})
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "work_item_note", text="Besloten: <b>direct</b> naar Done.\nGeen tussenstap.")})
    wait_for(lambda: bot_texts(a, chat))
    (ops,) = ado.patches
    assert ops[0]["path"] == "/fields/System.History"
    note = ops[0]["value"]
    assert "&lt;b&gt;direct&lt;/b&gt;" in note and "<br>Geen tussenstap" in note and f"chat={chat}" in note
    assert "<i>Dev namens a, chat" in note
    assert ado.items[123]["state"] == "New"
    assert any(m["kind"] == "notice" and "notitie bij AB#123" in m["content"] for m in messages(a, chat))


def test_note_without_item_is_refused(login, ado):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _set_scm(pid)
    with Session(db.get_engine()) as s:
        c, u, b = s.get(db.Chat, chat), s.get(db.User, 1), db.Bot(project_id=pid, name="B", handle="b")
        with pytest.raises(ValueError, match="geen gekoppeld item"):
            asyncio.run(workitems.add_note(s, c, u, b, "x"))


def test_archiving_with_an_open_item_says_so(login, ado):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _set_scm(pid)
    a.post(f"/api/chats/{chat}/work-items", json={"ref": "123"})
    a.post(f"/api/chats/{chat}/archive")
    assert any(m["kind"] == "notice" and m["content"].startswith("Gearchiveerd terwijl")
               for m in messages(a, chat))


def test_weekly_report(login, ado):
    from app import workitem_report
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _set_scm(pid)
    ado.items |= {200: {"title": "Oud plan", "state": "New", "type": "Product Backlog Item", "relations": [],
                        "changed": "2026-09-01T00:00:00Z"},
                  201: {"title": "Vergeten", "state": "Committed", "type": "Product Backlog Item", "relations": []},
                  202: {"title": "Klaar", "state": "Done", "type": "Product Backlog Item", "relations": []}}
    ado.tagged = [200]
    ado.prs += [_pr(10, status="completed", title="Iets AB#201"), _pr(11, status="completed", refs=[202]),
                _pr(12, status="completed", title="AB#201 oud", closed="2026-10-01T00:00:00Z")]
    a.post(f"/api/chats/{chat}/work-items", json={"ref": "123"})
    other = a.post(f"/api/projects/{pid}/chats", json={"name": "druk"}).json()["id"]
    with Session(db.get_engine()) as s:
        for i in range(16):
            s.add(db.Message(chat_id=other, author_user_id=1, content=f"m{i}"))
        s.commit()
    a.post(f"/api/chats/{chat}/archive")
    with Session(db.get_engine()) as s:
        text = asyncio.run(workitem_report.report(s, s.get(db.Project, pid), s.get(db.User, 1), 7, "TeamBots"))
    assert "PR 10" in text and "AB#201 Vergeten" in text and "PR 12" not in text and "AB#202" not in text
    assert "AB#200 Oud plan" in text and "01-09-2026" in text
    assert "is gearchiveerd" in text and "AB#123" in text
    assert "druk: 16 berichten" in text and "algemeen" not in text.split("Drukke chats")[1]


def test_report_tool_needs_no_approval_note_does():
    from app.scm.tools import scm_approval_policy
    assert scm_approval_policy("work_item_report", {}) == "never"
    assert scm_approval_policy("work_item_note", {}) == "default"
