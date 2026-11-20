"""Source-control tools for bots (filled in with the DevOps link)."""


def scm_definitions(bot, project) -> list[dict]:
    return []


def scm_approval_policy(name: str, args: dict) -> str:
    return "default"


async def execute_scm(ctx, name: str, args: dict) -> str | None:
    return None


def scm_prompt(bot, project) -> str:
    return ""
