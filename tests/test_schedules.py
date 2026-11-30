"""Planned tasks (app/schedules.py, app/api/schedules.py): cron rules, the planner and the API."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from app import access, agent, config, db, schedules, tools
from tests.helpers import agent_env, bot_texts, make_bot, setup_project, tool, wait_for  # noqa: F401

TZ = "Europe/Amsterdam"


@pytest.fixture
def no_start(monkeypatch):
    """Turns are created (queued) but not run, so the planner's own effects can be checked."""
    monkeypatch.setattr(agent, "_schedule", lambda turn_id: None)


def _run(fn, *args):
    async def go():
        return fn(*args)
    return asyncio.run(go())


def _plan(c, chat, bot_id, **kw):
    r = c.post(f"/api/chats/{chat}/schedules", json={"bot_id": bot_id, "content": "vat de PR's samen"} | kw)
    assert r.status_code == 200, r.text
    return r.json()


def _get(sid) -> db.Schedule:
    with Session(db.get_engine()) as s:
        return s.get(db.Schedule, sid)


def _set(sid, **fields):
    fields = {k: schedules.utc(v) if isinstance(v, datetime) else v for k, v in fields.items()}
    with Session(db.get_engine()) as s:
        row = s.get(db.Schedule, sid)
        for k, v in fields.items():
            setattr(row, k, v)
        s.add(row)
        s.commit()


def _due(sid, now):
    _set(sid, next_run_at=now - timedelta(minutes=1))


def test_cron_weekdays_count_from_sunday_and_follow_local_time():
    sat = datetime(2026, 11, 28, 11, 0, tzinfo=timezone.utc)  # Saturday, UTC
    week = schedules.next_times("0 8 * * 1-5", TZ, sat, 3)
    assert [t.strftime("%a %H:%M") for t in week] == ["Mon 07:00", "Tue 07:00", "Wed 07:00"]  # 08:00 CET
    assert schedules.next_times("0 8 * * 0", TZ, sat, 1)[0].strftime("%a") == "Sun"
    assert schedules.next_times("0 8 * * 7", TZ, sat, 1)[0].strftime("%a") == "Sun"
    summer = schedules.next_times("0 8 * * *", TZ, datetime(2027, 7, 1, 12, 0, tzinfo=timezone.utc), 1)[0]
    assert summer.strftime("%H:%M") == "06:00"  # 08:00 CEST


def test_cron_must_be_valid_and_not_too_often():
    schedules.check_cron("*/15 * * * *", TZ)
    for bad, why in [("*/5 * * * *", "vaker dan"), ("0,10 8 * * *", "vaker dan"), ("0 8 * *", "5 velden"),
                     ("61 * * * *", "ongeldige cron"), ("0 8 30 2 *", "nooit")]:
        with pytest.raises(ValueError, match=why):
            schedules.check_cron(bad, TZ)
    with pytest.raises(ValueError, match="tijdzone"):
        schedules.check_cron("0 8 * * *", "Mars/Olympus")


def test_create_list_and_preview(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], cron="0 8 * * 1-5")
    assert s["enabled"] and s["bot"]["handle"] == "dev" and len(s["upcoming"]) == 3 and s["can_edit"]
    assert s["upcoming"][0].endswith("08:00")
    listed = a.get(f"/api/projects/{pid}/schedules", params={"chat_id": chat}).json()
    assert [x["id"] for x in listed] == [s["id"]]
    assert a.get("/api/schedules/preview", params={"cron": "30 9 * * *"}).json()["upcoming"][0].endswith("09:30")
    assert a.get("/api/schedules/preview", params={"cron": "* * * * *"}).status_code == 400
    assert a.post(f"/api/chats/{chat}/schedules", json={"bot_id": bot["id"], "content": "x"}).status_code == 400
    both = {"bot_id": bot["id"], "content": "x", "cron": "0 8 * * *", "run_at": "2099-01-01T09:00"}
    assert a.post(f"/api/chats/{chat}/schedules", json=both).status_code == 400
    past = {"bot_id": bot["id"], "content": "x", "run_at": "2020-01-01T09:00"}
    assert "voorbij" in a.post(f"/api/chats/{chat}/schedules", json=past).json()["detail"]


