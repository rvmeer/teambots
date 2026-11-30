"""Chats linked to Azure DevOps work items or GitHub issues, and their status following the pull requests.

A chat is where the work is discussed; the work item says what is built and how far it is. A link (ChatWorkItem)
ties the two together, made by a person (chat menu, new chat from an item) or a bot (tool link_work_item). Not
every chat needs one.

Every SYNC_SECONDS the app looks at the open linked items, with the token of whoever made the link (decision 004),
and finds the pull requests that refer to them:
- Azure DevOps: PRs linked to the work item (ArtifactLink relation, e.g. workItemRefs at creation) and PRs whose
  title, description or branch mentions `AB#<id>`.
- GitHub: PRs in the same repo whose title or body mentions `#<n>` (`Closes #12`) or `<repo>#<n>`.
Then the item moves on by itself, no person has to keep it up to date (Koen, 28-11-2026):
- a PR is open and the item is still new (Azure DevOps state category Proposed): first InProgress state;
- at least one PR is merged and none is open any more: first Completed state (GitHub: issue closed).
Each change gets a note in the item's history (Azure DevOps) or a comment (GitHub) with a link to the chat, and a
notice in the chat. An item that is done (or removed, or closed) is no longer followed."""
import asyncio
import json
import logging
import re
from html import escape as _html
from urllib.parse import quote, unquote

from sqlmodel import Session, select

from . import auth, config, db, events

log = logging.getLogger(__name__)

SYNC_SECONDS = 600
CLAIM_SECONDS = 300  # an item synced this recently is skipped: during a deploy two app processes run a round
PR_SCAN = 100  # most recent pull requests read per Azure DevOps project / GitHub repo per round
TITLE_MAX = 200

_ADO_URL = re.compile(r"_workitems/edit/(\d+)")
_ADO_REF = re.compile(r"^(?:AB)?#?(\d{1,9})$", re.I)
_GH_URL = re.compile(r"github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)/(?:issues|pull)/(\d+)")
_GH_REF = re.compile(r"^(?:(?:([A-Za-z0-9-]+)/)?([A-Za-z0-9._-]+))?#(\d{1,9})$")


class LinkError(ValueError):
    pass


# --- references -------------------------------------------------------------------------------------------------

def parse_ref(p: db.Project, text: str) -> str:
    """The stored form of what a person or bot typed: "123" for Azure DevOps, "<repo>#12" for GitHub."""
    text = (text or "").strip()
    if not p.scm_provider:
        raise LinkError("dit project is niet aan Azure DevOps of GitHub gekoppeld")
    if p.scm_provider == "azure-devops":
        m = _ADO_URL.search(text) or _ADO_REF.match(text)
        if not m:
            raise LinkError(f"geen Azure DevOps-werkitem: {text} (gebruik AB#123, 123 of de link)")
        return str(int(m.group(1)))
    from .scm.github import split_repos
    repos = {r.lower(): r for r in split_repos(p.scm_project)}
    m = _GH_URL.search(text)
    if m:
        owner, repo, num = m.groups()
    else:
        m = _GH_REF.match(text) or (re.match(r"^(\d{1,9})$", text) and _GH_REF.match("#" + text))
        if not m:
            raise LinkError(f"geen GitHub-issue: {text} (gebruik repo#12 of de link)")
        owner, repo, num = m.groups()
        if not repo:
            if len(repos) != 1:
                raise LinkError(f"welke repo? Schrijf repo#{num}; gekoppeld: {', '.join(repos.values())}")
            repo = next(iter(repos.values()))
    if owner and owner.lower() != (p.scm_org or "").lower() or repo.lower() not in repos:
        raise LinkError(f"{repo} hoort niet bij dit project; gekoppeld: {', '.join(repos.values())}")
    return f"{repos[repo.lower()]}#{int(num)}"


def label(provider: str, ref: str) -> str:
    return f"AB#{ref}" if provider == "azure-devops" else ref


