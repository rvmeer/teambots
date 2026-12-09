from tests.helpers import agent_env, make_bot, wait_for  # noqa: F401


def _project(login):
    ralf, koen = login("ralf@ict.nl", "Ralf van Meer"), login("koen@ict.nl", "Koen van Wijk")
    p = ralf.post("/api/projects", json={"name": "P"}).json()
    code = ralf.post(f"/api/projects/{p['id']}/invites").json()["code"]
    koen.post(f"/api/invites/{code}/accept")
    return ralf, koen, p["id"], p["chats"][0]["id"]


def _unread(c, pid):
    return {ch["id"]: ch["unread"] for ch in c.get(f"/api/projects/{pid}").json()["chats"]}


def test_a_mention_is_unread_per_chat_until_the_person_opens_it(login):
    ralf, koen, pid, chat = _project(login)
    other = ralf.post(f"/api/projects/{pid}/chats", json={"name": "Ander"}).json()["id"]
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@koen kijk je even?"})
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "en dit, @Koen"})
    ralf.post(f"/api/chats/{other}/messages", json={"content": "geen mention, mail@koen.nl"})
    assert _unread(koen, pid) == {chat: 2, other: 0}
    assert [p["unread"] for p in koen.get("/api/projects").json()] == [2]
    assert koen.get(f"/api/projects/{pid}/chats").json()[0]["unread"] == 2
    assert _unread(ralf, pid) == {chat: 0, other: 0}  # only the person named

    assert koen.post(f"/api/chats/{chat}/read").status_code == 200
    assert _unread(koen, pid) == {chat: 0, other: 0}
    assert koen.get("/api/projects").json()[0]["unread"] == 0


def test_no_mention_for_yourself_and_read_needs_membership(login):
    ralf, koen, pid, chat = _project(login)
    koen.post(f"/api/chats/{chat}/messages", json={"content": "@koen notitie aan mezelf, @ralf ook voor jou"})
    assert _unread(koen, pid)[chat] == 0 and _unread(ralf, pid)[chat] == 1
    assert login("x@ict.nl").post(f"/api/chats/{chat}/read").status_code == 404


def test_a_bot_asking_a_person_is_a_mention(login, agent_env):
    ralf, koen, pid, chat = _project(login)
    make_bot(ralf, pid, "Dev")
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@dev vraag het aan @koen"})  # the mock echoes it
    wait_for(lambda: _unread(koen, pid)[chat] == 2)  # Ralf's message and the bot's reply
    assert _unread(ralf, pid)[chat] == 0


def test_a_chat_shows_which_bot_turns_are_busy(login, agent_env):
    ralf, koen, pid, chat = _project(login)
    other = ralf.post(f"/api/projects/{pid}/chats", json={"name": "Ander"}).json()["id"]
    make_bot(ralf, pid, "Dev")
    live = lambda c: {ch["id"]: ch["live_turns"] for ch in c.get(f"/api/projects/{pid}").json()["chats"]}  # noqa: E731
    assert live(koen) == {chat: [], other: []}
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@dev SLOW 1"})
    busy = wait_for(lambda: live(koen)[chat])
    assert len(busy) == 1 and live(koen)[other] == []  # every member sees it, only in that chat
    assert koen.get(f"/api/projects/{pid}/chats").json()[0]["live_turns"] == busy
    wait_for(lambda: live(koen)[chat] == [])
