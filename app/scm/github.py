"""GitHub (github.com) with the person's token from the TeamBots GitHub App (app/github_auth.py).

A link is an owner (a user account or an organisation) plus the repos that may be used, stored comma-separated in
Project.scm_project. Only repos where the GitHub App is installed are visible, so the owner chooses which repos the
bots can reach when installing the app; the link narrows that further.

TB_GITHUB_API_URL replaces https://api.github.com/ and TB_GITHUB_BASE_URL https://github.com/ (tests)."""
import asyncio
import base64
import json
import os
import re
from urllib.parse import quote

import httpx

from .base import RESPONSE_LIMIT, ScmProvider, check_path

_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_transport: httpx.AsyncBaseTransport | None = None  # replaced in tests


def _api() -> str:
    return os.environ.get("TB_GITHUB_API_URL", "https://api.github.com/").rstrip("/") + "/"


def _web() -> str:
    return os.environ.get("TB_GITHUB_BASE_URL", "https://github.com/").rstrip("/") + "/"


def check_owner(owner: str) -> str:
    if not _OWNER.match(owner or ""):
        raise ValueError(f"ongeldig GitHub-account: {owner}")
    return owner


def split_repos(project: str) -> list[str]:
    seen: dict[str, str] = {}  # GitHub repo names are case-insensitive
    for name in (project or "").split(","):
        name = name.strip()
        if name and name.lower() not in seen:
            if not _REPO.match(name) or name in (".", ".."):
                raise ValueError(f"ongeldige repo-naam: {name}")
            seen[name.lower()] = name
    return list(seen.values())


class GitHubProvider(ScmProvider):
    name = "github"
    label = "GitHub"
    login_path = "/auth/github/login"

    @property
    def configured(self) -> bool:
        from .. import github_auth
        return github_auth.configured()

    async def _token(self, user_id: int) -> str:
        from .. import github_auth
        return await asyncio.to_thread(github_auth.get_token, user_id)

    async def api(self, user_id: int, org: str, method: str, path: str, body) -> tuple[int, str]:
        path, method = check_path(path), method.upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            raise ValueError(f"ongeldige methode: {method}")
        headers = {"Authorization": f"Bearer {await self._token(user_id)}", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
        kwargs: dict = {}
        if body is not None:
            headers["Content-Type"] = "application/json"
            kwargs["content"] = json.dumps(body)
        url = _api() + quote(path, safe="/?&=$%:,;+@-_.~!*'()")
        async with httpx.AsyncClient(transport=_transport, timeout=60, follow_redirects=False) as client:
            r = await client.request(method, url, headers=headers, **kwargs)
        text = r.text
        if len(text) > RESPONSE_LIMIT:
            text = text[:RESPONSE_LIMIT] + f"\n... (antwoord ingekort, {len(r.text)} tekens)"
        return r.status_code, text

    async def _get(self, user_id: int, path: str) -> dict:
        status, text = await self.api(user_id, "", "GET", path, None)
        if status != 200:
            raise RuntimeError(f"GitHub gaf HTTP {status}")
        return json.loads(text)

    async def list_projects(self, user_id: int, org: str) -> list[str]:
        """The repos of this owner where the GitHub App is installed and the person has access."""
        owner = check_owner(org).lower()
        names: list[str] = []
        for inst in (await self._get(user_id, "user/installations?per_page=100")).get("installations", []):
            if (inst.get("account") or {}).get("login", "").lower() != owner:
                continue
            page = 1
            while True:
                data = await self._get(user_id, f"user/installations/{int(inst['id'])}/repositories"
                                                f"?per_page=100&page={page}")
                repos = data.get("repositories", [])
                names += [r["name"] for r in repos]
                if len(repos) < 100:
                    break
                page += 1
        return sorted(set(names), key=str.lower)

    async def check_link(self, user_id: int, org: str, project: str) -> str:
        wanted = split_repos(project)
        if not wanted:
            raise ValueError("kies minstens één repo")
        visible = {n.lower(): n for n in await self.list_projects(user_id, org)}
        missing = [n for n in wanted if n.lower() not in visible]
        if missing:
            raise ValueError(f"niet gevonden bij {org} (of de GitHub App is daar niet geïnstalleerd): "
                             + ", ".join(missing))
        return ",".join(visible[n.lower()] for n in wanted)

    def repos(self, project: str) -> list[str] | None:
        return split_repos(project)

    async def git_auth_header(self, user_id: int) -> str:
        basic = base64.b64encode(f"x-access-token:{await self._token(user_id)}".encode()).decode()
        return f"Authorization: Basic {basic}"

    def clone_url(self, org: str, project: str, repo: str) -> str:
        allowed = {n.lower(): n for n in split_repos(project)}
        if repo.lower() not in allowed:
            raise ValueError(f"repo {repo} hoort niet bij dit project; gekoppeld: {', '.join(allowed.values())}")
        return f"{_web()}{check_owner(org)}/{allowed[repo.lower()]}.git"

    def web_url(self, org: str, project: str) -> str:
        return f"https://github.com/{org}"

    def api_help(self) -> str:
        return ("path is relative to https://api.github.com/, e.g. 'repos/<owner>/<repo>/pulls', "
                "'repos/<owner>/<repo>/issues' or 'repos/<owner>/<repo>/actions/runs'. body is JSON.")

    def prompt(self, org: str, project: str) -> str:
        repos = ", ".join(f"`{r}`" for r in split_repos(project))
        return (f"## GitHub\nThis project is linked to GitHub account `{org}` (https://github.com/{org}), repos "
                f"{repos}. You act there as the person who addressed you, with their rights. Use scm_api for "
                "branches, pull requests, issues and Actions; scm_clone, scm_fetch and scm_push for git, only for "
                "these repos. Clones live in /workspace/repos/<repo>. Commits you make carry the name of the person "
                "who addressed you. Writes to GitHub wait for their approval.")
