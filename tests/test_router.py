import pytest

from app import config, router
from tests import mock_llm
from tests.helpers import agent_env, bot_texts, make_bot, messages, wait_for  # noqa: F401


@pytest.fixture
def decision(agent_env, monkeypatch):
    """The router talks to the mock decision endpoint; set mock_llm.DECISION["answer"] per test."""
    monkeypatch.setattr(config, "ROUTER_MODEL", "router-decision")
    monkeypatch.setattr(config, "ROUTER_TIMEOUT", 1.0)
    mock_llm.DECISION.update(answer=None, delay=0.0)
    mock_llm.SEEN["requests"] = []
    yield mock_llm.DECISION
    mock_llm.DECISION.update(answer=None, delay=0.0)


def _answer(choice, p, **others):
    return {"choice": choice, "confidence": p, "probabilities": {choice: p, **others}}


def _project(login, auto=True):
    ralf, koen = login("ralf@ict.nl", "Ralf van Meer"), login("koen@ict.nl", "Koen van Wijk")
    p = ralf.post("/api/projects", json={"name": "P"}).json()
    code = ralf.post(f"/api/projects/{p['id']}/invites").json()["code"]
    koen.post(f"/api/invites/{code}/accept")
    if auto:
        r = ralf.patch(f"/api/projects/{p['id']}", json={"auto_mention": True})
        assert r.status_code == 200 and r.json()["auto_mention"] == {"enabled": True, "available": True}, r.text
    return ralf, koen, p["id"], p["chats"][0]["id"]


def _decision_requests():
    return [r for r in mock_llm.SEEN["requests"] if "questions" in r]


def _unread(c, pid):
    return {ch["id"]: ch["unread"] for ch in c.get(f"/api/projects/{pid}").json()["chats"]}


def test_a_sure_answer_mentions_the_bot_and_starts_its_turn(login, decision):
    ralf, koen, pid, chat = _project(login)
    make_bot(ralf, pid, "Dev", instructions="Schrijft en test code.")
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@koen zullen we de dev-bot vragen?"})
    decision["answer"] = _answer("dev", 0.93, koen=0.05, _algemeen=0.02)
    m = ralf.post(f"/api/chats/{chat}/messages", json={"content": "bouw jij de login-pagina?"}).json()
    assert m["content"] == "@dev bouw jij de login-pagina?"
    assert m["meta"]["auto_mention"] == {"handle": "dev", "confidence": 0.93}
    wait_for(lambda: bot_texts(ralf, chat))
    assert bot_texts(ralf, chat) == ["ECHO[gpt-4o]: Ralf van Meer: @dev bouw jij de login-pagina?"]

    req = _decision_requests()[-1]
    assert req["model"] == "router-decision"
    q = req["questions"]["ontvanger"]
    assert q["type"] == "choice" and set(q["criteria"]) == {"koen", "dev", "_algemeen"}  # not the author
    state = req["state"]
    assert {d["id"] for d in state["deelnemers"]} == {"ralf", "koen", "dev"}
    assert state["gespreksgeschiedenis"] == [{"afzender": "ralf", "tekst": "@koen zullen we de dev-bot vragen?"}]
    assert state["nieuw_bericht"] == {"afzender": "ralf", "tekst": "bouw jij de login-pagina?"}


def test_a_sure_answer_for_a_person_is_a_mention(login, decision):
    ralf, koen, pid, chat = _project(login)
    decision["answer"] = _answer("koen", 0.8, _algemeen=0.2)
    m = ralf.post(f"/api/chats/{chat}/messages", json={"content": "kun jij de review doen?"}).json()
    assert m["content"] == "@koen kun jij de review doen?"
    assert _unread(koen, pid)[chat] == 1


@pytest.mark.parametrize("answer, offered", [
    (_answer("dev", 0.8, koen=0.1), ["dev"]),                 # a bot needs 0.85
    (_answer("koen", 0.7, _algemeen=0.3), ["koen"]),          # a person needs 0.75
    (_answer("koen", 0.56, dev=0.4), ["koen", "dev"]),        # not clearly ahead of number two
    (_answer("koen", 0.3, _algemeen=0.6), []),                # mostly for everyone: nothing to offer
    (_answer("_algemeen", 0.99), []),                         # for everyone
    (_answer("ralf", 0.99), []),                              # the author, not an option
    (_answer("nobody", 0.99), []),                            # no such handle
])
def test_an_unsure_or_invalid_answer_adds_no_mention_but_may_offer_options(login, decision, answer, offered):
    ralf, koen, pid, chat = _project(login)
    make_bot(ralf, pid, "Dev")
    decision["answer"] = _answer("_algemeen", 0.99)
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "goedemorgen"})  # not the first message
    decision["answer"] = answer
    m = ralf.post(f"/api/chats/{chat}/messages", json={"content": "wat vinden we hiervan?"}).json()
    assert m["content"] == "wat vinden we hiervan?" and "auto_mention" not in m["meta"]
    assert [o["handle"] for o in m["meta"].get("mention_options", [])] == offered
    assert _unread(koen, pid)[chat] == 0
    assert _decision_requests()


def test_the_first_message_of_a_chat_always_offers_recipients(login, decision):
    ralf, koen, pid, chat = _project(login)
    make_bot(ralf, pid, "Dev")
    decision["answer"] = _answer("_algemeen", 0.9, koen=0.06, dev=0.04)  # no conversation yet: "everyone"
    m = ralf.post(f"/api/chats/{chat}/messages", json={"content": "wat vinden we hiervan?"}).json()
    assert m["content"] == "wat vinden we hiervan?" and "auto_mention" not in m["meta"]
    assert [o["handle"] for o in m["meta"]["mention_options"]] == ["koen", "dev"]
    assert _unread(koen, pid)[chat] == 0


