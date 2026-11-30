from tests.helpers import make_bot, messages, setup_project


def test_handle_unique_per_project(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert make_bot(a, pid, "Dev Bot")["handle"] == "dev-bot"
    assert a.post(f"/api/projects/{pid}/bots", json={"name": "dev bot", "model": "gpt-4o"}).status_code == 409
    assert a.post(f"/api/projects/{pid}/bots", json={"name": "  ", "model": "gpt-4o"}).status_code == 400


def test_member_can_edit_and_soft_delete_bot(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    bot = make_bot(a, pid)
    r = b.patch(f"/api/bots/{bot['id']}", json={"instructions": "Wees kort", "auto_approve": True})
    assert r.status_code == 200 and r.json()["auto_approve"] is True
    assert b.delete(f"/api/bots/{bot['id']}").status_code == 200
    assert a.get(f"/api/projects/{pid}/bots").json() == []
    # the handle is free again after deletion
    assert make_bot(a, pid)["handle"] == "dev"


def test_messages_visible_to_all_members(login):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    assert a.post(f"/api/chats/{chat}/messages", json={"content": "hallo team"}).status_code == 200
    got = messages(b, chat)
    assert [(m["content"], m["author"]["name"]) for m in got] == [("hallo team", "a")]
    c = login("c@ict.nl")
    assert c.get(f"/api/chats/{chat}/messages").status_code == 404


def test_create_and_rename_chat(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    chat = b.post(f"/api/projects/{pid}/chats", json={"name": "ontwerp"}).json()
    assert a.patch(f"/api/chats/{chat['id']}", json={"name": "design"}).json()["name"] == "design"
    assert [c["name"] for c in a.get(f"/api/projects/{pid}/chats").json()] == ["algemeen", "design"]


def test_drag_chats_into_order(login):
    (a, b), pid, first = setup_project(login, "a@ict.nl", "b@ict.nl")
    two = a.post(f"/api/projects/{pid}/chats", json={"name": "twee"}).json()["id"]
    three = a.post(f"/api/projects/{pid}/chats", json={"name": "drie"}).json()["id"]
    r = b.put(f"/api/projects/{pid}/chats/order", json={"ids": [three, first, 999999]})
    assert r.status_code == 200 and [c["id"] for c in r.json()] == [three, first, two]
    assert [c["name"] for c in a.get(f"/api/projects/{pid}/chats").json()] == ["drie", "algemeen", "twee"]
    # a new chat comes last, also after reordering
    a.post(f"/api/projects/{pid}/chats", json={"name": "vier"})
    assert [c["name"] for c in a.get(f"/api/projects/{pid}/chats").json()][-1] == "vier"
    assert login("c@ict.nl").put(f"/api/projects/{pid}/chats/order", json={"ids": []}).status_code == 404


def test_model_must_be_a_foundry_deployment(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    r = a.post(f"/api/projects/{pid}/bots", json={"name": "x", "model": "../../openai/assistants?x=1#"})
    assert r.status_code == 400
    bot = make_bot(a, pid)
    assert a.patch(f"/api/bots/{bot['id']}", json={"model": "gpt-onbekend"}).status_code == 400
    assert a.patch(f"/api/bots/{bot['id']}", json={"model": "gpt-4o"}).status_code == 200


def test_llm_url_quotes_model():
    import asyncio
    import httpx
    from app import llm
    seen = []
    llm_transport = httpx.MockTransport(lambda req: seen.append(str(req.url)) or httpx.Response(
        200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]}))
    import os
    old = (llm._transport, os.environ.get("TB_LLM_BASE_URL"))
    llm._transport = llm_transport
    os.environ["TB_LLM_BASE_URL"] = "http://mock/"
    try:
        asyncio.run(llm.chat("a/../b", [{"role": "user", "content": "x"}], []))
    finally:
        llm._transport = old[0]
        if old[1] is None:
            os.environ.pop("TB_LLM_BASE_URL")
    assert "/openai/deployments/a%2F..%2Fb/chat/completions" in seen[0]


def test_delete_chat(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    c = login("c@ict.nl")
    other = b.post(f"/api/projects/{pid}/chats", json={"name": "weg"}).json()["id"]
    assert a.post(f"/api/chats/{other}/messages", json={"content": "hoi"}).status_code == 200
    assert c.delete(f"/api/chats/{other}").status_code == 404  # outsider
    assert b.delete(f"/api/chats/{other}").status_code == 409  # archive first
    assert b.post(f"/api/chats/{other}/archive").status_code == 200
    assert b.delete(f"/api/chats/{other}").json() == {"ok": True}
    assert [x["name"] for x in a.get(f"/api/projects/{pid}/chats").json()] == ["algemeen"]
    assert [x["name"] for x in a.get(f"/api/projects/{pid}").json()["chats"]] == ["algemeen"]
    assert a.get(f"/api/chats/{other}/messages").status_code == 404
    assert a.post(f"/api/chats/{other}/messages", json={"content": "x"}).status_code == 404
    assert a.patch(f"/api/chats/{other}", json={"name": "y"}).status_code == 404
    assert a.delete(f"/api/chats/{other}").status_code == 404


def test_only_creator_or_owner_deletes_chat(login):
    (a, b, c), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl", "c@ict.nl")  # a is owner
    by_b = b.post(f"/api/projects/{pid}/chats", json={"name": "van-b"}).json()
    assert by_b["can_delete"] is False  # active chats can't be deleted, not even by their creator
    by_b2 = b.post(f"/api/projects/{pid}/chats", json={"name": "ook-van-b"}).json()["id"]
    flags = {x["name"]: x["can_delete"] for x in a.get(f"/api/projects/{pid}").json()["chats"]}
    assert flags == {"algemeen": False, "van-b": False, "ook-van-b": False}
    assert b.delete(f"/api/chats/{by_b['id']}").status_code == 409
    for ch in a.get(f"/api/projects/{pid}/chats").json():
        assert c.post(f"/api/chats/{ch['id']}/archive").status_code == 200
    flags = {x["name"]: x["can_delete"] for x in c.get(f"/api/projects/{pid}/chats").json()}
    assert flags == {"algemeen": False, "van-b": False, "ook-van-b": False}
    flags = {x["name"]: x["can_delete"] for x in a.get(f"/api/projects/{pid}").json()["chats"]}
    assert flags == {"algemeen": True, "van-b": True, "ook-van-b": True}
    assert c.delete(f"/api/chats/{by_b['id']}").status_code == 403  # other member
    assert b.post(f"/api/projects/{pid}/chats", json={"name": "x"}).status_code == 200  # everyone may add
    assert b.delete(f"/api/chats/{by_b['id']}").status_code == 200  # creator
    assert a.delete(f"/api/chats/{by_b2}").status_code == 200  # project owner


def test_archive_chat(login):
    (a, b, c), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl", "c@ict.nl")  # a is owner
    ch = b.post(f"/api/projects/{pid}/chats", json={"name": "oud"}).json()
    assert ch["archived"] is False
    assert a.post(f"/api/chats/{ch['id']}/messages", json={"content": "hoi"}).status_code == 200
    assert login("d@ict.nl").post(f"/api/chats/{ch['id']}/archive").status_code == 404  # outsider
    assert c.post(f"/api/chats/{ch['id']}/archive").json()["archived"] is True  # any member may archive
    # still listed (flagged) and readable, but read-only
    flags = {x["name"]: x["archived"] for x in c.get(f"/api/projects/{pid}").json()["chats"]}
    assert flags == {"algemeen": False, "oud": True}
    assert [x["name"] for x in c.get(f"/api/projects/{pid}/chats").json() if x["archived"]] == ["oud"]
    assert [m["content"] for m in c.get(f"/api/chats/{ch['id']}/messages").json()] == ["hoi"]
    assert c.post(f"/api/chats/{ch['id']}/messages", json={"content": "x"}).status_code == 409
    assert c.delete(f"/api/chats/{ch['id']}/archive").json()["archived"] is False  # any member brings it back
    assert c.post(f"/api/chats/{ch['id']}/messages", json={"content": "weer"}).status_code == 200
    assert a.post(f"/api/chats/{ch['id']}/archive").status_code == 200
    assert c.delete(f"/api/chats/{ch['id']}").status_code == 403  # deleting stays creator/owner only
    assert b.delete(f"/api/chats/{ch['id']}").status_code == 200  # an archived chat can still be deleted
    assert a.get(f"/api/chats/{ch['id']}/messages").status_code == 404


def test_disabled_bot_does_not_start_and_comes_back(login, monkeypatch):
    from app import agent
    monkeypatch.setattr(agent, "_schedule", lambda turn_id: None)
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    bot = make_bot(a, pid)
    r = b.patch(f"/api/bots/{bot['id']}", json={"disabled": True})
    assert r.status_code == 200 and r.json()["disabled"] is True
    assert a.get(f"/api/projects/{pid}/bots").json()[0]["disabled"] is True
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hallo"})
    assert a.get(f"/api/chats/{chat}/turns").json() == []
    # planning for a bot that is off is refused
    r = a.post(f"/api/chats/{chat}/schedules", json={"bot_id": bot["id"], "content": "x", "cron": "0 8 * * *"})
    assert r.status_code == 400 and "staat uit" in r.json()["detail"]
    # switched on again: same settings, starts again
    a.patch(f"/api/bots/{bot['id']}", json={"disabled": False})
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev hallo"})
    assert len(a.get(f"/api/chats/{chat}/turns").json()) == 1


def test_disabled_bot_is_not_started_by_other_bots_or_routed(login):
    from app import agent, db, router
    from sqlmodel import Session
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    one, two = make_bot(a, pid, "Een"), make_bot(a, pid, "Twee")
    a.patch(f"/api/bots/{two['id']}", json={"disabled": True})
    with Session(db.get_engine()) as s:
        bots = s.exec(__import__("sqlmodel").select(db.Bot)).all()
        assert [x.handle for x in agent.parse_mentions("@een @twee", bots)] == ["een"]
        entries, _, kinds = router._participants(s, pid, 0)
    assert "twee" not in kinds and "een" in kinds
