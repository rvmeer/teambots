"""Waking a bot when its pull request is merged or its build fails, so it never waits for that in its turn.

A coding bot used to sit in `sleep 420` until autocomplete merged its PR; to the team the bot seemed to hang
(Ralf, 30-11-2026). Now the bot reports "autocomplete staat aan" and ends its turn (rule + hook in coding.py), and
TeamBots follows the PR:
- `note_api_call` sees every scm_api call; a POST/PATCH/PUT that creates a PR or changes it (e.g. autocomplete) while
  it is open makes a PrWatch for that bot and chat. One watch per PR; the last bot that touched it is woken.
- `loop` checks the open watches every CHECK_SECONDS with the token of the person the bot worked for. Merged: one
  wake-up, then the watch is done. Abandoned or followed for MAX_AGE: done without a wake-up. A failed build (Azure
  DevOps: the latest build of refs/pull/<id>/merge; GitHub: a failed check run on the head commit): one wake-up per
  build, at most MAX_WAKES per PR so a bot that keeps breaking the build does not run forever.
- A wake-up is a message in the chat from that person with @handle of the bot in front (like a planned task,
  schedules.py), marked meta.pr_watch. While the bot is busy in that chat it is postponed to a later round, because a
  new message would interrupt the running turn.
"""
import asyncio
import json
import logging
import re
from datetime import timedelta
from urllib.parse import quote

from sqlalchemy import or_, update
from sqlmodel import Session, select

from . import auth, db

log = logging.getLogger(__name__)

CHECK_SECONDS = 60
CLAIM_SECONDS = 45  # a watch checked this recently is skipped: during a deploy two app processes run a round
MAX_AGE = timedelta(days=7)
MAX_WAKES = 5

_ADO_PR_PATH = re.compile(r"^[^?]*?/_apis/git/repositories/([^/?]+)/pullrequests(?:/(\d+))?/?(?:\?|$)", re.I)
_GH_PR_PATH = re.compile(r"^repos/([^/]+)/([^/]+)/pulls(?:/(\d+))?(?:/merge)?/?(?:\?|$)", re.I)
_ADO_PR_ID = re.compile(r'"pullRequestId"\s*:\s*(\d+)')
_ADO_REPO = re.compile(r'"repository"\s*:\s*\{[^{}]*?"name"\s*:\s*"([^"]+)"')
_STATUS = re.compile(r'"status"\s*:\s*"(\w+)"')


def _pr_of_call(provider: str, org: str, method: str, path: str, status: int, text: str) -> tuple[str, int] | None:
    """(repo, PR number) when this API call created an open PR or changed one; None otherwise."""
    if method.upper() not in ("POST", "PATCH", "PUT") or status not in (200, 201):
        return None
    if provider == "azure-devops":
        m = _ADO_PR_PATH.match(path or "")
        pr = _ADO_PR_ID.search(text or "")
        st = _STATUS.search(text or "")
        if not m or not pr or (st and st.group(1) != "active"):
            return None
        repo = _ADO_REPO.search(text or "")
        return (repo.group(1) if repo else m.group(1)), int(pr.group(1))
    m = _GH_PR_PATH.match(path or "")
    if not m or m.group(1).lower() != (org or "").lower() or path.rstrip("/").endswith("/merge"):
        return None
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict) or not data.get("number") or data.get("state") != "open":
        return None
    return m.group(2), int(data["number"])


def note_api_call(ctx, method: str, path: str, status: int, text: str) -> None:
    """Called after every scm_api call of a bot: start (or take over) following a PR it created or changed."""
    p = ctx.project
    try:
        found = _pr_of_call(p.scm_provider, p.scm_org, method, path, status, text)
    except Exception:
        log.exception("pr watch: reading the API call failed")
        return
    if not found:
        return
    repo, pr_id = found
    with Session(db.get_engine()) as session:
        w = session.exec(select(db.PrWatch).where(db.PrWatch.project_id == p.id, db.PrWatch.provider ==
                                                  p.scm_provider, db.PrWatch.pr_id == pr_id,
                                                  db.PrWatch.done_at == None)).first()  # noqa: E711
        if w is not None and w.repo.lower() != repo.lower() and p.scm_provider != "azure-devops":
            w = None  # GitHub numbers are per repo; Azure DevOps PR ids are unique in the organisation
        if w is None:
            w = db.PrWatch(project_id=p.id, chat_id=ctx.chat.id, bot_id=ctx.bot.id, user_id=ctx.requester.id,
                           provider=p.scm_provider, repo=repo, pr_id=pr_id, url=_web_url(p, repo, pr_id))
        else:
            w.chat_id, w.bot_id, w.user_id = ctx.chat.id, ctx.bot.id, ctx.requester.id
        session.add(w)
        session.commit()


