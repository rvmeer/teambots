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
