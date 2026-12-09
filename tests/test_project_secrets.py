import os
import stat

from sqlmodel import Session

from app import agent, config, db
from app import project_secrets as ps
from tests.helpers import agent_env, setup_project  # noqa: F401


def _ws(pid):
    return os.path.join(config.DATA_DIR, "workspaces", f"p{pid}")


def _put(c, pid, name, *entries):
    return c.put(f"/api/projects/{pid}/secrets/{name}", json={"entries": [{"key": k, "value": v} for k, v in entries]})


def test_owner_sets_secret_file_is_private_and_list_has_no_values(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    r = _put(a, pid, "gmail", ("GMAIL_USER", "bot@ict.nl"), ("GMAIL_APP_PASSWORD", "abcd efgh 'x'"))
    assert r.status_code == 200, r.text
    path = os.path.join(_ws(pid), ".secrets", "gmail.env")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) == 0o700
    env = open(path).read()
    assert "GMAIL_USER=bot@ict.nl" in env and "GMAIL_APP_PASSWORD='abcd efgh '\"'\"'x'\"'\"''" in env
    for c in (a, b):  # members see names and keys, never values
        rows = c.get(f"/api/projects/{pid}/secrets").json()
        assert rows[0]["name"] == "gmail" and rows[0]["keys"] == ["GMAIL_USER", "GMAIL_APP_PASSWORD"]
        assert rows[0]["path"] == "/workspace/.secrets/gmail.env"
        assert "abcd" not in str(rows)


def test_every_member_sets_and_deletes_outsider_can_not(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    outsider = login("c@ict.nl")
    assert _put(b, pid, "x", ("K", "value-1")).status_code == 200
    assert _put(outsider, pid, "x", ("K", "value-2")).status_code == 404
    assert outsider.get(f"/api/projects/{pid}/secrets").status_code == 404
    assert b.delete(f"/api/projects/{pid}/secrets/x").status_code == 200


def test_empty_value_keeps_old_one_and_dropped_key_goes(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _put(a, pid, "svc", ("A", "eerste-waarde"), ("B", "tweede-waarde"))
    r = _put(a, pid, "svc", ("A", None), ("C", "derde-waarde"))
    assert r.status_code == 200, r.text
    env = open(os.path.join(_ws(pid), ".secrets", "svc.env")).read()
    assert "A=eerste-waarde" in env and "C=derde-waarde" in env and "B=" not in env
    assert _put(a, pid, "svc", ("NIEUW", None)).status_code == 400


def test_validation(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert _put(a, pid, "Bad Name", ("K", "v")).status_code in (400, 404)
    assert _put(a, pid, "ok", ("1K", "v")).status_code == 400
    assert _put(a, pid, "ok", ("K", "a\nb")).status_code == 400
    assert _put(a, pid, "ok", ("K", "v"), ("K", "w")).status_code == 400
    assert _put(a, pid, "ok").status_code == 400


def test_delete_removes_file(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _put(a, pid, "tmp", ("K", "value-123"))
    assert a.delete(f"/api/projects/{pid}/secrets/tmp").status_code == 200
    assert not os.path.exists(os.path.join(_ws(pid), ".secrets", "tmp.env"))
    assert a.get(f"/api/projects/{pid}/secrets").json() == []


def test_symlinked_secrets_dir_is_refused(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    os.makedirs(os.path.join(_ws(pid), "repo"))
    os.symlink("repo", os.path.join(_ws(pid), ".secrets"))
    r = _put(a, pid, "x", ("K", "value-123"))
    assert r.status_code == 502
    assert os.listdir(os.path.join(_ws(pid), "repo")) == []


def test_bot_messages_mask_known_values(login):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _put(a, pid, "gmail", ("PW", "supergeheim-123"), ("SHORT", "abc"))
    bot = a.post(f"/api/projects/{pid}/bots", json={"name": "Dev", "model": "gpt-4o"}).json()
    with Session(db.get_engine()) as s:
        m = agent.add_message(s, pid, chat_id=chat, author_bot_id=bot["id"], kind="step", content="pw supergeheim-123",
                              meta={"output": "PW=supergeheim-123 SHORT=abc"})
        assert m.content == "pw [geheim]" and m.meta["output"] == "PW=[geheim] SHORT=abc"
        assert ps.mask(s, pid, ["x supergeheim-123"]) == ["x [geheim]"]


def _request_card(login, agent_env):
    import json
    from tests.helpers import make_bot, messages, wait_for
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    make_bot(a, pid)
    call = {"name": "request_secret", "arguments": {"name": "gmail", "keys": ["GMAIL_USER", "GMAIL_APP_PASSWORD"],
                                                    "reason": "mail versturen"}}
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev TOOL:" + json.dumps(call)})
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "secret_request"), None))
    return a, b, pid, chat, card


def test_bot_request_card_filled_by_member_writes_file_and_starts_bot(login, agent_env):
    from tests.helpers import messages, wait_for
    a, b, pid, chat, card = _request_card(login, agent_env)
    assert card["meta"]["status"] == "open" and card["meta"]["keys"] == ["GMAIL_USER", "GMAIL_APP_PASSWORD"]
    _put(a, pid, "gmail", ("OTHER", "blijft-staan"))
    bad = b.post(f"/api/messages/{card['id']}/secret", json={"entries": [{"key": "EXTRA", "value": "x"}]})
    assert bad.status_code == 400
    r = b.post(f"/api/messages/{card['id']}/secret", json={"entries": [
        {"key": "GMAIL_USER", "value": "bot@ict.nl"}, {"key": "GMAIL_APP_PASSWORD", "value": "app-pass-123"}]})
    assert r.status_code == 200, r.text
    assert r.json()["meta"]["status"] == "set"
    env = open(os.path.join(_ws(pid), ".secrets", "gmail.env")).read()
    assert "GMAIL_APP_PASSWORD=app-pass-123" in env and "OTHER=blijft-staan" in env
    msgs = messages(a, chat)
    assert "app-pass-123" not in str(msgs)
    follow = [m for m in msgs if m["kind"] == "text" and m["content"].startswith("@dev Geheim `gmail` is gezet")]
    assert follow and follow[0]["author"]["type"] == "user"
    assert b.post(f"/api/messages/{card['id']}/secret", json={"dismiss": True}).status_code == 409
    wait_for(lambda: len([m for m in messages(a, chat) if m["author"]["type"] == "bot" and m["kind"] == "text"]) >= 2)


def test_bot_request_card_dismissed(login, agent_env):
    a, b, pid, chat, card = _request_card(login, agent_env)
    r = a.post(f"/api/messages/{card['id']}/secret", json={"dismiss": True})
    assert r.status_code == 200 and r.json()["meta"]["status"] == "dismissed"
    assert not os.path.exists(os.path.join(_ws(pid), ".secrets", "gmail.env"))
