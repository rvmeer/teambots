"""Calibrate the automatic @mention on real chats: take people's messages that start with an explicit @handle,
remove it, let the router model guess the recipient, and report accuracy and coverage per threshold, and latency.

    TB_ROUTER_MODEL=router-decision python -m scripts.eval_router [--project ID] [--limit 200]

Reads the TeamBots database (TB_DB_URL / TB_DATA_DIR) and calls the decision model with the server's credential.
Only reads; nothing is written to the database or the chats.
"""
import argparse
import asyncio
import re
import statistics
import time

from sqlmodel import Session, select

from app import config, db, router
from app.agent import names_anyone

LEADING = re.compile(r"^\s*@([a-z0-9][a-z0-9-]*)\b[\s,:]*", re.IGNORECASE)
THRESHOLDS = [0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95]


def samples(session: Session, project_id: int | None, limit: int) -> list[tuple[db.Message, str, str]]:
    """(message, expected handle, text without it) for people's messages that start with exactly one @handle."""
    q = select(db.Message, db.Chat).join(db.Chat, db.Chat.id == db.Message.chat_id).where(
        db.Message.kind == "text", db.Message.author_user_id != None, db.Chat.deleted_at == None)  # noqa: E711
    if project_id:
        q = q.where(db.Chat.project_id == project_id)
    out = []
    for m, _ in session.exec(q.order_by(db.Message.id.desc())).all():
        if (m.meta or {}).get("auto_mention"):
            continue
        hit = LEADING.match(m.content or "")
        rest = (m.content or "")[hit.end():] if hit else ""
        if hit and rest.strip() and not names_anyone(rest):
            out.append((m, hit.group(1).lower(), rest))
        if len(out) >= limit:
            break
    return out


async def run(project_id: int | None, limit: int) -> None:
    if not config.ROUTER_MODEL:
        raise SystemExit("Zet TB_ROUTER_MODEL op de deployment-naam van het decision-model")
    results, latencies, errors = [], [], 0
    with Session(db.get_engine()) as session:
        for m, expected, text in samples(session, project_id, limit):
            chat = session.get(db.Chat, m.chat_id)
            project = session.get(db.Project, chat.project_id)
            author = session.get(db.User, m.author_user_id)
            request = router.build_request(session, project, chat.id, author, text, upto_id=m.id)
            if request is None:
                continue
            state, criteria, kinds = request
            if expected not in kinds:
                continue  # a handle that no longer exists
            start = time.monotonic()
            try:
                answer = await router.ask(state, criteria)
            except Exception as e:  # noqa: BLE001
                errors += 1
                print(f"fout bij bericht {m.id}: {e or type(e).__name__}")
                continue
            latencies.append(time.monotonic() - start)
            top = answer.probabilities.get(answer.choice, answer.confidence)
            second = max((p for k, p in answer.probabilities.items() if k != answer.choice), default=0.0)
            results.append((expected, answer.choice, top, top - second, kinds[expected]))
    if not results:
        raise SystemExit(f"Geen bruikbare berichten gevonden ({errors} fouten)")
    print(f"\n{len(results)} berichten, {errors} fouten, latency mediaan {statistics.median(latencies):.2f} s, "
          f"p90 {sorted(latencies)[int(len(latencies) * 0.9)]:.2f} s")
    print(f"top-1 juist zonder drempel: {sum(e == c for e, c, *_ in results) / len(results):.0%}\n")
    print("drempel  marge  | toegevoegd  juist van toegevoegd | bots: toegevoegd juist")
    for t in THRESHOLDS:
        for margin in (0.0, config.ROUTER_MARGIN):
            added = [r for r in results if r[1] != router.GENERAL and r[2] >= t and r[3] >= margin]
            right = [r for r in added if r[0] == r[1]]
            bots = [r for r in added if r[4]]
            print(f"  {t:.2f}   {margin:.2f}  |  {len(added) / len(results):6.0%}  "
                  f"{(len(right) / len(added)) if added else 0:12.0%}           |  {len(bots):5d}  "
                  f"{sum(r[0] == r[1] for r in bots):5d}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", type=int)
    ap.add_argument("--limit", type=int, default=200)
    args = ap.parse_args()
    asyncio.run(run(args.project, args.limit))


if __name__ == "__main__":
    main()
