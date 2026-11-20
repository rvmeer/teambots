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
