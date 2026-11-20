import asyncio

import httpx
import pytest
from sqlmodel import Session

from app import auth, db, tools
from app.sandbox import ExecResult
from app.scm import azure_devops
from tests import mock_devops
from tests.helpers import agent_env, bot_texts, make_bot, messages, setup_project, tool, wait_for  # noqa: F401


@pytest.fixture
def devops(monkeypatch):
    monkeypatch.setenv("TB_DEVOPS_BASE_URL", "http://devops/")
    monkeypatch.setattr(azure_devops, "_transport", httpx.ASGITransport(app=mock_devops.app))
    monkeypatch.setattr(auth, "get_devops_token", lambda uid: f"token-{uid}")
    mock_devops.SEEN["auth"].clear()


def _link(c, pid, project="Center of Innovation"):
    return c.put(f"/api/projects/{pid}/scm", json={"provider": "azure-devops", "org": "ictnv", "project": project})


def test_list_devops_projects(login, devops):
    a = login("a@ict.nl")
    assert a.get("/api/scm/projects?org=ictnv").json() == ["Center of Innovation", "Ander"]


def test_link_requires_owner(login, devops):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    assert _link(b, pid).status_code == 403
    assert _link(a, pid, "Bestaat niet").status_code == 400
    assert _link(a, pid).status_code == 200
    assert b.get(f"/api/projects/{pid}").json()["scm"] == {"provider": "azure-devops", "org": "ictnv",
                                                            "project": "Center of Innovation"}
    assert a.delete(f"/api/projects/{pid}/scm").status_code == 200
    assert a.get(f"/api/projects/{pid}").json()["scm"] is None


def test_tools_absent_without_scm_enabled_or_link(login, devops):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    with Session(db.get_engine()) as s:
        p = s.get(db.Project, pid)
        bot = db.Bot(project_id=pid, name="x", handle="x", scm_enabled=True)
        names = lambda: {t["function"]["name"] for t in tools.definitions(bot, p)}  # noqa: E731
        assert "scm_api" not in names()  # not linked
        _link(a, pid)
        s.refresh(p)
        assert {"scm_api", "scm_clone", "scm_fetch", "scm_push"} <= names()
        bot.scm_enabled = False
        assert "scm_api" not in names()


def _linked_bot(a, pid, **kw):
    _link(a, pid)
    return make_bot(a, pid, scm_enabled=True, **kw)


def test_scm_api_get_uses_requester_token(login, devops, agent_env):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _linked_bot(a, pid)
    b_id = b.get("/api/me").json()["id"]
    b.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "scm_api", method="GET", path="Center of Innovation/_apis/wit/workitems/5")})
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert "Werkitem 5" in reply
    assert mock_devops.SEEN["auth"][-1] == f"Bearer token-{b_id}"
    assert mock_devops.SEEN["requests"][-1][2]["api-version"] == "7.1"
    assert not [m for m in messages(a, chat) if m["kind"] == "approval"]


def test_scm_api_rejects_foreign_host_and_traversal(login, devops):
    p = azure_devops.AzureDevOpsProvider()
    for bad in ["https://evil.com/x", "//evil.com/x", "../../x", "/x", "a/../../b", "a\\b"]:
        with pytest.raises(ValueError):
            asyncio.run(p.api(1, "ictnv", "GET", bad, None))
    with pytest.raises(ValueError):
        asyncio.run(p.api(1, "evil.com/x", "GET", "_apis/projects", None))
    assert mock_devops.SEEN["auth"] == []


def test_write_needs_approval_even_with_auto_approve(login, devops, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _linked_bot(a, pid, auto_approve=True)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "scm_api", method="POST", path="Center of Innovation/_apis/wit/workitems/$Task",
        body=[{"op": "add", "path": "/fields/System.Title", "value": "Nieuw"}])})
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"), None))
    assert card["meta"]["tool"] == "scm_api"
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_once"})
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert "application/json-patch+json" in reply and '"id": 99' in reply.replace('"id":99', '"id": 99')


def test_relogin_card_on_missing_token(login, devops, agent_env, monkeypatch):
    def no_token(uid):
        raise auth.ReloginRequired()
    monkeypatch.setattr(auth, "get_devops_token", no_token)
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _link_ok = None  # linking needs a token; link directly in the database
    with Session(db.get_engine()) as s:
        p = s.get(db.Project, pid)
        p.scm_provider, p.scm_org, p.scm_project = "azure-devops", "ictnv", "Center of Innovation"
        s.add(p); s.commit()
    make_bot(a, pid, scm_enabled=True)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool(
        "scm_api", method="GET", path="_apis/projects")})
    reply = wait_for(lambda: bot_texts(a, chat))[0]
    assert "verlopen" in reply
    cards = [m for m in messages(a, chat) if m["kind"] == "relogin"]
    assert len(cards) == 1 and cards[0]["meta"]["user_id"] == a.get("/api/me").json()["id"]
    turns = a.get(f"/api/chats/{chat}/turns").json()
    assert turns[0]["status"] == "done"


