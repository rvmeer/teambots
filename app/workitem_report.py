"""The weekly check on chats and work items (step 5 of docs/plans/chats-en-werkitems.md), for the bot tool
work_item_report. A planned task (schedules.py) asks a bot for it every week; the bot posts the report in the chat.

It reads with the token of whoever asked the bot, like every provider call (decision 004), and lists:
- links whose status could not be updated (sync_error);
- archived chats whose item is still open: close the item or unlink it;
- merged pull requests of the last days that refer to an item that is still open;
- open items that did not change for STALE_DAYS: the chat's items, and in Azure DevOps also the items with a tag;
- busy chats without an item, only as a suggestion: not every chat needs one (Koen)."""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import func
from sqlmodel import Session, select

from . import db
from .workitems import LinkError, _get, _mentions, _Round, _ado_web, label

STALE_DAYS = 30
BUSY_MESSAGES = 15  # text messages in the period before a chat without an item is mentioned
MAX_PRS = 50        # merged PRs whose linked items are read
MAX_LINES = 20      # per section
_OPEN_ADO = ("Proposed", "InProgress", "Resolved")


def _time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _section(title: str, lines: list[str], empty: str) -> str:
    if not lines:
        return f"**{title}**: {empty}"
    more = f"\n- … en nog {len(lines) - MAX_LINES}" if len(lines) > MAX_LINES else ""
    return f"**{title}**\n" + "\n".join(f"- {x}" for x in lines[:MAX_LINES]) + more


def _chat_ref(c: db.Chat) -> str:
    return f"#{c.id} {c.name}"


async def _ado_items(p: db.Project, user_id: int, ids: list[int], rnd: _Round) -> dict[int, dict]:
    """id -> {title, state, type, category, changed, url} for these work items, 200 per call."""
    out: dict[int, dict] = {}
    fields = "System.Id,System.Title,System.State,System.WorkItemType,System.ChangedDate"
    ids = sorted(set(ids))
    for i in range(0, len(ids), 200):
        part = ",".join(map(str, ids[i:i + 200]))
        data = await _get(p, user_id, f"_apis/wit/workitems?ids={part}&fields={fields}&errorPolicy=omit")
        for w in data.get("value") or []:
            if not w:
                continue
            f = w.get("fields") or {}
            kind = f.get("System.WorkItemType", "")
            cats = await rnd.categories(p, user_id, kind) if kind else {}
            out[int(w["id"])] = {"title": f.get("System.Title", ""), "state": f.get("System.State", ""),
                                 "type": kind, "category": cats.get(f.get("System.State", ""), ""),
                                 "changed": _time(f.get("System.ChangedDate")),
                                 "url": f"{_ado_web(p)}/_workitems/edit/{w['id']}"}
    return out


async def _ado_merged(p: db.Project, user_id: int, since: datetime) -> list[tuple[dict, list[int]]]:
    """Merged PRs closed after `since`, each with the work items it refers to (linked, or AB#<id>)."""
    data = await _get(p, user_id, f"{quote(p.scm_project)}/_apis/git/pullrequests?searchCriteria.status=completed"
                                  "&$top=100")
    prs = [pr for pr in data.get("value") or [] if (_time(pr.get("closedDate")) or since) >= since][:MAX_PRS]
    out = []
    for pr in prs:
        text = " ".join([pr.get("title") or "", pr.get("description") or "", pr.get("sourceRefName") or ""])
        ids = {int(m) for m in re.findall(r"\bAB#(\d{1,9})(?!\d)", text, re.I)}
        repo = (pr.get("repository") or {}).get("id", "")
        try:
            refs = await _get(p, user_id, f"{quote(p.scm_project)}/_apis/git/repositories/{repo}/pullRequests/"
                                          f"{int(pr['pullRequestId'])}/workitems")
            ids |= {int(r["id"]) for r in refs.get("value") or [] if str(r.get("id", "")).isdigit()}
        except LinkError:
            pass
        if ids:
            out.append((pr, sorted(ids)))
    return out


async def _ado(session: Session, p: db.Project, user: db.User, days: int, tag: str, rows, sections: list) -> None:
    rnd = _Round()
    since = db.now() - timedelta(days=days)
    merged = await _ado_merged(p, user.id, since)
    stale_ids: list[int] = []
    if tag:
        wiql = {"query": "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project AND "
                         f"[System.Tags] CONTAINS '{tag.replace(chr(39), '')}' AND [System.ChangedDate] < "
                         f"@today - {STALE_DAYS}"}
        found = await _get_post(p, user.id, f"{quote(p.scm_project)}/_apis/wit/wiql?$top=200", wiql)
        stale_ids = [int(w["id"]) for w in found.get("workItems") or []]
    linked = [int(w.ref) for w in rows]
    items = await _ado_items(p, user.id, [i for _, ids in merged for i in ids] + stale_ids + linked, rnd)
    web = _ado_web(p)

    lines = []
    for pr, ids in merged:
        open_ = [i for i in ids if items.get(i, {}).get("category") in _OPEN_ADO]
        for i in open_:
            it = items[i]
            url = f"{web}/_git/{quote((pr.get('repository') or {}).get('name', ''))}/pullrequest/{pr['pullRequestId']}"
            lines.append(f"[PR {pr['pullRequestId']}]({url}) is gemerged, maar [AB#{i} {it['title']}]({it['url']}) "
                         f"staat nog op {it['state']}")
    sections.append(_section(f"Gemergde PR's (laatste {days} dagen) met een open item", lines, "geen"))

    cutoff = db.now() - timedelta(days=STALE_DAYS)
    stale = {}
    for i in stale_ids + linked:
        it = items.get(i)
        if it and it["category"] in _OPEN_ADO and it["changed"] and it["changed"] < cutoff:
            stale[i] = it
    chats = {int(w.ref): w.chat_id for w in rows}
    lines = [f"[AB#{i} {it['title']}]({it['url']}) staat sinds {it['changed']:%d-%m-%Y} op {it['state']}"
             + (f" (chat #{chats[i]})" if i in chats else "") for i, it in sorted(stale.items())]
    what = "gekoppelde items" + (f" en items met tag {tag}" if tag else "")
    sections.append(_section(f"Open {what}, {STALE_DAYS} dagen niet veranderd", lines, "geen"))


