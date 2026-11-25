"""Calibrate the automatic @mention on real chats: take people's messages that start with an explicit @handle,
remove it, let the router model guess the recipient, and report accuracy and coverage per threshold, and latency.

    TB_ROUTER_MODEL=router-decision python -m app.eval_router [--project ID] [--limit 200]
    TB_ROUTER_MODEL=router-decision python -m app.eval_router --smoke   # one made-up conversation, no database

In production: docker compose exec app python -m app.eval_router --smoke (the container has the managed identity).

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


async def smoke() -> None:
    """One call with a made-up conversation: shows the raw answer, the decision and the latency."""
    state = {"deelnemers": [{"id": "ralf", "naam": "Ralf", "soort": "mens", "rol": "architect"},
                            {"id": "koen", "naam": "Koen", "soort": "mens", "rol": "ontwikkelaar"},
                            {"id": "code", "naam": "code", "soort": "bot", "rol": "schrijft en test code"}],
             "gespreksgeschiedenis": [{"afzender": "code", "tekst": "@ralf hoe heet de deployment in Foundry?"}],
             "nieuw_bericht": {"afzender": "ralf", "tekst": "router-decision, je kunt nu testen"}}
    criteria = {"koen": "Het bericht is gericht aan Koen (mens), of reageert op wat die zei of vroeg.",
                "code": "Het bericht vraagt de bot code iets te doen, of beantwoordt een vraag van die bot.",
                router.GENERAL: "Het bericht is aan de hele groep gericht, of het is onduidelijk wie bedoeld wordt."}
    start = time.monotonic()
    answer = await router.ask(state, criteria)
    print(f"{answer}\nlatency {time.monotonic() - start:.2f} s, verwacht 'code'; "
          f"mention: {router.decide(answer, {'koen': False, 'code': True})}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", type=int)
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--smoke", action="store_true", help="one made-up conversation, no database")
    args = ap.parse_args()
    if not config.ROUTER_MODEL:
        raise SystemExit("Zet TB_ROUTER_MODEL op de deployment-naam van het decision-model")
    asyncio.run(smoke() if args.smoke else run(args.project, args.limit))


if __name__ == "__main__":
    main()