class FakeSandbox:
    def __init__(self):
        self.runs = []

    async def run(self, project_id, argv, stdin, env, timeout):
        self.runs.append((argv, stdin, env))
        return ExecResult("ok", 0)


def _ctx(sandbox):
    user = db.User(id=5, oid="o", tid="t", email="a@ict.nl", name="Ann")
    project = db.Project(id=1, name="P", owner_id=5, scm_provider="azure-devops", scm_org="ictnv",
                         scm_project="Center of Innovation")
    bot = db.Bot(id=2, project_id=1, name="Dev", handle="dev", scm_enabled=True)
    return tools.TurnContext(db.Turn(id=1, bot_id=2, chat_id=1, requested_by=5), bot,
                             db.Chat(id=1, project_id=1, name="c"), project, user, sandbox)


def test_clone_token_not_in_argv_or_env(devops):
    sb = FakeSandbox()
    asyncio.run(tools.execute(_ctx(sb), "scm_clone", {"repo": "teambots"}))
    argv, stdin, env = sb.runs[-1]
    assert stdin == b"Authorization: Bearer token-5\n"
    assert not any("token-5" in a for a in argv)
    assert not any("token-5" in v for v in env.values())
    assert "http://devops/ictnv/Center%20of%20Innovation/_git/teambots" in argv
    assert "repos/teambots" in argv


def test_push_and_fetch_use_explicit_provider_url(devops):
    sb = FakeSandbox()
    asyncio.run(tools.execute(_ctx(sb), "scm_push", {"repo": "teambots", "branch": "feature/x"}))
    argv, stdin, _ = sb.runs[-1]
    assert "http://devops/ictnv/Center%20of%20Innovation/_git/teambots" in argv and "feature/x" in " ".join(argv)
    assert "origin" not in argv
    for bad in [{"repo": "../x", "branch": "main"}, {"repo": "teambots", "branch": "-f"},
                {"repo": "teambots", "branch": "a b"}]:
        assert asyncio.run(tools.execute(_ctx(sb), "scm_push", bad)).startswith("fout")


def test_git_wrapper_really_clones_pushes_and_refuses_risky_config(devops, tmp_path, monkeypatch):
    import shutil
    import subprocess
    if shutil.which("tmux") is None:
        pytest.skip("tmux missing")
    from app.sandbox.local import LocalSandbox
    from app.scm import tools as scm_tools
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(origin), str(seed)], check=True)
    subprocess.run(["git", "-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q",
                    "--allow-empty", "-m", "eerste"], check=True)
    subprocess.run(["git", "-C", str(seed), "push", "-q", "origin", "main"], check=True)

    class LocalProvider:
        async def git_auth_header(self, uid):
            return "Authorization: Bearer token-5"

        def clone_url(self, org, project, repo):
            return str(origin)
    monkeypatch.setattr(scm_tools, "get_provider", lambda name: LocalProvider())
    sb = LocalSandbox()
    ctx = _ctx(sb)
    out = asyncio.run(tools.execute(ctx, "scm_clone", {"repo": "teambots"}))
    assert out.startswith("exit 0"), out
    r = asyncio.run(sb.run(1, ["sh", "-c", "cd repos/teambots && git -c user.name=t -c user.email=t@x commit -q "
                                           "--allow-empty -m tweede && git checkout -q -b feature/x"], None, {}, 30))
    assert r.exit_code == 0, r.output
    out = asyncio.run(tools.execute(ctx, "scm_push", {"repo": "teambots", "branch": "feature/x"}))
    assert out.startswith("exit 0"), out
    assert "feature/x" in subprocess.run(["git", "-C", str(origin), "branch"], capture_output=True, text=True).stdout
    asyncio.run(sb.run(1, ["git", "-C", "repos/teambots", "config", "url.https://evil.example/.insteadOf",
                           str(origin)], None, {}, 30))
    out = asyncio.run(tools.execute(ctx, "scm_push", {"repo": "teambots", "branch": "feature/x"}))
    assert out.startswith("exit 90") and "geweigerd" in out
    asyncio.run(sb.stop(1))