def test_the_first_message_offers_bots_first_when_the_model_fails(login, decision):
    ralf, koen, pid, chat = _project(login)
    make_bot(ralf, pid, "Dev")
    decision.update(answer=_answer("koen", 0.99), delay=3)
    m = ralf.post(f"/api/chats/{chat}/messages", json={"content": "eerste"}).json()
    assert [(o["handle"], o["bot"]) for o in m["meta"]["mention_options"]] == [("dev", True), ("koen", False)]


def test_in_doubt_the_author_picks_and_the_bot_starts(login, decision):
    ralf, koen, pid, chat = _project(login)
    make_bot(ralf, pid, "Dev")
    decision["answer"] = _answer("dev", 0.6, koen=0.35)
    m = ralf.post(f"/api/chats/{chat}/messages", json={"content": "maak de tests groen"}).json()
    assert m["meta"]["mention_options"] == [{"handle": "dev", "confidence": 0.6, "bot": True},
                                            {"handle": "koen", "confidence": 0.35, "bot": False}]
    url = f"/api/messages/{m['id']}/mention"
    assert koen.post(url, json={"handle": "dev"}).status_code == 403           # only the author
    assert ralf.post(url, json={"handle": "ralf"}).status_code == 400          # only an offered one
    picked = ralf.post(url, json={"handle": "dev"}).json()
    assert picked["content"] == "@dev maak de tests groen"
    assert picked["meta"] == {"auto_mention": {"handle": "dev", "confidence": 0.6, "picked": True}}
    wait_for(lambda: bot_texts(ralf, chat))
    assert bot_texts(ralf, chat) == ["ECHO[gpt-4o]: Ralf van Meer: @dev maak de tests groen"]
    assert ralf.post(url, json={"handle": "dev"}).status_code == 409           # once


def test_in_doubt_picking_a_person_mentions_them_and_none_forgets_the_options(login, decision):
    ralf, koen, pid, chat = _project(login)
    decision["answer"] = _answer("koen", 0.5, _algemeen=0.4)
    m = ralf.post(f"/api/chats/{chat}/messages", json={"content": "review?"}).json()
    ralf.post(f"/api/messages/{m['id']}/mention", json={"handle": "koen"})
    assert _unread(koen, pid)[chat] == 1
    m2 = ralf.post(f"/api/chats/{chat}/messages", json={"content": "nog een"}).json()
    gone = ralf.post(f"/api/messages/{m2['id']}/mention", json={"handle": None}).json()
    assert gone["content"] == "nog een" and gone["meta"] == {}
    assert _unread(koen, pid)[chat] == 1


def test_a_slow_or_failing_model_never_blocks_the_message(login, decision, monkeypatch):
    ralf, koen, pid, chat = _project(login)
    decision.update(answer=_answer("koen", 0.99), delay=3)
    m = ralf.post(f"/api/chats/{chat}/messages", json={"content": "eerste"}).json()
    assert m["content"] == "eerste"
    decision["delay"] = 0
    monkeypatch.setenv("TB_LLM_API_KEY", "wrong")  # HTTP 401
    assert ralf.post(f"/api/chats/{chat}/messages", json={"content": "tweede"}).json()["content"] == "tweede"


def test_no_router_with_an_explicit_mention_an_open_question_or_when_off(login, decision):
    ralf, koen, pid, chat = _project(login)
    make_bot(ralf, pid, "Dev")
    decision["answer"] = _answer("koen", 0.99)
    ralf.post(f"/api/chats/{chat}/messages", json={"content": "@dev vraag het aan @ralf"})  # the bot asks Ralf
    wait_for(lambda: bot_texts(ralf, chat))
    assert _decision_requests() == []
    m = ralf.post(f"/api/chats/{chat}/messages", json={"content": "het antwoord is 42"}).json()
    assert m["content"] == "het antwoord is 42"  # goes back to the bot that asked
    wait_for(lambda: len(bot_texts(ralf, chat)) == 2)
    assert _decision_requests() == []

    ralf.patch(f"/api/projects/{pid}", json={"auto_mention": False})
    assert ralf.post(f"/api/chats/{chat}/messages", json={"content": "los"}).json()["content"] == "los"
    assert _decision_requests() == []


def test_only_an_owner_switches_it_and_only_when_the_server_has_a_model(login, decision, monkeypatch):
    ralf, koen, pid, chat = _project(login, auto=False)
    assert ralf.get(f"/api/projects/{pid}").json()["auto_mention"] == {"enabled": False, "available": True}  # beta: off
    assert ralf.post(f"/api/chats/{chat}/messages", json={"content": "los"}).json()["content"] == "los"
    assert _decision_requests() == []
    assert koen.patch(f"/api/projects/{pid}", json={"auto_mention": True}).status_code == 403
    monkeypatch.setattr(config, "ROUTER_MODEL", "")
    assert ralf.patch(f"/api/projects/{pid}", json={"auto_mention": True}).status_code == 400
    assert ralf.get(f"/api/projects/{pid}").json()["auto_mention"] == {"enabled": False, "available": False}


def test_decide_uses_confidence_without_probabilities():
    kinds = {"koen": False, "dev": True}
    from app.decision import Choice
    assert router.decide(Choice("koen", 0.9), kinds).handle == "koen"
    assert router.decide(Choice("dev", 0.9), kinds).is_bot
    assert router.decide(Choice("dev", 0.84), kinds) is None
