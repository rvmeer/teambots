"""Open PRs that change a result's repo file, read with the viewer's delegated account."""
import asyncio
from urllib.parse import quote

from .. import db
from ..workitems import _get
from .base import get_provider

PAGE_SIZE = 100
MAX_PAGES = 30


async def for_file(project: db.Project, user_id: int, repo: str, path: str) -> list[dict]:
    provider = get_provider(project.scm_provider)
    allowed = provider.repos(project.scm_project)
    if allowed is not None and repo.lower() not in {r.lower() for r in allowed}:
        raise ValueError("Deze repo is niet aan het project gekoppeld")
    ado = project.scm_provider == "azure-devops"
    if not ado and project.scm_provider != "github":
        raise ValueError("Deze provider ondersteunt geen bestandsreviews")
    base = (f"{quote(project.scm_project, safe='')}/_apis/git/repositories/{quote(repo, safe='')}"
            if ado else f"repos/{quote(project.scm_org, safe='')}/{quote(repo, safe='')}")
    prs = []
    for page in range(MAX_PAGES):
        query = (f"pullrequests?searchCriteria.status=active&$top={PAGE_SIZE}&$skip={page * PAGE_SIZE}" if ado
                 else f"pulls?state=open&per_page={PAGE_SIZE}&page={page + 1}")
        data = await _get(project, user_id, f"{base}/{query}")
        rows = data["value"] if ado else data
        prs.extend(rows)
        if len(rows) < PAGE_SIZE:
            break
    else:
        raise RuntimeError("Te veel open PR's om volledig te controleren")

    slots = asyncio.Semaphore(4)

    async def match(pr: dict) -> dict | None:
        async with slots:
            number = int(pr["pullRequestId"] if ado else pr["number"])
            if ado:
                root = f"{base}/pullrequests/{number}"
                data = await _get(project, user_id, f"{root}/iterations")
                if not data["value"]:
                    raise RuntimeError(f"PR {number} heeft geen leesbare iteraties")
                iteration = max(i["id"] for i in data["value"])
                skip = 0
                for _ in range(MAX_PAGES):
                    changes = await _get(project, user_id, f"{root}/iterations/{iteration}/changes"
                                         f"?$compareTo=0&$top={PAGE_SIZE}&$skip={skip}")
                    if any(path in (((c.get("item") or {}).get("path") or "").lstrip("/"),
                                    (c.get("originalPath") or "").lstrip("/"))
                           for c in changes["changeEntries"]):
                        break
                    skip = changes.get("nextSkip", 0)
                    if not skip:
                        return None
                else:
                    raise RuntimeError(f"Te veel bestanden in PR {number} om volledig te controleren")
                url = f"{provider.web_url(project.scm_org, project.scm_project)}/_git/{quote(repo)}/pullrequest/{number}"
            else:
                if pr.get("changed_files", 0) > 3000:
                    raise RuntimeError(f"GitHub kan niet alle bestanden van PR {number} tonen")
                for page in range(MAX_PAGES):
                    files = await _get(project, user_id, f"{base}/pulls/{number}/files"
                                       f"?per_page={PAGE_SIZE}&page={page + 1}")
                    if any(path in (f["filename"], f.get("previous_filename")) for f in files):
                        break
                    if len(files) < PAGE_SIZE:
                        return None
                else:
                    raise RuntimeError(f"Te veel bestanden in PR {number} om volledig te controleren")
                url = f"https://github.com/{quote(project.scm_org)}/{quote(repo)}/pull/{number}"
            return {"id": number, "title": pr["title"], "url": url}

    return [pr for pr in await asyncio.gather(*(match(pr) for pr in prs)) if pr is not None]
