"""A source-control provider: Azure DevOps now, Bitbucket later. Calls always use the delegated token
of the person who addressed the bot."""
from typing import Protocol

RESPONSE_LIMIT = 20_000


class ScmProvider(Protocol):
    name: str

    async def list_projects(self, user_id: int, org: str) -> list[str]: ...
    async def api(self, user_id: int, org: str, method: str, path: str, body) -> tuple[int, str]: ...
    async def git_auth_header(self, user_id: int) -> str: ...
    def clone_url(self, org: str, project: str, repo: str) -> str: ...


def get_provider(name: str) -> ScmProvider:
    if name == "azure-devops":
        from .azure_devops import AzureDevOpsProvider
        return AzureDevOpsProvider()
    raise ValueError(f"onbekende provider: {name}")
