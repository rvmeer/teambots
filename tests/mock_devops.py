"""A tiny stand-in for the Azure DevOps REST API. Accepts bearer tokens that start with "token-"."""
from fastapi import FastAPI, HTTPException, Request

app = FastAPI()
SEEN: dict = {"auth": [], "requests": []}


def _check(request: Request) -> None:
    auth = request.headers.get("authorization", "")
    SEEN["auth"].append(auth)
    SEEN["requests"].append((request.method, request.url.path, dict(request.query_params)))
    if not auth.startswith("Bearer token-"):
        raise HTTPException(401, "unauthorized")


@app.get("/{org}/_apis/projects")
def projects(org: str, request: Request):
    _check(request)
    return {"count": 2, "value": [{"name": "Center of Innovation"}, {"name": "Ander"}]}


@app.get("/{org}/{project}/_apis/wit/workitems/{item}")
def workitem(org: str, project: str, item: int, request: Request):
    _check(request)
    return {"id": item, "fields": {"System.Title": f"Werkitem {item}"}}


@app.post("/{org}/{project}/_apis/wit/workitems/{kind}")
async def create_workitem(org: str, project: str, kind: str, request: Request):
    _check(request)
    return {"id": 99, "content_type": request.headers.get("content-type"), "body": await request.json()}


@app.get("/{org}/{project}/_apis/git/repositories")
def repositories(org: str, project: str, request: Request):
    _check(request)
    return {"value": [{"name": "web", "defaultBranch": "refs/heads/main", "webUrl": f"http://devops/{org}/_git/web"},
                      {"name": "oud", "isDisabled": True}]}


@app.get("/{org}/{project}/_apis/build/builds")
def builds(org: str, project: str, request: Request):
    _check(request)
    return {"value": [{"id": 42, "buildNumber": "20261128.1", "status": "completed", "result": "failed",
                       "definition": {"name": "deploy"}, "sourceBranch": "refs/heads/main",
                       "requestedFor": {"displayName": "Koen"}, "reason": "individualCI",
                       "startTime": "2026-11-28T01:00:00Z", "finishTime": "2026-11-28T01:05:00Z"}]}


@app.post("/{org}/{project}/_apis/wit/wiql")
def wiql(org: str, project: str, request: Request):
    _check(request)
    return {"workItems": [{"id": 7}, {"id": 3}]}


@app.get("/{org}/_apis/wit/workitems")
def workitems(org: str, request: Request, ids: str = ""):
    _check(request)
    return {"value": [{"id": int(i), "fields": {"System.Title": f"Werkitem {i}", "System.State": "Active",
                                                  "System.WorkItemType": "Bug",
                                                  "System.AssignedTo": {"displayName": "Ralf"}}}
                      for i in ids.split(",") if i]}
