import os
import subprocess

from sqlmodel import Session, select

from app import config, db, skills
from tests.helpers import agent_env, bot_texts, make_bot, setup_project, wait_for  # noqa: F401


def _kb(pid):
    return os.path.join(config.DATA_DIR, "workspaces", f"p{pid}", "knowledge")


def _git_log(pid, fmt="%an|%s"):
    return subprocess.run(["git", "-C", _kb(pid), "log", f"--format={fmt}"], capture_output=True,
                          text=True).stdout.strip().splitlines()


def _create(c, pid, name="deploy", description="Zo deploy je", body="1. stap een", bots=()):
    r = c.post(f"/api/projects/{pid}/skills", json={"name": name, "description": description, "body": body,
                                                    "bots": list(bots)})
    assert r.status_code == 200, r.text
    return r.json()


def _skill(tool_name, skill, **arguments):
    """TOOL:{...} for the mock model; tests.helpers.tool cannot pass an argument called name."""
    import json
    return "TOOL:" + json.dumps({"name": tool_name, "arguments": {"name": skill} | arguments})


def _post(c, chat, text):
    r = c.post(f"/api/chats/{chat}/messages", json={"content": text})
    assert r.status_code == 200, r.text


def test_create_read_update_commit_as_person(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    v1 = _create(a, pid)["version"]
    assert os.path.isfile(os.path.join(_kb(pid), "skills", "deploy", "SKILL.md"))
    s = a.get(f"/api/projects/{pid}/skills/deploy").json()
    assert s["description"] == "Zo deploy je" and s["body"] == "1. stap een" and s["version"] == v1
    r = a.put(f"/api/projects/{pid}/skills/deploy", json={"description": "Zo deploy je", "body": "1. nieuw",
                                                          "base_version": v1})
    assert r.status_code == 200, r.text
    assert _git_log(pid) == ["a|a past skill deploy aan", "a|a maakt skill deploy"]
    hist = a.get(f"/api/projects/{pid}/skills/deploy/history").json()
    assert [h["author"] for h in hist] == ["a", "a"]
    change = a.get(f"/api/projects/{pid}/skills/deploy/history/{hist[0]['sha']}").json()
    assert "+1. nieuw" in change["diff"]


def test_conflict_shows_last_author_and_diff(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    v1 = _create(a, pid)["version"]
    assert b.put(f"/api/projects/{pid}/skills/deploy", json={"description": "d", "body": "door b",
                                                             "base_version": v1}).status_code == 200
    r = a.put(f"/api/projects/{pid}/skills/deploy", json={"description": "d", "body": "door a", "base_version": v1})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["author"] == "b" and "+door b" in detail["diff"]
    assert a.delete(f"/api/projects/{pid}/skills/deploy", params={"base_version": v1}).status_code == 409


def test_invalid_names_and_duplicates(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert a.post(f"/api/projects/{pid}/skills", json={"name": "../x", "description": "d"}).status_code == 400
    assert a.post(f"/api/projects/{pid}/skills", json={"name": "Hoofd", "description": "d"}).status_code == 400
    assert a.post(f"/api/projects/{pid}/skills", json={"name": "zonder"}).status_code == 400  # no description
    _create(a, pid)
    assert a.post(f"/api/projects/{pid}/skills", json={"name": "deploy", "description": "d"}).status_code == 400


def test_new_bot_has_no_skills_and_selection(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _create(a, pid, "een")
    _create(a, pid, "twee")
    bot = make_bot(a, pid)
    assert a.get(f"/api/bots/{bot['id']}/skills").json() == {"skills": []}
    assert a.put(f"/api/bots/{bot['id']}/skills", json={"skills": ["twee"]}).json() == {"skills": ["twee"]}
    assert a.put(f"/api/bots/{bot['id']}/skills", json={"skills": ["bestaat-niet"]}).status_code == 400
    listed = {s["name"]: s for s in a.get(f"/api/projects/{pid}/skills").json()}
    assert [b["handle"] for b in listed["twee"]["bots"]] == ["dev"] and listed["een"]["bots"] == []


def test_existing_bots_get_all_skills_once(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    _create(a, pid, "een")
    _create(a, pid, "twee")
    with Session(db.get_engine()) as s:  # as if the bot existed before skills (db.init_db gives it 1)
        b = s.get(db.Bot, bot["id"])
        b.skills_pending_all = True
        s.add(b)
        s.commit()
    assert a.get(f"/api/bots/{bot['id']}/skills").json() == {"skills": ["een", "twee"]}
    a.put(f"/api/bots/{bot['id']}/skills", json={"skills": []})
    _create(a, pid, "drie")
    assert a.get(f"/api/bots/{bot['id']}/skills").json() == {"skills": []}  # only once


def test_migration_column_defaults_to_pending_for_existing_rows(tmp_path):
    from sqlalchemy import text
    db.configure(f"sqlite:///{tmp_path}/old.db")
    with db.get_engine().begin() as con:  # a bot table from before skills
        con.execute(text("CREATE TABLE bot (id INTEGER PRIMARY KEY, project_id INTEGER, name VARCHAR, handle VARCHAR,"
                         " instructions VARCHAR, model VARCHAR, auto_approve BOOLEAN, scm_enabled BOOLEAN,"
                         " deleted_at DATETIME, created_at DATETIME)"))
        con.execute(text("INSERT INTO bot (id, project_id, name, handle, instructions, model, auto_approve,"
                         " scm_enabled) VALUES (1, 1, 'Oud', 'oud', '', 'm', 0, 0)"))
    db.init_db()
    with Session(db.get_engine()) as s:
        assert s.get(db.Bot, 1).skills_pending_all is True


def test_rename_and_delete_follow_links(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid)
    v = _create(a, pid, "oud", bots=[bot["id"]])["version"]
    r = a.post(f"/api/projects/{pid}/skills/oud/rename", json={"new_name": "nieuw", "base_version": v})
    assert r.status_code == 200, r.text
    assert a.get(f"/api/bots/{bot['id']}/skills").json() == {"skills": ["nieuw"]}
    s = a.get(f"/api/projects/{pid}/skills/nieuw").json()
    assert "name: nieuw" in s["text"]
    assert a.delete(f"/api/projects/{pid}/skills/nieuw", params={"base_version": s["version"]}).status_code == 200
    assert a.get(f"/api/bots/{bot['id']}/skills").json() == {"skills": []}
    assert not os.path.exists(os.path.join(_kb(pid), "skills", "nieuw"))


def test_non_member_cannot_see_skills(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    other = login("x@ict.nl")
    assert other.get(f"/api/projects/{pid}/skills").status_code == 404


def test_prompt_lists_only_the_bots_skills_and_mention_loads_text(login, agent_env):
    from tests import mock_llm
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    dev = make_bot(a, pid, "Dev")
    make_bot(a, pid, "Ops")
    _create(a, pid, "van-dev", "Alleen voor dev", "GEHEIME-STAP-1", bots=[dev["id"]])
    _create(a, pid, "van-niemand", "Voor niemand", "STAP-X")
    _post(a, chat, "@dev doe dit met @skill:van-dev")
    wait_for(lambda: bot_texts(a, chat))
    system = mock_llm.SEEN["requests"][-1]["messages"][0]["content"]
    assert "- van-dev: Alleen voor dev" in system and "van-niemand" not in system
    assert "GEHEIME-STAP-1" in system  # @skill:van-dev
    _post(a, chat, "@ops hoi")
    wait_for(lambda: len(bot_texts(a, chat)) == 2)
    system = mock_llm.SEEN["requests"][-1]["messages"][0]["content"]
    assert "You have no skills yet" in system and "van-dev" not in system


def test_use_skill_only_for_own_skills(login, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    dev = make_bot(a, pid, "Dev")
    _create(a, pid, "mijn", "m", "MIJN-STAP", bots=[dev["id"]])
    _create(a, pid, "andere", "a", "ANDERE-STAP")
    _post(a, chat, "@dev " + _skill("use_skill", "mijn"))
    assert "MIJN-STAP" in wait_for(lambda: bot_texts(a, chat))[0]
    _post(a, chat, "@dev " + _skill("use_skill", "andere"))
    reply = wait_for(lambda: len(bot_texts(a, chat)) == 2 and bot_texts(a, chat))[1]
    assert "heb je niet" in reply and "ANDERE-STAP" not in reply


def test_skill_manage_create_links_and_commits_as_bot(login, agent_env, monkeypatch):
    monkeypatch.setattr(config, "APPROVALS", False)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    dev = make_bot(a, pid, "Dev")
    _post(a, chat, "@dev " + _skill("skill_manage", "nieuw", action="create", description="Iets nieuws",
                                  body="1. doe het"))
    assert "gemaakt" in wait_for(lambda: bot_texts(a, chat))[0]
    assert a.get(f"/api/bots/{dev['id']}/skills").json() == {"skills": ["nieuw"]}
    log = _git_log(pid, "%an|%ae|%B")
    assert log[0] == "Dev (bot)|dev@teambots.local|Dev (bot) maakt skill nieuw"
    assert "Requested-by: a" in "\n".join(log)


def test_skill_manage_update_needs_own_skill_and_version(login, agent_env, monkeypatch):
    monkeypatch.setattr(config, "APPROVALS", False)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    dev = make_bot(a, pid, "Dev")
    v = _create(a, pid, "mijn", "m", "oud", bots=[dev["id"]])["version"]
    _create(a, pid, "andere", "a", "x")
    _post(a, chat, "@dev " + _skill("skill_manage", "andere", action="update", body="y", version="v"))
    assert "eigen skills" in wait_for(lambda: bot_texts(a, chat))[0]
    _post(a, chat, "@dev " + _skill("skill_manage", "mijn", action="update", body="nieuw", version="fout"))
    assert "intussen gewijzigd" in wait_for(lambda: len(bot_texts(a, chat)) == 2 and bot_texts(a, chat))[1]
    _post(a, chat, "@dev " + _skill("skill_manage", "mijn", action="update", body="nieuw", version=v))
    assert "bijgewerkt" in wait_for(lambda: len(bot_texts(a, chat)) == 3 and bot_texts(a, chat))[2]
    s = a.get(f"/api/projects/{pid}/skills/mijn").json()
    assert s["body"] == "nieuw" and s["description"] == "m"


def test_skill_without_knowledge_repo_lists_empty(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert a.get(f"/api/projects/{pid}/skills").json() == []
    with Session(db.get_engine()) as s:
        assert s.exec(select(db.BotSkill)).all() == []
