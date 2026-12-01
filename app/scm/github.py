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

from .. import config
from .base import RESPONSE_LIMIT, ScmProvider, check_path

_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_transport: httpx.AsyncBaseTransport | None = None  # replaced in tests
_DENIED_GIT = re.compile(r"repository not found|error: 40[34]|permission to .* denied|not granted", re.I)


class AppNotInstalled(ValueError):
    """The TeamBots GitHub App is not installed on this account or organisation (or the person cannot see it)."""


class GitHubAppRequired(ValueError):
    """The configured OAuth application cannot access GitHub App installations."""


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
        status, text = await self._request(user_id, method, path, body)
        if len(text) > RESPONSE_LIMIT:  # for the bot's context; TeamBots itself reads the full answer
            text = text[:RESPONSE_LIMIT] + f"\n... (antwoord ingekort, {len(text)} tekens)"
        return status, text

    async def _request(self, user_id: int, method: str, path: str, body) -> tuple[int, str]:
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
        if r.status_code == 401:  # revoked, or the app's authorization was removed: link again
            from .. import auth, github_auth
            github_auth.forget(user_id)
            raise auth.ReloginRequired()
        return r.status_code, r.text

    async def _get(self, user_id: int, path: str) -> dict:
        status, text = await self._request(user_id, "GET", path, None)
        if status == 403 and "access token authorized to a GitHub App" in text:
            raise GitHubAppRequired(
                "De server gebruikt een GitHub OAuth App, maar repo-koppelingen vereisen een GitHub App. "
                "Laat de beheerder de GitHub App-client-id en het bijbehorende client-secret instellen.")
        if status != 200:
            raise RuntimeError(f"GitHub gaf HTTP {status}")
        return json.loads(text)

    async def accounts(self, user_id: int) -> list[str]:
        """The accounts and organisations where the GitHub App is installed and this person sees the installation."""
        installs = (await self._get(user_id, "user/installations?per_page=100")).get("installations", [])
        return sorted({(i.get("account") or {}).get("login", "") for i in installs} - {""}, key=str.lower)

    async def list_projects(self, user_id: int, org: str) -> list[str]:
        """The repos of this owner where the GitHub App is installed and the person has access."""
        owner = check_owner(org).lower()
        names: list[str] = []
        installs = (await self._get(user_id, "user/installations?per_page=100")).get("installations", [])
        installs = [i for i in installs if (i.get("account") or {}).get("login", "").lower() == owner]
        if not installs:
            raise AppNotInstalled(f"de TeamBots GitHub App is niet geïnstalleerd op {org}, of je GitHub-account "
                                  "ziet die installatie niet. Een owner van het account moet de App daar installeren.")
        for inst in installs:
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
            raise ValueError(f"niet bereikbaar in {org}: {', '.join(missing)}. De TeamBots GitHub App is daar niet "
                             "(meer) geïnstalleerd voor die repo, of je GitHub-account heeft er geen toegang.")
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

    async def denied_hint(self, user_id: int, org: str, repo: str, status: int) -> str:
        from .. import github_auth
        login = github_auth.account(user_id)
        who = f"GitHub-account @{login}" if login else "het GitHub-account van wie de bot aanspreekt"
        where = f"{org}/{repo}" if repo else org
        if status == 403:
            return (f"Let op: {who} mag dit niet in {where}. Op GitHub zijn schrijfrechten op de repo nodig om te "
                    "pushen of een PR te maken, en de TeamBots GitHub App moet die actie toestaan.")
        return (f"Let op: {who} heeft geen toegang tot {where}, of de TeamBots GitHub App is daar niet (meer) "
                "geïnstalleerd. Op GitHub moet dat account de repo kunnen zien en moet een owner van "
                f"{org} de App voor deze repo installeren. Gebruikt {org} SAML SSO, koppel GitHub dan opnieuw met een "
                "actieve SSO-sessie.")

    def denied(self, status: int, output: str = "") -> int:
        if status in (403, 404):
            return status
        if output and _DENIED_GIT.search(output):
            return 403 if re.search(r"error: 403|denied|not granted", output, re.I) else 404
        return 0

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
                "who addressed you." + (" Writes to GitHub wait for their approval." if config.APPROVALS else "") + " When a result ends with \"Let op:\", "
                "tell the person what is missing in their words.")
