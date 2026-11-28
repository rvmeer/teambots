from sqlmodel import Session

from app import db, telemetry, usage
from tests.helpers import agent_env, bot_texts, make_bot, setup_project, wait_for  # noqa: F401
from tests.test_scm import _link, devops  # noqa: F401


def test_price_estimate_and_unknown_model():
    assert usage.price("claude-opus-5-5-fast") == usage.PRICES["claude-opus-5-5"]
    assert usage.price("gpt-4o-mini-2024") == usage.PRICES["gpt-4o-mini"]
    assert usage.estimate("gpt-4o", 1_000_000, 1_000_000) == 12.5
    # 1M input of which 400k cache read and 100k cache write (1.25x), 0 output
    assert round(usage.estimate("claude-opus-5-5", 1_000_000, 0, 400_000, 100_000), 4) == round(
        (500_000 * 4 + 100_000 * 5 + 400_000 * 0.2) / 1e6, 4)
    assert usage.estimate("mystery-model", 10, 10) is None


def test_record_stores_a_row_only_inside_a_turn():
    usage.record("gpt-4o", {"prompt_tokens": 100, "completion_tokens": 10})  # no turn: telemetry only
    with Session(db.get_engine()) as s:
        assert s.query(db.Usage).count() == 0
    token = telemetry._turn_attrs.set({"teambots.project.id": 1, "teambots.bot.id": 2, "teambots.turn.id": 3})
    try:
        with Session(db.get_engine()) as s:
            s.add(db.User(id=1, oid="o", tid="t", email="x@ict.nl"))
            s.add(db.Project(id=1, name="P", owner_id=1))
            s.commit()
        usage.record("claude-x", {"input_tokens": 5, "output_tokens": 1}, cost_usd=0.5)
    finally:
        telemetry._turn_attrs.reset(token)
    with Session(db.get_engine()) as s:
        row = s.query(db.Usage).one()
    assert (row.project_id, row.bot_id, row.turn_id, row.input_tokens, row.cost_usd) == (1, 2, 3, 5, 0.5)


def test_overview_for_owner_and_admin_not_member(login, agent_env):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    bot = make_bot(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hoi"})
    wait_for(lambda: bot_texts(a, chat))
    assert b.get(f"/api/projects/{pid}/overview").status_code == 403
    assert login("c@ict.nl").get(f"/api/projects/{pid}/overview").status_code == 404
    o = login("admin@ict.nl").get(f"/api/projects/{pid}/overview")
    assert o.status_code == 200, o.text
    o = a.get(f"/api/projects/{pid}/overview").json()
    assert [m["email"] for m in o["members"]] == ["a@ict.nl", "b@ict.nl"]
    assert [m["role"] for m in o["members"]] == ["owner", "member"]
    (ob,) = o["bots"]
    assert ob["id"] == bot["id"] and ob["turns"] == 1 and ob["calls"] >= 1 and ob["cost_usd"] > 0
    assert o["costs"]["this_month"]["calls"] == o["costs"]["total"]["calls"] >= 1
    assert o["costs"]["per_model"][0]["model"] == "gpt-4o"
    assert o["costs"]["per_month"][0]["month"] == db.now().strftime("%Y-%m")
    assert a.get(f"/api/projects/{pid}/overview/scm").json() == {"provider": None}


def test_scm_part_with_the_viewers_token(login, devops):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert _link(a, pid).status_code == 200
    o = a.get(f"/api/projects/{pid}/overview/scm").json()
    assert [r["name"] for r in o["repos"]["items"]] == ["web"]
    (run,) = o["runs"]["items"]
    assert run["pipeline"] == "deploy" and run["result"] == "failed" and run["log_url"].endswith(
        "_build/results?buildId=42&view=logs")
    assert [i["id"] for i in o["issues"]["items"]] == [7, 3]
    assert o["issues"]["items"][0]["assigned_to"] == "Ralf"


def test_scm_part_shows_denied_per_part(login, devops, monkeypatch):
    from app import auth
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert _link(a, pid).status_code == 200
    monkeypatch.setattr(auth, "get_devops_token", lambda uid: "bad")
    o = a.get(f"/api/projects/{pid}/overview/scm").json()
    assert o["repos"]["items"] == [] and "weigert" in o["repos"]["error"]
    assert "weigert" in o["runs"]["error"] and "weigert" in o["issues"]["error"]