def test_only_members_see_and_only_the_creator_edits(login):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    (c,), _, _ = setup_project(login, "c@ict.nl")
    bot = make_bot(a, pid)
    mine = _plan(b, chat, bot["id"], cron="0 8 * * *")
    assert c.get(f"/api/projects/{pid}/schedules").status_code == 404
    assert c.patch(f"/api/schedules/{mine['id']}", json={"enabled": False}).status_code == 404
    theirs = _plan(a, chat, bot["id"], cron="0 9 * * *")
    assert b.patch(f"/api/schedules/{theirs['id']}", json={"content": "iets anders"}).status_code == 403
    assert b.patch(f"/api/schedules/{theirs['id']}", json={"enabled": False}).status_code == 403
    assert b.post(f"/api/schedules/{theirs['id']}/run").status_code == 403
    assert b.delete(f"/api/schedules/{theirs['id']}").status_code == 403
    # a is owner: may switch off and delete b's task, not change or start it (it runs as b)
    assert a.patch(f"/api/schedules/{mine['id']}", json={"content": "anders"}).status_code == 403
    assert a.patch(f"/api/schedules/{mine['id']}", json={"enabled": False}).json()["enabled"] is False
    assert a.delete(f"/api/schedules/{mine['id']}").status_code == 200
    assert [x["id"] for x in a.get(f"/api/projects/{pid}/schedules").json()] == [theirs["id"]]


def test_change_and_switch_back_on(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], cron="0 8 * * *")
    r = a.patch(f"/api/schedules/{s['id']}", json={"cron": "30 17 * * 5", "content": "weekstatus"}).json()
    assert r["cron"] == "30 17 * * 5" and r["content"] == "weekstatus" and r["upcoming"][0].endswith("17:30")
    r = a.patch(f"/api/schedules/{s['id']}", json={"run_at": "2099-01-01T09:00"}).json()
    assert r["cron"] == "" and r["run_at"] == "2099-01-01 09:00"
    _set(s["id"], enabled=False, failures=3, note="gepauzeerd: test")
    r = a.patch(f"/api/schedules/{s['id']}", json={"enabled": True}).json()
    assert r["enabled"] and r["failures"] == 0 and r["note"] == "" and r["next_run_at"]


def test_limit_per_project(login, monkeypatch):
    monkeypatch.setattr(config, "SCHEDULE_MAX_PER_PROJECT", 2)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    first = _plan(a, chat, bot["id"], cron="0 8 * * *")
    _plan(a, chat, bot["id"], cron="0 9 * * *")
    r = a.post(f"/api/chats/{chat}/schedules", json={"bot_id": bot["id"], "content": "x", "cron": "0 10 * * *"})
    assert r.status_code == 400 and "actieve" in r.json()["detail"]
    a.patch(f"/api/schedules/{first['id']}", json={"enabled": False})
    _plan(a, chat, bot["id"], cron="0 10 * * *")


def test_planner_posts_as_the_creator_once(login, no_start):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    me = a.get("/api/me").json()["id"]
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], cron="0 8 * * *")
    now = schedules._utc_now()
    _due(s["id"], now)
    assert _run(schedules.fire_due, now) == 1
    assert _run(schedules.fire_due, now) == 0  # claimed: the same moment never runs twice
    msgs = [m for m in a.get(f"/api/chats/{chat}/messages").json() if m["kind"] == "text"]
    assert msgs[-1]["content"] == "@dev vat de PR's samen" and msgs[-1]["author"]["id"] == me
    assert msgs[-1]["meta"]["schedule"]["id"] == s["id"]
    turns = a.get(f"/api/chats/{chat}/turns").json()
    assert len(turns) == 1 and turns[0]["requested_by"] == me and turns[0]["bot_id"] == bot["id"]
    row = _get(s["id"])
    assert row.last_turn_id == turns[0]["id"] and row.enabled and schedules.utc(row.next_run_at) > now


def test_two_planners_claim_a_moment_once(login, no_start):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], cron="0 8 * * *")
    now = schedules._utc_now()
    _due(s["id"], now)

    async def both():
        with Session(db.get_engine()) as s1, Session(db.get_engine()) as s2:
            r1, r2 = s1.get(db.Schedule, s["id"]), s2.get(db.Schedule, s["id"])  # both read the same next_run_at
            return [schedules.fire(s1, r1, now), schedules.fire(s2, r2, now)]
    assert sum(t is not None for t in asyncio.run(both())) == 1


def test_mention_in_the_text_is_not_doubled(login, no_start):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], cron="0 8 * * *", content="@dev doe de check")
    now = schedules._utc_now()
    _due(s["id"], now)
    _run(schedules.fire_due, now)
    assert [m["content"] for m in a.get(f"/api/chats/{chat}/messages").json()][-1] == "@dev doe de check"


