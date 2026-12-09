"""The shared UI: account links and a streaming proxy, without a second copy of organization data."""
import asyncio
import json
import logging
import re
from urllib.parse import quote, urlsplit

import httpx
import jwt
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select
from starlette.background import BackgroundTask

from . import auth, config, db, fleet, gateway_tokens, oidc
from .federation import local_request

router = APIRouter()
home_router = APIRouter()
log = logging.getLogger(__name__)
_transport: httpx.AsyncBaseTransport | None = None
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
               "transfer-encoding", "upgrade", "content-length", "content-encoding", "set-cookie"}


def instances(request: Request) -> list[fleet.Instance]:
    return request.app.state.fleet


def resolve(request, org: str) -> fleet.Instance:
    row = next((r for r in instances(request) if r.org == org), None)
    if row is None:
        raise HTTPException(404, "Organisatie niet gevonden")
    return row


def linked(session: Session, user: db.User, org: str) -> db.LinkedAccount:
    account = session.exec(select(db.LinkedAccount).where(
        db.LinkedAccount.user_id == user.id, db.LinkedAccount.org == org)).first()
    if account is None:
        raise HTTPException(403, "Koppel eerst je account bij deze organisatie")
    return account


@router.get("/.well-known/jwks.json")
def public_keys():
    return JSONResponse(gateway_tokens.jwks(), headers={"Cache-Control": "public, max-age=60"})


@router.get("/api/fleet")
def list_instances(request: Request, user: db.User = Depends(auth.current_user),
                   session: Session = Depends(db.get_session)):
    accounts = {a.org: a for a in session.exec(select(db.LinkedAccount).where(
        db.LinkedAccount.user_id == user.id)).all()}
    return [{"org": i.org, "url": i.url, "type": i.type, "label": "Privé" if i.type == "private" else i.org,
             "linked": i.org in accounts and accounts[i.org].issuer == i.idp.issuer,
             "email": accounts[i.org].email if i.org in accounts else None,
             "error": accounts[i.org].error if i.org in accounts else ""}
            for i in instances(request)]


@router.get("/auth/fleet/{org}", dependencies=[Depends(auth.rate_limited)])
def link(org: str, request: Request, user: db.User = Depends(auth.current_user)):
    instance = resolve(request, org)
    return oidc.start(instance.idp.provider(org), f"{config.PUBLIC_URL}/auth/fleet/{org}/callback",
                      {"key": f"fleet:{org}", "user": user.id})


@router.get("/auth/fleet/{org}/callback", dependencies=[Depends(auth.rate_limited)])
def link_callback(org: str, request: Request, user: db.User = Depends(auth.current_user),
                  session: Session = Depends(db.get_session)):
    i = resolve(request, org)
    try:
        flow = oidc.read_flow(request, f"fleet:{org}")
        if flow.get("user") != user.id:
            raise ValueError("Sessie is tijdens het koppelen veranderd")
        info = oidc.finish(i.idp.provider(org), f"{config.PUBLIC_URL}/auth/fleet/{org}/callback", request, flow,
                           require_verified_email=False)
    except (HTTPException, InvalidToken, ValueError, KeyError, httpx.HTTPError, jwt.PyJWTError):
        log.warning("fleet account link rejected for %s", org)
        return RedirectResponse("/?fleet_error=Accountkoppeling%20mislukt", status_code=302)
    account = session.exec(select(db.LinkedAccount).where(
        db.LinkedAccount.user_id == user.id, db.LinkedAccount.org == org)).first()
    account = account or db.LinkedAccount(user_id=user.id, org=org, issuer=i.idp.issuer,
                                         subject=info["sub"], email=info["email"])
    account.issuer, account.subject, account.email = i.idp.issuer, info["sub"], info["email"]
    account.name, account.projects, account.error = info.get("name", ""), [], ""
    session.add(account)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Dit organisatieaccount is al aan een andere gebruiker gekoppeld") from None
    response = RedirectResponse("/", status_code=302)
    response.delete_cookie(oidc.COOKIE)
    return response


@router.delete("/api/fleet/{org}")
def unlink(org: str, user: db.User = Depends(auth.current_user), session: Session = Depends(db.get_session)):
    session.delete(linked(session, user, org))
    session.commit()
    return {"ok": True}


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=_transport, timeout=httpx.Timeout(15, read=60), follow_redirects=False)


async def get_json(i: fleet.Instance, account: db.LinkedAccount, path: str):
    async with client() as c:
        r = await c.get(i.url + path, headers={"Authorization": "Bearer " + gateway_tokens.issue(account, i.instance_id)})
        r.raise_for_status()
        return r.json()


