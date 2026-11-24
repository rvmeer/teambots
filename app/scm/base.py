"""A source-control provider: Azure DevOps now, GitHub or Bitbucket later. Calls always use the delegated token
of the person who acts in the turn.

Everything that differs per provider lives here: the REST API, the git URL and auth header, and the texts the bot
sees (tool description, prompt). app/scm/tools.py, the sandbox's git worker and the approval rules are shared.
A new provider subclasses ScmProvider and is added to PROVIDERS."""
from abc import ABC, abstractmethod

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

    def prompt(self, org: str, project: str) -> str:
        return (f"## {self.label}\nThis project is linked to {self.label} organisation `{org}`, project `{project}` "
                f"({self.web_url(org, project)}). You act there as the person who addressed you, with their rights. "
                "Use scm_api for repos, branches, pull requests, work items and pipelines; scm_clone, scm_fetch and "
                "scm_push for git. Clones live in /workspace/repos/<repo>. Commits you make carry the name of the "
                f"person who addressed you. Writes to {self.label} wait for their approval.")


def _registry() -> dict[str, type[ScmProvider]]:
    from .azure_devops import AzureDevOpsProvider
    return {AzureDevOpsProvider.name: AzureDevOpsProvider}


PROVIDERS: dict[str, type[ScmProvider]] = {}  # filled on first use; tests may add a provider


def get_provider(name: str) -> ScmProvider:
    if not PROVIDERS:
        PROVIDERS.update(_registry())
    cls = PROVIDERS.get(name or "")
    if cls is None:
        raise ValueError(f"onbekende provider: {name}")
    return cls()