def test_skips_while_the_previous_run_is_busy(login, no_start):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], cron="0 8 * * *")
    now = schedules._utc_now()
    _due(s["id"], now)
    _run(schedules.fire_due, now)
    _due(s["id"], now)  # next moment while the first turn is still queued
    assert _run(schedules.fire_due, now) == 0
    row = _get(s["id"])
    assert "vorige run liep nog" in row.note and schedules.utc(row.next_run_at) > now
    assert len(a.get(f"/api/chats/{chat}/turns").json()) == 1


def test_missed_moment_is_skipped_not_caught_up(login, no_start):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], cron="0 8 * * *")
    now = schedules._utc_now()
    _set(s["id"], next_run_at=now - timedelta(hours=3))
    assert _run(schedules.fire_due, now) == 0
    row = _get(s["id"])
    assert "draaide toen niet" in row.note and row.enabled and schedules.utc(row.next_run_at) > now
    assert a.get(f"/api/chats/{chat}/turns").json() == []


def test_one_off_runs_once_and_switches_off(login, no_start):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], run_at="2099-01-01T09:00")
    assert s["run_at"] == "2099-01-01 09:00" and s["upcoming"] == ["2099-01-01 09:00"]
    now = schedules._utc_now()
    _due(s["id"], now)
    assert _run(schedules.fire_due, now) == 1
    row = _get(s["id"])
    assert not row.enabled and row.next_run_at is None and row.last_turn_id


def test_pauses_when_the_creator_left(login, no_start):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(b, chat, bot["id"], cron="0 8 * * *")
    with Session(db.get_engine()) as session:
        access.remove_member(session, session.get(db.Project, pid), b.get("/api/me").json()["id"])
    now = schedules._utc_now()
    _due(s["id"], now)
    assert _run(schedules.fire_due, now) == 0
    row = _get(s["id"])
    assert not row.enabled and "geen lid meer" in row.note
    errors = [m for m in a.get(f"/api/chats/{chat}/messages").json() if m["kind"] == "error"]
    assert "gepauzeerd" in errors[-1]["content"]
    assert a.get(f"/api/chats/{chat}/turns").json() == []


def test_pauses_after_three_failed_runs(login, no_start):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], cron="0 8 * * *")
    now = schedules._utc_now()
    for _ in range(3):
        _due(s["id"], now)
        _run(schedules.fire_due, now)
        with Session(db.get_engine()) as session:
            t = session.get(db.Turn, _get(s["id"]).last_turn_id)
            t.status = "error"
            session.add(t)
            session.commit()
    _due(s["id"], now)
    assert _run(schedules.fire_due, now) == 0
    row = _get(s["id"])
    assert not row.enabled and "fout" in row.note and row.failures == 3


def test_run_now_starts_the_bot(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], cron="0 8 * * *", content="zeg hallo")
    planned = _get(s["id"]).next_run_at
    r = a.post(f"/api/schedules/{s['id']}/run")
    assert r.status_code == 200, r.text
    assert wait_for(lambda: bot_texts(a, chat))
    assert _get(s["id"]).next_run_at == planned  # the plan stays
    listed = a.get(f"/api/projects/{pid}/schedules").json()[0]
    assert listed["last_turn_id"] == r.json()["turn"]["id"]


def test_bots_plan_tasks_with_approval(login, agent_env, monkeypatch):
    assert tools.approval_policy("schedule_create", {}) == "always"
    assert tools.approval_policy("schedule_list", {}) == "never"
    monkeypatch.setattr(config, "APPROVALS", False)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    make_bot(a, pid, "Dev")
    make_bot(a, pid, "Ops")
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "schedule_create", text="controleer de uitrol", cron="0 7 * * 1-5", bot="ops")})
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert "gepland:" in reply and "@ops" in reply
    with Session(db.get_engine()) as session:
        row = session.exec(select(db.Schedule)).one()
        assert row.cron == "0 7 * * 1-5" and row.created_by == a.get("/api/me").json()["id"]
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool("schedule_list")})
    listing = wait_for(lambda: [t for t in bot_texts(a, chat) if f"[{row.id}] chat #" in t])[0]
    assert "controleer de uitrol" in listing
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool("schedule_delete", id=row.id)})
    wait_for(lambda: [t for t in bot_texts(a, chat) if "verwijderd" in t])
    assert a.get(f"/api/projects/{pid}/schedules").json() == []


def test_task_pauses_when_its_bot_is_switched_off(login, no_start):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    s = _plan(a, chat, bot["id"], cron="0 8 * * *")
    a.patch(f"/api/bots/{bot['id']}", json={"disabled": True})
    now = schedules._utc_now()
    _due(s["id"], now)
    _run(schedules.fire_due, now)
    row = _get(s["id"])
    assert not row.enabled and "staat uit" in row.note
    assert a.get(f"/api/chats/{chat}/turns").json() == []