def qualify(data, i: fleet.Instance):
    """Only project identifiers are global; chat/bot IDs stay within the explicitly routed instance."""
    if isinstance(data, list):
        return [qualify(v, i) for v in data]
    if isinstance(data, dict):
        out = {}
        for key, value in data.items():
            if key in ("meta", "args", "content", "output", "request", "response"):
                out[key] = value
            elif key == "project_id" and isinstance(value, int):
                out[key] = f"{i.org}:{value}"
            elif key in ("url", "api_url", "login") and isinstance(value, str):
                if value.startswith(("/api/", "/projects/", "/p/")):
                    value = f"/f/{i.org}" + value
                elif value.startswith(i.url + "/?"):
                    value = "/?" + f"org={i.org}&" + value.split("?", 1)[1]
                elif value.startswith("/auth/"):
                    value = i.url + value
                out[key] = value
            else:
                out[key] = qualify(value, i)
        return out
    return data


async def projects_for(i: fleet.Instance, account: db.LinkedAccount) -> tuple[list, str | None]:
    try:
        rows = await get_json(i, account, "/api/projects")
        required = {"id", "name", "description", "role", "unread"}
        if not isinstance(rows, list) or not all(
                isinstance(p, dict) and required <= p.keys() and isinstance(p["id"], int) for p in rows):
            raise ValueError("Ongeldige projectlijst")
        out = [{**p, "id": f"{i.org}:{p['id']}", "org": i.org, "org_label": "Privé" if i.type == "private" else i.org,
                "reachable": True} for p in rows]
        # Only list metadata is cached, not project contents or secrets.
        return out, None
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.warning("fleet project list unavailable for %s: %s", i.org, type(e).__name__)
        status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
        # Revoked access must never fall back to previously accessible projects.
        if status in (401, 403):
            return [], "Log rechtstreeks in bij de instance en koppel je account opnieuw"
        return [{**p, "reachable": False, "error": "Niet bereikbaar"} for p in account.projects], "Niet bereikbaar"


@router.get("/api/projects")
async def project_list(request: Request, user: db.User = Depends(auth.current_user),
                       session: Session = Depends(db.get_session)):
    pairs = []
    for i in instances(request):
        account = session.exec(select(db.LinkedAccount).where(
            db.LinkedAccount.user_id == user.id, db.LinkedAccount.org == i.org)).first()
        if account and account.issuer == i.idp.issuer:
            pairs.append((i, account))
    results = await asyncio.gather(*(projects_for(i, a) for i, a in pairs))
    out = []
    if request.app.state.home:
        from .api.projects import list_projects
        out = [{**p, "org": "", "org_label": "Deze instance", "reachable": True}
               for p in list_projects(user, session)]
    for (_, account), (rows, error) in zip(pairs, results):
        account.error = error or ""
        if not error:
            account.projects = [{k: p[k] for k in ("id", "org", "org_label", "name", "description", "role", "unread")}
                                for p in rows]
        elif not rows:
            account.projects = []
        session.add(account)
        out.extend(rows)
    session.commit()
    return out


@router.get("/api/fleet/status")
async def project_statuses(request: Request, user: db.User = Depends(auth.current_user),
                           session: Session = Depends(db.get_session)):
    rows = await project_list(request, user, session)
    limit = asyncio.Semaphore(8)

    async def status(project):
        if not project["reachable"]:
            return project
        try:
            if isinstance(project["id"], int):
                from .api.v1 import status as local_status
                status = local_status(project["id"], user, session)
            else:
                org, pid = project["id"].split(":")
                i, account = resolve(request, org), linked(session, user, org)
                async with limit:
                    status = await get_json(i, account, f"/api/v1/projects/{pid}/status")
            return {**project, "open_actions": len(status["open_actions"]),
                    "pending_approvals": len(status["pending_approvals"]),
                    "busy_bots": sum(a["type"] == "bot_task" for a in status["open_actions"])}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return {**project, "error": "Status niet bereikbaar", "reachable": False}

    return {"projects": await asyncio.gather(*(status(p) for p in rows)), "generated_at": db.iso_z(db.now())}


class NewProject(BaseModel):
    org: str
    name: str
    description: str = ""


@router.post("/api/projects")
async def create_project(body: NewProject, request: Request, user: db.User = Depends(auth.current_user),
                         session: Session = Depends(db.get_session)):
    i = resolve(request, body.org)
    a = linked(session, user, i.org)
    if a.issuer != i.idp.issuer:
        raise HTTPException(403, "Provider is gewijzigd; koppel je account opnieuw")
    async with client() as c:
        try:
            r = await c.post(i.url + "/api/projects", json=body.model_dump(exclude={"org"}),
                             headers={"Authorization": "Bearer " + gateway_tokens.issue(a, i.instance_id)})
        except httpx.HTTPError as e:
            raise HTTPException(502, "Organisatie niet bereikbaar") from e
    try:
        result = qualify(r.json(), i)
    except ValueError as e:
        raise HTTPException(502, "Organisatie gaf een ongeldige respons") from e
    if r.is_success:
        result["id"] = f"{i.org}:{result['id']}"
    return JSONResponse(result, status_code=r.status_code)