def item_out(w: db.ChatWorkItem) -> dict:
    return {"id": w.id, "chat_id": w.chat_id, "ref": w.ref, "label": label(w.provider, w.ref), "title": w.title,
            "state": w.state, "url": w.url, "done": w.done_at is not None, "prs": w.prs or [],
            "error": w.sync_error}


def chat_items(session: Session, chat_ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    if not chat_ids:
        return out
    for w in session.exec(select(db.ChatWorkItem).where(db.ChatWorkItem.chat_id.in_(chat_ids))
                          .order_by(db.ChatWorkItem.id)):
        out.setdefault(w.chat_id, []).append(item_out(w))
    return out


def chat_url(chat: db.Chat) -> str:
    return f"{config.PUBLIC_URL}/?project={chat.project_id}&chat={chat.id}"


# --- provider calls ---------------------------------------------------------------------------------------------

async def _call(p: db.Project, user_id: int, method: str, path: str, body=None) -> tuple[int, dict]:
    from .scm.base import get_provider
    provider = get_provider(p.scm_provider)
    if p.scm_provider == "azure-devops":
        code, text = await provider._request(user_id, p.scm_org, method, path, body)
    else:
        code, text = await provider._request(user_id, method, path, body)
    try:
        data = json.loads(text) if text else {}
    except json.JSONDecodeError:
        data = {}
    return code, data


async def _get(p: db.Project, user_id: int, path: str) -> dict:
    code, data = await _call(p, user_id, "GET", path)
    if code == 404:
        raise LinkError("niet gevonden, of je hebt er geen toegang toe")
    if code in (401, 403):
        raise LinkError("geen toegang met jouw account")
    if code != 200:
        raise LinkError(f"HTTP {code}")
    return data


def _ado_web(p: db.Project) -> str:
    return f"https://dev.azure.com/{quote(p.scm_org)}/{quote(p.scm_project)}"


async def fetch_item(p: db.Project, user_id: int, ref: str) -> dict:
    """title, state, type, url, done and the raw relations of one item."""
    if p.scm_provider == "azure-devops":
        data = await _get(p, user_id, f"{quote(p.scm_project)}/_apis/wit/workitems/{int(ref)}?$expand=relations")
        f = data.get("fields") or {}
        return {"title": f.get("System.Title", ""), "state": f.get("System.State", ""),
                "type": f.get("System.WorkItemType", ""), "url": f"{_ado_web(p)}/_workitems/edit/{int(ref)}",
                "relations": data.get("relations") or []}
    repo, num = ref.split("#")
    data = await _get(p, user_id, f"repos/{p.scm_org}/{repo}/issues/{int(num)}")
    if data.get("pull_request"):
        raise LinkError(f"{ref} is een pull request, geen issue")
    return {"title": data.get("title", ""), "state": data.get("state", ""), "type": "issue",
            "url": data.get("html_url") or f"https://github.com/{p.scm_org}/{repo}/issues/{int(num)}",
            "relations": []}


# --- linking ----------------------------------------------------------------------------------------------------

async def link(session: Session, chat: db.Chat, user: db.User, text: str, by_bot: db.Bot | None = None
               ) -> db.ChatWorkItem:
    """Links the item to the chat after checking with the person's token that it exists and they can see it."""
    p = session.get(db.Project, chat.project_id)
    ref = parse_ref(p, text)
    existing = session.exec(select(db.ChatWorkItem).where(db.ChatWorkItem.chat_id == chat.id,
                                                          db.ChatWorkItem.ref == ref)).first()
    if existing:
        return existing
    item = await fetch_item(p, user.id, ref)
    w = db.ChatWorkItem(project_id=p.id, chat_id=chat.id, provider=p.scm_provider, ref=ref,
                        title=item["title"][:TITLE_MAX], state=item["state"], url=item["url"], linked_by=user.id,
                        synced_at=db.now())
    session.add(w)
    session.commit()
    session.refresh(w)
    who = f"{by_bot.name} namens {user.name or user.email}" if by_bot else (user.name or user.email)
    notice(session, chat, f"{who} koppelde [{label(w.provider, ref)} {w.title}]({w.url}) aan deze chat.", w)
    events.publish(p.id, {"type": "chats"})
    return w


def unlink(session: Session, chat: db.Chat, item_id: int, user: db.User) -> None:
    w = session.get(db.ChatWorkItem, item_id)
    if w is None or w.chat_id != chat.id:
        raise LinkError("koppeling niet gevonden")
    session.delete(w)
    session.commit()
    notice(session, chat, f"{user.name or user.email} haalde de koppeling met {label(w.provider, w.ref)} weg.")
    events.publish(chat.project_id, {"type": "chats"})


def find_chat(session: Session, project_id: int, ref: str) -> db.Chat | None:
    """The chat already linked to this item (the oldest one still there), for "chat bij een werkitem"."""
    for w in session.exec(select(db.ChatWorkItem).where(db.ChatWorkItem.project_id == project_id,
                                                        db.ChatWorkItem.ref == ref).order_by(db.ChatWorkItem.id)):
        c = session.get(db.Chat, w.chat_id)
        if c and c.deleted_at is None:
            return c
    return None


def notice(session: Session, chat: db.Chat, text: str, w: db.ChatWorkItem | None = None) -> None:
    from . import agent
    agent.add_message(session, chat.project_id, chat_id=chat.id, kind="notice", content=text,
                      meta={"work_item": w.id} if w else {})


def archived_notice(session: Session, chat: db.Chat) -> None:
    """Archiving a chat whose item is still open: say so, the weekly report lists it too (plan step 2)."""
    rows = session.exec(select(db.ChatWorkItem).where(db.ChatWorkItem.chat_id == chat.id,
                                                      db.ChatWorkItem.done_at == None)).all()  # noqa: E711
    if rows:
        names = ", ".join(f"[{label(w.provider, w.ref)} {w.title}]({w.url}) ({w.state})" for w in rows)
        notice(session, chat, f"Gearchiveerd terwijl {names} nog openstaat. Is het klaar, sluit het dan; anders "
                              "ontkoppelen of de chat terughalen.")


NOTE_MAX = 4000


async def add_note(session: Session, chat: db.Chat, user: db.User, bot: db.Bot, text: str, ref: str = "") -> str:
    """Writes a short summary (a decision, what a merge brought) to the chat's open items, with a link to the chat:
    Azure DevOps in the item's history, GitHub as a comment. Under the name of the person the bot works for."""
    text = (text or "").strip()
    if not text:
        raise LinkError("text is leeg")
    if len(text) > NOTE_MAX:
        raise LinkError(f"notitie is {len(text)} tekens, het maximum is {NOTE_MAX}; houd het kort, het verhaal staat "
                        "in de chat")
    p = session.get(db.Project, chat.project_id)
    rows = session.exec(select(db.ChatWorkItem).where(db.ChatWorkItem.chat_id == chat.id)
                        .order_by(db.ChatWorkItem.id)).all()
    if ref:
        want = parse_ref(p, ref)
        rows = [w for w in rows if w.ref == want]
    if not rows:
        raise LinkError("deze chat heeft " + ("dat item niet gekoppeld" if ref else "geen gekoppeld item; koppel het "
                                              "eerst met link_work_item"))
    who = f"{bot.name} namens {user.name or user.email}"
    link_ = chat_url(chat)
    done = []
    for w in rows:
        if w.provider != p.scm_provider:
            continue
        if w.provider == "azure-devops":
            html = _html(text).replace("\n", "<br>")
            body = [{"op": "add", "path": "/fields/System.History",
                     "value": f'{html}<br><br><i>{_html(who)}, chat <a href="{link_}">#{chat.id} '
                              f'{_html(chat.name)}</a></i>'}]
            code, data = await _call(p, user.id, "PATCH", f"{quote(p.scm_project)}/_apis/wit/workitems/{int(w.ref)}",
                                     body)
        else:
            repo, num = w.ref.split("#")
            code, data = await _call(p, user.id, "POST", f"repos/{p.scm_org}/{repo}/issues/{int(num)}/comments",
                                     {"body": f"{text}\n\n_{who}, chat [#{chat.id} {chat.name}]({link_})_"})
        if code not in (200, 201):
            raise LinkError(f"notitie bij {label(w.provider, w.ref)} lukte niet: HTTP {code} "
                            f"{(data.get('message') or '')[:200]}")
        done.append(label(w.provider, w.ref))
    notice(session, chat, f"{who} schreef een notitie bij {', '.join(done)}.")
    return ", ".join(done)


def prompt(session: Session, bot: db.Bot, project: db.Project, chat_id: int) -> str:
    """What a bot with repo access needs to know about the chat's items, so its PRs refer to them."""
    from .scm.tools import scm_enabled
    if not scm_enabled(bot, project):
        return ""
    rows = session.exec(select(db.ChatWorkItem).where(db.ChatWorkItem.chat_id == chat_id)).all()
    if not rows:
        return ("## Work items\nThis chat is not linked to a work item or issue. When it is about one, link it with "
                "link_work_item, so its status follows the pull requests. Small questions need none.")
    items = "\n".join(f"- {label(w.provider, w.ref)} {w.title} ({w.state})" for w in rows)
    if project.scm_provider == "azure-devops":
        how = ("Mention `AB#<id>` in commit messages and in the description of every pull request for it, and link "
               "it when you create the PR (`workItemRefs: [{\"id\": \"<id>\"}]`).")
    else:
        how = "Put `Closes #<n>` in the description of the pull request that finishes it."
    return (f"## Work items of this chat\n{items}\n{how} TeamBots then moves the item to in progress while the PR "
            "is open and to done after the merge; do not change its state yourself. When a decision is taken here "
            "or a PR for it is merged, write a short summary (what and why, a few lines) to the item with "
            "work_item_note; the full story stays in the chat.")


# --- following the pull requests --------------------------------------------------------------------------------

def _mentions(text: str, provider: str, ref: str, repo: str = "") -> bool:
    if provider == "azure-devops":
        return re.search(rf"\bAB#{int(ref)}(?!\d)", text or "", re.I) is not None
    r, num = ref.split("#")
    if repo.lower() != r.lower():
        return re.search(rf"(?<![\w.-]){re.escape(r)}#{int(num)}(?!\d)", text or "", re.I) is not None
    return re.search(rf"(?<![\w/.-])(?:{re.escape(r)})?#{int(num)}(?!\d)", text or "", re.I) is not None


def _ado_pr(p: db.Project, pr: dict) -> dict:
    repo = (pr.get("repository") or {}).get("name", "")
    return {"id": pr.get("pullRequestId"), "repo": repo, "title": pr.get("title", ""),
            "status": pr.get("status", ""),  # active | completed | abandoned
            "url": f"{_ado_web(p)}/_git/{quote(repo)}/pullrequest/{pr.get('pullRequestId')}"}


def _gh_pr(pr: dict, repo: str) -> dict:
    status = "completed" if pr.get("merged_at") else "active" if pr.get("state") == "open" else "abandoned"
    return {"id": pr.get("number"), "repo": repo, "title": pr.get("title", ""), "status": status,
            "url": pr.get("html_url", "")}


class _Round:
    """One sync round: PR lists and state categories are read once per project, not per item."""

    def __init__(self):
        self.prs: dict = {}
        self.states: dict = {}

    async def recent_prs(self, p: db.Project, user_id: int, repo: str = "") -> list[dict]:
        key = (p.id, repo)
        if key not in self.prs:
            if p.scm_provider == "azure-devops":
                data = await _get(p, user_id, f"{quote(p.scm_project)}/_apis/git/pullrequests"
                                              f"?searchCriteria.status=all&$top={PR_SCAN}")
            else:
                data = {"value": await _get(p, user_id, f"repos/{p.scm_org}/{repo}/pulls?state=all&sort=updated"
                                                        f"&direction=desc&per_page={PR_SCAN}")}
            self.prs[key] = data.get("value") or []
        return self.prs[key]

    async def categories(self, p: db.Project, user_id: int, kind: str) -> dict[str, str]:
        """state name -> category (Proposed, InProgress, Resolved, Completed, Removed) for a work item type."""
        key = (p.id, kind)
        if key not in self.states:
            data = await _get(p, user_id, f"{quote(p.scm_project)}/_apis/wit/workitemtypes/{quote(kind)}/states")
            self.states[key] = {s.get("name", ""): s.get("category", "") for s in data.get("value") or []}
        return self.states[key]


async def _ado_linked_prs(p: db.Project, user_id: int, ref: str, relations: list, rnd: _Round) -> list[dict]:
    found: dict[int, dict] = {}
    for rel in relations:
        url = unquote(rel.get("url") or "")
        if rel.get("rel") == "ArtifactLink" and url.startswith("vstfs:///Git/PullRequestId/"):
            pr_id = url.rsplit("/", 1)[-1]
            if pr_id.isdigit() and int(pr_id) not in found:
                try:
                    found[int(pr_id)] = _ado_pr(p, await _get(p, user_id, f"{quote(p.scm_project)}/_apis/git/"
                                                                           f"pullrequests/{int(pr_id)}"))
                except LinkError:
                    pass  # a PR in a repo this person cannot see
    for pr in await rnd.recent_prs(p, user_id):
        text = " ".join([pr.get("title") or "", pr.get("description") or "", pr.get("sourceRefName") or ""])
        if pr.get("pullRequestId") not in found and _mentions(text, "azure-devops", ref):
            found[pr["pullRequestId"]] = _ado_pr(p, pr)
    return sorted(found.values(), key=lambda x: x["id"])


async def _gh_linked_prs(p: db.Project, user_id: int, ref: str, rnd: _Round) -> list[dict]:
    from .scm.github import split_repos
    found = []
    for repo in split_repos(p.scm_project):
        for pr in await rnd.recent_prs(p, user_id, repo):
            text = " ".join([pr.get("title") or "", pr.get("body") or ""])
            if _mentions(text, "github", ref, repo):
                found.append(_gh_pr(pr, repo))
    return found


def _pr_text(prs: list[dict]) -> str:
    return ", ".join(f"PR {x['id']}" + (f" ({x['repo']})" if x["repo"] else "") for x in prs)


async def sync_item(session: Session, w: db.ChatWorkItem, rnd: _Round | None = None) -> None:
    rnd = rnd or _Round()
    p = session.get(db.Project, w.project_id)
    chat = session.get(db.Chat, w.chat_id)
    if p is None or chat is None or chat.deleted_at or p.scm_provider != w.provider:
        w.done_at, w.sync_error = db.now(), "chat of projectkoppeling bestaat niet meer"
        session.add(w)
        session.commit()
        return
    item = await fetch_item(p, w.linked_by, w.ref)
    w.title, w.state, w.url = item["title"][:TITLE_MAX], item["state"], item["url"]
    before = {(x["id"], x["status"]) for x in (w.prs or [])}
    change, note = None, ""
    if w.provider == "azure-devops":
        prs = await _ado_linked_prs(p, w.linked_by, w.ref, item["relations"], rnd)
        cats = await rnd.categories(p, w.linked_by, item["type"])
        cat = cats.get(item["state"], "")
        active = [x for x in prs if x["status"] == "active"]
        merged = [x for x in prs if x["status"] == "completed"]
        if cat in ("Completed", "Removed"):
            w.done_at = db.now()
        elif merged and not active:
            change = next((s for s, c in cats.items() if c == "Completed"), None)
            note = f"{_pr_text(merged)} gemerged"
        elif (active or merged) and cat == "Proposed":
            change = next((s for s, c in cats.items() if c == "InProgress"), None)
            note = f"{_pr_text(active)} geopend"
        if change:
            link_ = chat_url(chat)
            history = f'TeamBots: status naar {change}, {note}. Chat: <a href="{link_}">#{chat.id} {_html(chat.name)}</a>'
            code, data = await _call(p, w.linked_by, "PATCH", f"{quote(p.scm_project)}/_apis/wit/workitems/"
                                     f"{int(w.ref)}", [{"op": "add", "path": "/fields/System.State", "value": change},
                                                       {"op": "add", "path": "/fields/System.History",
                                                        "value": history}])
            if code != 200:
                raise LinkError(f"status naar {change} zetten lukte niet: HTTP {code} "
                                f"{(data.get('message') or '')[:200]}")
            w.state = change
            if cats.get(change) == "Completed":
                w.done_at = db.now()
    else:
        prs = await _gh_linked_prs(p, w.linked_by, w.ref, rnd)
        active = [x for x in prs if x["status"] == "active"]
        merged = [x for x in prs if x["status"] == "completed"]
        if item["state"] == "closed":
            w.done_at = db.now()
        elif merged and not active:
            repo, num = w.ref.split("#")
            link_ = chat_url(chat)
            code, _ = await _call(p, w.linked_by, "POST", f"repos/{p.scm_org}/{repo}/issues/{int(num)}/comments",
                                  {"body": f"TeamBots: gesloten, {_pr_text(merged)} gemerged. Chat: "
                                           f"[#{chat.id} {chat.name}]({link_})"})
            code, data = await _call(p, w.linked_by, "PATCH", f"repos/{p.scm_org}/{repo}/issues/{int(num)}",
                                     {"state": "closed", "state_reason": "completed"})
            if code != 200:
                raise LinkError(f"issue sluiten lukte niet: HTTP {code} {(data.get('message') or '')[:200]}")
            change, note, w.state, w.done_at = "closed", f"{_pr_text(merged)} gemerged", "closed", db.now()
    w.prs = prs
    w.synced_at, w.sync_error = db.now(), ""
    session.add(w)
    session.commit()
    name = f"[{label(w.provider, w.ref)} {w.title}]({w.url})"
    if change:
        notice(session, chat, f"{name} staat nu op **{change}**: {note}.", w)
    elif w.done_at:
        notice(session, chat, f"{name} is {w.state}; TeamBots volgt het niet meer.", w)
    if change or w.done_at or before != {(x["id"], x["status"]) for x in prs}:
        events.publish(p.id, {"type": "chats"})


async def sync_all() -> int:
    """One round over every followed item. Returns how many were checked."""
    with Session(db.get_engine()) as session:
        rows = session.exec(select(db.ChatWorkItem).where(db.ChatWorkItem.done_at == None)  # noqa: E711
                            .order_by(db.ChatWorkItem.project_id, db.ChatWorkItem.id)).all()
        rnd = _Round()
        for w in rows:
            if not _claim(session, w):
                continue
            try:
                await sync_item(session, w, rnd)
            except auth.ReloginRequired:
                _failed(session, w, "het token van wie koppelde is verlopen; die persoon moet opnieuw inloggen")
            except (LinkError, ValueError) as e:
                _failed(session, w, str(e))
            except Exception as e:
                log.exception("work item %s sync failed", w.id)
                _failed(session, w, f"fout: {e}")
        return len(rows)


def _claim(session: Session, w: db.ChatWorkItem) -> bool:
    """Takes the item for this round with a conditional UPDATE, so another process does not handle it too."""
    from datetime import timedelta
    from sqlalchemy import or_, update
    now = db.now()
    r = session.exec(update(db.ChatWorkItem).where(
        db.ChatWorkItem.id == w.id, db.ChatWorkItem.done_at == None,  # noqa: E711
        or_(db.ChatWorkItem.synced_at == None,  # noqa: E711
            db.ChatWorkItem.synced_at <= now - timedelta(seconds=CLAIM_SECONDS)))
        .values(synced_at=now))
    session.commit()
    session.refresh(w)
    return r.rowcount == 1


def _failed(session: Session, w: db.ChatWorkItem, error: str) -> None:
    session.rollback()
    w = session.get(db.ChatWorkItem, w.id)
    if w is not None:
        w.sync_error, w.synced_at = error[:500], db.now()
        session.add(w)
        session.commit()


async def sync_loop():
    while True:
        await asyncio.sleep(SYNC_SECONDS)
        try:
            await sync_all()
        except Exception:
            log.exception("work item sync failed")