def _web_url(p: db.Project, repo: str, pr_id: int) -> str:
    if p.scm_provider == "azure-devops":
        return (f"https://dev.azure.com/{quote(p.scm_org)}/{quote(p.scm_project)}/_git/{quote(repo)}"
                f"/pullrequest/{pr_id}")
    return f"https://github.com/{p.scm_org}/{repo}/pull/{pr_id}"


async def _get(p: db.Project, user_id: int, path: str) -> dict:
    from .workitems import LinkError, _get as get
    try:
        return await get(p, user_id, path)
    except LinkError as e:
        raise ValueError(str(e))


async def _state(p: db.Project, w: db.PrWatch) -> tuple[str, dict | None]:
    """("active" | "completed" | "abandoned", the latest failed build {key, name, url} or None)."""
    if p.scm_provider == "azure-devops":
        pr = await _get(p, w.user_id, f"{quote(p.scm_project)}/_apis/git/pullrequests/{w.pr_id}")
        w.repo = (pr.get("repository") or {}).get("name") or w.repo
        status = pr.get("status", "")
        if status != "active":
            return status, None
        builds = (await _get(p, w.user_id, f"{quote(p.scm_project)}/_apis/build/builds?branchName="
                                           f"refs/pull/{w.pr_id}/merge&queryOrder=queueTimeDescending&$top=1"))
        b = next(iter(builds.get("value") or []), None)
        if b and b.get("status") == "completed" and b.get("result") == "failed":
            url = ((b.get("_links") or {}).get("web") or {}).get("href", "")
            return status, {"key": f"build:{b.get('id')}", "name": f"build {b.get('buildNumber') or b.get('id')}",
                            "url": url}
        return status, None
    pr = await _get(p, w.user_id, f"repos/{p.scm_org}/{w.repo}/pulls/{w.pr_id}")
    if pr.get("merged_at"):
        return "completed", None
    if pr.get("state") != "open":
        return "abandoned", None
    sha = (pr.get("head") or {}).get("sha", "")
    runs = (await _get(p, w.user_id, f"repos/{p.scm_org}/{w.repo}/commits/{sha}/check-runs?per_page=100")
            ).get("check_runs") or [] if sha else []
    bad = [r for r in runs if r.get("conclusion") in ("failure", "timed_out")]
    if bad:
        return "active", {"key": f"checks:{sha}", "name": ", ".join(sorted({r.get("name", "") for r in bad}))[:200],
                          "url": bad[0].get("html_url", "")}
    return "active", None


def _busy(session: Session, w: db.PrWatch) -> bool:
    return session.exec(select(db.Turn.id).where(db.Turn.bot_id == w.bot_id, db.Turn.chat_id == w.chat_id,
                                                 db.Turn.status.in_(db.LIVE_TURN))).first() is not None


def _usable(session: Session, w: db.PrWatch) -> str:
    """Why this watch can no longer wake anyone, or "" when it can."""
    from . import access
    p, chat, bot = (session.get(db.Project, w.project_id), session.get(db.Chat, w.chat_id),
                    session.get(db.Bot, w.bot_id))
    if p is None or p.archived_at or p.scm_provider != w.provider:
        return "project is weg of anders gekoppeld"
    if chat is None or chat.deleted_at or chat.archived_at:
        return "chat is weg of gearchiveerd"
    if bot is None or bot.deleted_at:
        return "bot is weg"
    user = session.get(db.User, w.user_id)
    if user is None or access.membership(session, user, p.id) is None:
        return "persoon is geen lid meer"
    return ""


def _wake(session: Session, w: db.PrWatch, text: str, event: str) -> None:
    """Post the wake-up as the person the bot worked for; the bot starts like for a typed message."""
    from . import agent
    p, bot = session.get(db.Project, w.project_id), session.get(db.Bot, w.bot_id)
    m = agent.add_message(session, p.id, chat_id=w.chat_id, author_user_id=w.user_id, kind="text",
                          content=f"@{bot.handle} {text}",
                          meta={"pr_watch": {"id": w.id, "pr": w.pr_id, "repo": w.repo, "event": event}})
    agent.on_human_message(session, p, m)