@router.get("/api/v1/me/{kind}")
async def open_items(kind: str, request: Request, user: db.User = Depends(auth.current_user),
                     session: Session = Depends(db.get_session)):
    if kind not in ("open-items", "approvals", "notifications"):
        raise HTTPException(404)
    async def part(i, account):
        try:
            return qualify(await get_json(i, account, f"/api/v1/me/{kind}"), i), None
        except (httpx.HTTPError, ValueError):
            return {}, {"org": i.org, "error": "Niet bereikbaar of geen toegang"}
    calls = []
    for i in instances(request):
        account = session.exec(select(db.LinkedAccount).where(
            db.LinkedAccount.user_id == user.id, db.LinkedAccount.org == i.org)).first()
        if account:
            if account.issuer == i.idp.issuer:
                calls.append(part(i, account))
    out = {"generated_at": db.iso_z(db.now()), "errors": []}
    for key in (("questions", "approvals", "notifications", "bot_tasks") if kind == "open-items" else (kind,)):
        out[key] = []
    results = await asyncio.gather(*calls)
    if request.app.state.home:
        from .api import v1
        local = (v1.open_items_data(session, user) if kind == "open-items" else
                 v1.my_approvals(user, session) if kind == "approvals" else
                 v1.my_notifications(False, user, session))
        results.insert(0, (local, None))
    for data, error in results:
        if error:
            out["errors"].append(error)
        for key, value in data.items():
            if isinstance(value, list):
                out.setdefault(key, []).extend(value)
    return out


def _path(path: str) -> str:
    if not path.startswith("api/") or any(p in (".", "..") for p in path.split("/")) or "\\" in path:
        raise HTTPException(404)
    return "/" + path


async def proxy_request(org: str, path: str, request: Request, session: Session, user: db.User):
    i, upstream_path = resolve(request, org), _path(path)
    a = linked(session, user, org)
    if a.issuer != i.idp.issuer:
        raise HTTPException(403, "Provider is gewijzigd; koppel je account opnieuw")
    # Never relay browser credentials, cookies, forwarded headers or operator-supplied host headers.
    headers = {k: v for k, v in request.headers.items()
               if k.lower() in ("accept", "content-type", "if-none-match", "if-modified-since", "range", "last-event-id")}
    headers["Authorization"] = "Bearer " + gateway_tokens.issue(a, i.instance_id)
    c = client()
    try:
        req = c.build_request(request.method, i.url + upstream_path, params=request.query_params,
                              content=request.stream(), headers=headers)
        r = await c.send(req, stream=True)
    except httpx.HTTPError as e:
        await c.aclose()
        raise HTTPException(502, "Organisatie niet bereikbaar") from e
    response_headers = {k: v for k, v in r.headers.items() if k.lower() not in HOP_HEADERS}
    response_headers["Cache-Control"] = "no-store"
    if "application/json" in r.headers.get("content-type", ""):
        try:
            data = qualify(json.loads(await r.aread()), i)
            if re.fullmatch(r"api/projects/\d+", path) and r.is_success:
                data["id"] = f"{org}:{data['id']}"
                data["instance_user"] = await get_json(i, a, "/api/me")
            return JSONResponse(data, status_code=r.status_code, headers=response_headers)
        finally:
            await r.aclose()
            await c.aclose()

    async def close():
        await r.aclose()
        await c.aclose()

    return StreamingResponse(r.aiter_bytes(), status_code=r.status_code, headers=response_headers,
                             background=BackgroundTask(close))


