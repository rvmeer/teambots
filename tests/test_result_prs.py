import httpx
import pytest
from sqlmodel import Session

from app import auth, db
from app.scm import azure_devops, file_prs, github
from tests.helpers import setup_project


def _linked(login, provider="azure-devops"):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    with Session(db.get_engine()) as s:
        p = s.get(db.Project, pid)
        p.scm_provider, p.scm_org = provider, "ictnv"
        p.scm_project = "Center of Innovation" if provider == "azure-devops" else "app"
        s.add(p)
        s.commit()
    return a, b, pid


def test_ado_file_prs_latest_iteration_all_pages_rename_and_viewer_token(login, monkeypatch):
    a, b, pid = _linked(login)
    monkeypatch.setattr(file_prs, "PAGE_SIZE", 1)
    monkeypatch.setattr(auth, "get_devops_token", lambda uid: f"token-{uid}")
    seen = []

    def request(req):
        seen.append(req)
        path, q = req.url.path, req.url.params
        if path.endswith("/pullrequests"):
            assert q["searchCriteria.status"] == "active"
            page = int(q["$skip"])
            return httpx.Response(200, json={"value": [{"pullRequestId": page + 1, "title": f"PR {page + 1}"}] if page < 2 else []})
        if path.endswith("/iterations"):
            return httpx.Response(200, json={"value": [{"id": 1}, {"id": 4}]})
        assert "/iterations/4/changes" in path and q["$compareTo"] == "0"
        if "/pullrequests/1/" in path:
            if q["$skip"] == "0":
                return httpx.Response(200, json={"changeEntries": [{"item": {"path": "/unrelated.md"}}], "nextSkip": 1})
            return httpx.Response(200, json={"changeEntries": [{"item": {"path": "/renamed.md"}, "originalPath": "/docs/a.md"}]})
        return httpx.Response(200, json={"changeEntries": [{"item": {"path": "/docs/a.md.backup"}, "originalPath": None}]})

    monkeypatch.setattr(azure_devops, "_transport", httpx.MockTransport(request))
    url = f"/api/projects/{pid}/scm/file-prs"
    r = b.get(url, params={"path": "repos/app/docs/a.md"})
    assert r.status_code == 200, r.text
    assert r.json() == [{"id": 1, "title": "PR 1",
                         "url": "https://dev.azure.com/ictnv/Center%20of%20Innovation/_git/app/pullrequest/1"}]
    uid = b.get("/api/me").json()["id"]
    assert all(r.headers["authorization"] == f"Bearer token-{uid}" for r in seen)
    count = len(seen)
    assert login("c@ict.nl").get(url, params={"path": "repos/app/docs/a.md"}).status_code == 404
    assert a.get(url, params={"path": "../app/docs/a.md"}).status_code == 400
    assert len(seen) == count


def test_github_file_prs_pagination_and_previous_filename(login, monkeypatch):
    a, _, pid = _linked(login, "github")
    monkeypatch.setattr(file_prs, "PAGE_SIZE", 1)
    seen = []

    async def request(self, uid, method, path, body=None, *, org=""):
        seen.append(path)
        if "/files?" in path:
            data = ([{"filename": "other.md"}] if path.endswith("&page=1")
                    else [{"filename": "new.md", "previous_filename": "docs/a.md"}])
        else:
            data = [{"number": 7, "title": "Renamed"}] if path.endswith("page=1") else []
        import json
        return 200, json.dumps(data)

    monkeypatch.setattr(github.GitHubProvider, "_request", request)
    url = f"/api/projects/{pid}/scm/file-prs"
    r = a.get(url, params={"path": "repos/app/docs/a.md"})
    assert r.status_code == 200, r.text
    assert r.json() == [{"id": 7, "title": "Renamed", "url": "https://github.com/ictnv/app/pull/7"}]
    assert any("/files?per_page=1&page=2" in path for path in seen)
    assert a.get(url, params={"path": "repos/not-linked/docs/a.md"}).status_code == 400


@pytest.mark.parametrize("failure", ["denied", "relogin", "too-many", "timeout"])
def test_file_pr_failure_is_not_reported_as_no_open_prs(login, monkeypatch, failure):
    a, _, pid = _linked(login)

    async def request(self, uid, org, method, path, body):
        if failure == "relogin":
            raise auth.ReloginRequired()
        if failure == "timeout":
            raise httpx.ReadTimeout("time-out")
        if failure == "denied":
            return 403, "{}"
        import json
        return 200, json.dumps({"value": [{"pullRequestId": n, "title": "x"} for n in range(file_prs.PAGE_SIZE)]})

    monkeypatch.setattr(file_prs, "MAX_PAGES", 1)
    monkeypatch.setattr(azure_devops.AzureDevOpsProvider, "_request", request)
    r = a.get(f"/api/projects/{pid}/scm/file-prs", params={"path": "repos/app/docs/a.md"})
    assert r.status_code == (401 if failure == "relogin" else 502), r.text
