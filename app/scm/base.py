"""A source-control provider: Azure DevOps and GitHub now, Bitbucket later. Calls always use the delegated token
of the person who acts in the turn.

Everything that differs per provider lives here: the REST API, the git URL and auth header, and the texts the bot
sees (tool description, prompt). app/scm/tools.py, the sandbox's git worker and the approval rules are shared.
A new provider subclasses ScmProvider and is added to PROVIDERS."""
from abc import ABC, abstractmethod

from .. import config

RESPONSE_LIMIT = 20_000


class ScmProvider(ABC):
    name: str    # stored in Project.scm_provider and UserToken.provider
    label: str   # shown to people and bots, e.g. "Azure DevOps"

    @abstractmethod
    async def list_projects(self, user_id: int, org: str) -> list[str]: ...

    @abstractmethod
    async def api(self, user_id: int, org: str, method: str, path: str, body) -> tuple[int, str]:
        """A REST call as the user, path relative to the organisation. Returns (HTTP status, body text)."""

    @abstractmethod
    async def git_auth_header(self, user_id: int) -> str:
        """The `Name: value` header the git worker sends for clone, fetch and push."""

    @abstractmethod
    def clone_url(self, org: str, project: str, repo: str) -> str: ...

    @abstractmethod
    def web_url(self, org: str, project: str) -> str: ...

    @abstractmethod
    def api_help(self) -> str:
        """How scm_api paths and bodies look for this provider, for the tool description."""

    # Where a person signs in (again) so the app gets their token for this provider; ?next= is appended.
    login_path = "/auth/azure-devops/link"
    configured = True  # False hides the provider in the UI, e.g. GitHub without an app registration

    def repos(self, project: str) -> list[str] | None:
        """The repos a link allows, or None for every repo of the linked project."""
        return None

    async def check_link(self, user_id: int, org: str, project: str) -> str:
        """Checks that the person can see what they link; returns the value to store in Project.scm_project."""
        if project not in await self.list_projects(user_id, org):
            raise ValueError(f"{self.label}-project '{project}' niet gevonden in {org}")
        return project

    def denied(self, status: int, output: str = "") -> int:
        """403 or 404 when an API status (or the output of a failed git command) means the person may not do this
        there; 0 otherwise. Providers that know the reasons say so in denied_hint."""
        return 0

    async def denied_hint(self, user_id: int, org: str, repo: str, status: int) -> str:
        """A line for the bot explaining why access was refused, with the condition that is missing."""
        return ""

    def prompt(self, org: str, project: str) -> str:
        return (f"## {self.label}\nThis project is linked to {self.label} organisation `{org}`, project `{project}` "
                f"({self.web_url(org, project)}). You act there as the person who addressed you, with their rights. "
                "Use scm_api for repos, branches, pull requests, work items and pipelines; scm_clone, scm_fetch and "
                "scm_push for git. Clones live in /workspace/repos/<repo>. Commits you make carry the name of the "
                "person who addressed you."
                + (f" Writes to {self.label} wait for their approval." if config.APPROVALS else ""))


def check_path(path: str) -> str:
    """A REST path relative to the provider's API root; no scheme, host, leading slash or `..`."""
    if not path or "://" in path or path.startswith("/") or "\\" in path:
        raise ValueError(f"pad moet relatief zijn aan de organisatie: {path}")
    if any(seg == ".." for seg in path.split("?", 1)[0].split("/")):
        raise ValueError(f"pad mag geen .. bevatten: {path}")
    return path


def _registry() -> dict[str, type[ScmProvider]]:
    from .azure_devops import AzureDevOpsProvider
    from .github import GitHubProvider
    return {AzureDevOpsProvider.name: AzureDevOpsProvider, GitHubProvider.name: GitHubProvider}


def all_providers() -> list[ScmProvider]:
    get_provider("azure-devops")  # fills the registry
    return [cls() for cls in PROVIDERS.values()]


PROVIDERS: dict[str, type[ScmProvider]] = {}  # filled on first use; tests may add a provider


def get_provider(name: str) -> ScmProvider:
    if not PROVIDERS:
        PROVIDERS.update(_registry())
    cls = PROVIDERS.get(name or "")
    if cls is None:
        raise ValueError(f"onbekende provider: {name}")
    return cls()