@router.api_route("/api/projects/{project_id}/{tail:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
@router.api_route("/api/projects/{project_id}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def project_proxy(project_id: str, request: Request, tail: str = "",
                        user: db.User = Depends(auth.current_user), session: Session = Depends(db.get_session)):
    match = re.fullmatch(r"([a-z][a-z0-9-]{0,39}):([1-9]\d*)", project_id)
    if not match:
        raise HTTPException(400, "Een project-ID op de voordeur heeft de vorm organisatie:nummer")
    return await proxy_request(match[1], f"api/projects/{match[2]}" + ("/" + tail if tail else ""),
                               request, session, user)


@router.api_route("/f/{org}/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def scoped_proxy(org: str, path: str, request: Request, session: Session = Depends(db.get_session)):
    # Item pages redirect through the gateway, not to an instance login.
    page = re.fullmatch(r"(?:projects/\d+(?:/(?:actions|approvals|notifications)/[\w-]+)?|p/\d+/c/\d+/resultaten)", path)
    user = auth.signed_in_user(request, session)
    if user is None:
        if page and request.method == "GET":
            return RedirectResponse("/?fleet_item=" + quote(request.url.path, safe=""), status_code=302)
        raise HTTPException(401, "Niet ingelogd")
    if page:
        if request.method != "GET":
            raise HTTPException(405)
        i = resolve(request, org)
        a = linked(session, user, org)
        if a.issuer != i.idp.issuer:
            raise HTTPException(403, "Provider is gewijzigd; koppel je account opnieuw")
        async with client() as c:
            try:
                r = await c.get(i.url + "/" + path, headers={
                    "Authorization": "Bearer " + gateway_tokens.issue(a, i.instance_id)})
            except httpx.HTTPError as e:
                raise HTTPException(502, "Organisatie niet bereikbaar") from e
        location = r.headers.get("location", "")
        if not r.is_redirect:
            raise HTTPException(r.status_code if r.is_error else 502, "Item niet gevonden of geen toegang")
        if not location.startswith("/?"):
            raise HTTPException(502, "Ongeldige doorverwijzing van instance")
        location = re.sub(r"([?&]project=)(\d+)", rf"\g<1>{org}:\2", location)
        return RedirectResponse(location, status_code=307)
    return await proxy_request(org, path, request, session, user)


@router.websocket("/api/projects/{project_id}/screen/ws")
async def project_ws(ws: WebSocket, project_id: str):
    match = re.fullmatch(r"([a-z][a-z0-9-]{0,39}):([1-9]\d*)", project_id)
    if not match:
        await ws.close(1008)
        return
    await relay_ws(ws, match[1], f"/api/projects/{match[2]}/screen/ws")


@router.websocket("/f/{org}/api/{path:path}")
async def scoped_ws(ws: WebSocket, org: str, path: str):
    if not re.fullmatch(r"(?:projects/\d+/(?:screen|terminal)/ws|chats/\d+/voice/ws)", path):
        await ws.close(1008)
        return
    await relay_ws(ws, org, "/api/" + path)


async def relay_ws(ws: WebSocket, org: str, path: str):
    import websockets
    if ws.headers.get("origin") != config.PUBLIC_URL or ws.headers.get("authorization"):
        await ws.close(1008)
        return
    try:
        i = resolve(ws, org)
        with Session(db.get_engine()) as s:
            user = auth.current_user(ws, s)
            a = linked(s, user, org)
            if a.issuer != i.idp.issuer:
                raise HTTPException(403)
            assertion = gateway_tokens.issue(a, i.instance_id)
    except HTTPException:
        await ws.close(1008)
        return
    url = i.url.replace("https://", "wss://", 1) + path
    if ws.url.query:
        url += "?" + ws.url.query
    try:
        async with websockets.connect(url, additional_headers={"Authorization": "Bearer " + assertion},
                                      origin=i.url, open_timeout=10, max_size=8 * 1024 * 1024) as upstream:
            await ws.accept()

            async def down():
                async for data in upstream:
                    if isinstance(data, bytes):
                        await ws.send_bytes(data)
                    else:
                        await ws.send_text(data)

            async def up():
                while True:
                    msg = await ws.receive()
                    if msg["type"] == "websocket.disconnect":
                        return
                    await upstream.send(msg["bytes"] if msg.get("bytes") is not None else msg.get("text", ""))

            tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except (websockets.WebSocketException, OSError, WebSocketDisconnect):
        log.warning("fleet websocket ended for %s", org)
    finally:
        try:
            await ws.close()
        except RuntimeError:
            pass


# In a home instance the ordinary project/v1 routes remain local, including all workers.
# Remote browsing is explicit: never shadow the integer routes or recursively aggregate a peer's fleet.
home_router.add_api_route("/api/fleet/projects", project_list, methods=["GET"], dependencies=[Depends(local_request)])
home_router.add_api_route("/api/fleet/projects", create_project, methods=["POST"], dependencies=[Depends(local_request)])
home_router.add_api_route("/api/fleet/me/{kind}", open_items, methods=["GET"], dependencies=[Depends(local_request)])
for route in router.routes:
    if route.path.startswith(("/api/fleet", "/auth/fleet", "/f/")):
        if hasattr(route, "methods"):
            home_router.add_api_route(route.path, route.endpoint, methods=route.methods,
                                      dependencies=[*route.dependencies, Depends(local_request)])
        else:
            home_router.add_api_websocket_route(route.path, route.endpoint)
home_router.add_api_route("/.well-known/jwks.json", public_keys, methods=["GET"])
