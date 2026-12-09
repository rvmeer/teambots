"""Azure DevOps (dev.azure.com) with the user's delegated Entra token.

TB_DEVOPS_BASE_URL replaces https://dev.azure.com/ (tests)."""
import asyncio
import json
import os
import re
from urllib.parse import quote

import httpx

from .. import auth
from .base import RESPONSE_LIMIT, ScmProvider, check_path

API_VERSION = "7.1"
_ORG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,49}$")
_transport: httpx.AsyncBaseTransport | None = None  # replaced in tests


def _base() -> str:
    return os.environ.get("TB_DEVOPS_BASE_URL", "https://dev.azure.com/").rstrip("/") + "/"


def check_org(org: str) -> str:
    if not _ORG.match(org or ""):
        raise ValueError(f"ongeldige organisatie: {org}")
    return org


class AzureDevOpsProvider(ScmProvider):
    name = "azure-devops"
    label = "Azure DevOps"

    async def _token(self, user_id: int) -> str:
        return await asyncio.to_thread(auth.get_devops_token, user_id)

    async def api(self, user_id: int, org: str, method: str, path: str, body) -> tuple[int, str]:
        status, text = await self._request(user_id, org, method, path, body)
        if len(text) > RESPONSE_LIMIT:  # for the bot's context; TeamBots itself reads the full answer
            text = text[:RESPONSE_LIMIT] + f"\n... (antwoord ingekort, {len(text)} tekens)"
        return status, text

    async def _request(self, user_id: int, org: str, method: str, path: str, body) -> tuple[int, str]:
        org, path, method = check_org(org), check_path(path), method.upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            raise ValueError(f"ongeldige methode: {method}")
        if "api-version=" not in path:  # in the path itself: httpx would replace a query string in the URL by params
            path += ("&" if "?" in path else "?") + f"api-version={API_VERSION}"
        url = _base() + org + "/" + quote(path, safe="/?&=$%:,;+@-_.~!*'()")
        headers = {"Authorization": f"Bearer {await self._token(user_id)}"}
        kwargs: dict = {}
        if body is not None:
            # Work item updates take a JSON Patch document (a list of operations).
            headers["Content-Type"] = "application/json-patch+json" if isinstance(body, list) else "application/json"
            kwargs["content"] = json.dumps(body)
        async with httpx.AsyncClient(transport=_transport, timeout=60, follow_redirects=False) as client:
            r = await client.request(method, url, headers=headers, **kwargs)
        return r.status_code, r.text

    async def list_projects(self, user_id: int, org: str) -> list[str]:
        status, text = await self._request(user_id, org, "GET", "_apis/projects?$top=500", None)
        if status != 200:
            raise RuntimeError(f"{self.label} gaf HTTP {status}")
        return [p["name"] for p in json.loads(text).get("value", [])]

    async def git_auth_header(self, user_id: int) -> str:
        return f"Authorization: Bearer {await self._token(user_id)}"

    def clone_url(self, org: str, project: str, repo: str) -> str:
        return f"{_base()}{check_org(org)}/{quote(project)}/_git/{quote(repo)}"

    def web_url(self, org: str, project: str) -> str:
        return f"https://dev.azure.com/{org}/{quote(project)}"

    def api_help(self) -> str:
        return ("path is relative to the organisation, e.g. '<project>/_apis/git/repositories' or "
                f"'<project>/_apis/wit/wiql'. api-version {API_VERSION} is added. For work item create/update send "
                "body as a JSON Patch list.")