async def _get_post(p: db.Project, user_id: int, path: str, body) -> dict:
    from .workitems import _call
    code, data = await _call(p, user_id, "POST", path, body)
    if code != 200:
        raise LinkError(f"HTTP {code}")
    return data


async def _github(session: Session, p: db.Project, user: db.User, days: int, rows, sections: list) -> None:
    from .scm.github import split_repos
    since = db.now() - timedelta(days=days)
    lines = []
    issues: dict[str, dict] = {}

    async def issue(repo: str, num: int) -> dict:
        key = f"{repo}#{num}"
        if key not in issues:
            try:
                issues[key] = await _get(p, user.id, f"repos/{p.scm_org}/{repo}/issues/{num}")
            except LinkError:
                issues[key] = {}
        return issues[key]

    for repo in split_repos(p.scm_project):
        pulls = await _get(p, user.id, f"repos/{p.scm_org}/{repo}/pulls?state=closed&sort=updated&direction=desc"
                                       "&per_page=100")
        for pr in pulls if isinstance(pulls, list) else []:
            merged = _time(pr.get("merged_at"))
            if not merged or merged < since:
                continue
            text = " ".join([pr.get("title") or "", pr.get("body") or ""])
            for num in sorted({int(n) for n in re.findall(r"(?<![\w/.-])#(\d{1,9})(?!\d)", text)}):
                if not _mentions(text, "github", f"{repo}#{num}", repo):
                    continue
                i = await issue(repo, num)
                if i.get("state") == "open" and not i.get("pull_request"):
                    lines.append(f"[PR {pr.get('number')}]({pr.get('html_url', '')}) is gemerged, maar "
                                 f"[{repo}#{num} {i.get('title', '')}]({i.get('html_url', '')}) staat nog open")
    sections.append(_section(f"Gemergde PR's (laatste {days} dagen) met een open issue", lines, "geen"))
    cutoff = db.now() - timedelta(days=STALE_DAYS)
    lines = []
    for w in rows:
        repo, num = w.ref.split("#")
        i = await issue(repo, int(num))
        changed = _time(i.get("updated_at"))
        if i.get("state") == "open" and changed and changed < cutoff:
            lines.append(f"[{w.ref} {i.get('title', '')}]({i.get('html_url', '')}) sinds {changed:%d-%m-%Y} niet "
                         f"veranderd (chat #{w.chat_id})")
    sections.append(_section(f"Open gekoppelde issues, {STALE_DAYS} dagen niet veranderd", lines, "geen"))


async def report(session: Session, p: db.Project, user: db.User, days: int = 7, tag: str = "") -> str:
    if not p.scm_provider:
        raise LinkError("dit project is niet aan Azure DevOps of GitHub gekoppeld")
    days = max(1, min(int(days or 7), 90))
    rows = session.exec(select(db.ChatWorkItem).where(db.ChatWorkItem.project_id == p.id,
                                                      db.ChatWorkItem.provider == p.scm_provider)).all()
    chats = {c.id: c for c in session.exec(select(db.Chat).where(db.Chat.project_id == p.id,
                                                                 db.Chat.deleted_at == None))}  # noqa: E711
    rows = [w for w in rows if w.chat_id in chats]
    open_rows = [w for w in rows if w.done_at is None]
    sections = [f"### Werkitems en chats, week tot {db.now():%d-%m-%Y}"]

    sections.append(_section("Koppelingen die niet bijgewerkt konden worden",
                             [f"{label(w.provider, w.ref)} in chat {_chat_ref(chats[w.chat_id])}: {w.sync_error}"
                              for w in open_rows if w.sync_error], "geen"))
    sections.append(_section("Gearchiveerde chats met een open item (sluiten of ontkoppelen?)",
                             [f"[{label(w.provider, w.ref)} {w.title}]({w.url}) staat op {w.state}; chat "
                              f"{_chat_ref(chats[w.chat_id])} is gearchiveerd"
                              for w in open_rows if chats[w.chat_id].archived_at], "geen"))
    if p.scm_provider == "azure-devops":
        await _ado(session, p, user, days, tag, open_rows, sections)
    else:
        await _github(session, p, user, days, open_rows, sections)

    since = db.now() - timedelta(days=days)
    linked = {w.chat_id for w in rows}
    counts = session.exec(select(db.Message.chat_id, func.count(db.Message.id)).where(
        db.Message.chat_id.in_([c for c in chats if c not in linked and not chats[c].archived_at]),
        db.Message.kind == "text", db.Message.created_at >= since).group_by(db.Message.chat_id)).all()
    busy = sorted(((n, cid) for cid, n in counts if n >= BUSY_MESSAGES), reverse=True)
    sections.append(_section("Drukke chats zonder item (alleen als ze over één feature of bug gaan)",
                             [f"{_chat_ref(chats[cid])}: {n} berichten" for n, cid in busy], "geen"))
    return "\n\n".join(sections)