def _note_merge(session: Session, w: db.PrWatch) -> None:
    """A line in the chat's notes (chat_notes.py), so the chat keeps track of what was merged."""
    from . import chat_notes
    try:
        chat = session.get(db.Chat, w.chat_id)
        if chat is None or chat.archived_at or chat.deleted_at:
            return
        chat_notes.append_notes(session, chat, f"{_pr(w)} gemerged ({db.now():%d-%m-%Y})",
                                session.get(db.User, w.user_id), session.get(db.Bot, w.bot_id))
        session.commit()
        chat_notes.changed(chat)
    except Exception:
        log.exception("could not note the merge of PR %s", w.pr_id)
        session.rollback()


def _pr(w: db.PrWatch) -> str:
    return f"[PR {w.pr_id}{f' ({w.repo})' if w.repo else ''}]({w.url})"


async def check(session: Session, w: db.PrWatch) -> None:
    """One look at one watch; wakes the bot when something happened."""
    reason = _usable(session, w)
    if not reason and db.naive_utc(w.created_at) < db.naive_utc(db.now() - MAX_AGE):
        reason = f"na {MAX_AGE.days} dagen niet meer gevolgd"
    if reason:
        w.done_at, w.sync_error = db.now(), reason
        session.add(w)
        session.commit()
        return
    p = session.get(db.Project, w.project_id)
    status, failed = await _state(p, w)
    w.sync_error = ""
    if status == "completed":
        if _busy(session, w):
            return session.commit()  # next round
        w.done_at = db.now()
        session.add(w)
        session.commit()
        _note_merge(session, w)
        _wake(session, w, f"{_pr(w)} is gemerged. Rond af wat er nog moet gebeuren; is er niets meer te doen, "
                          "zeg dat dan kort.", "merged")
    elif status != "active":
        w.done_at, w.sync_error = db.now(), f"PR is {status or 'weg'}"
    elif failed and failed["key"] not in (w.seen or []):
        if w.wakes >= MAX_WAKES:
            w.done_at, w.sync_error = db.now(), f"build faalde al {MAX_WAKES} keer; niet meer gewekt"
        elif _busy(session, w):
            return session.commit()
        else:
            w.seen, w.wakes = [*(w.seen or []), failed["key"]], w.wakes + 1
            session.add(w)
            session.commit()
            link = f"[{failed['name']}]({failed['url']})" if failed["url"] else failed["name"]
            _wake(session, w, f"de build van {_pr(w)} is mislukt: {link}. Zoek uit wat er mis is en los het op, "
                              "of meld waarom dat niet lukt.", "build_failed")
            return
    session.add(w)
    session.commit()


def _claim(session: Session, w: db.PrWatch) -> bool:
    now = db.now()
    r = session.exec(update(db.PrWatch).where(
        db.PrWatch.id == w.id, db.PrWatch.done_at == None,  # noqa: E711
        or_(db.PrWatch.synced_at == None,  # noqa: E711
            db.PrWatch.synced_at <= now - timedelta(seconds=CLAIM_SECONDS))).values(synced_at=now))
    session.commit()
    session.refresh(w)
    return r.rowcount == 1


def _failed(session: Session, w: db.PrWatch, error: str) -> None:
    session.rollback()
    w = session.get(db.PrWatch, w.id)
    if w is not None:
        w.sync_error = error[:500]
        session.add(w)
        session.commit()


async def check_all() -> int:
    """One round over every open watch. Must run on the event loop. Returns how many were checked."""
    from . import agent
    if agent.shutting_down():
        return 0
    with Session(db.get_engine()) as session:
        rows = session.exec(select(db.PrWatch).where(db.PrWatch.done_at == None)  # noqa: E711
                            .order_by(db.PrWatch.id)).all()
        for w in rows:
            if not _claim(session, w):
                continue
            try:
                await check(session, w)
            except auth.ReloginRequired:
                _failed(session, w, "het token van deze persoon is verlopen; die moet opnieuw inloggen")
            except ValueError as e:
                _failed(session, w, str(e))
            except Exception as e:
                log.exception("pr watch %s failed", w.id)
                _failed(session, w, f"fout: {e}")
        return len(rows)


async def loop() -> None:
    while True:
        await asyncio.sleep(CHECK_SECONDS)
        try:
            await check_all()
        except Exception:
            log.exception("pr watch round failed")
