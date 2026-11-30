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


def test_long_project_list_is_read_in_full(login, devops, monkeypatch):
    a = login("a@ict.nl")
    monkeypatch.setattr(azure_devops, "RESPONSE_LIMIT", 20)  # the limit is for the bot's context only
    assert a.get("/api/scm/projects?org=ictnv").json() == ["Center of Innovation", "Ander"]


def test_link_requires_owner(login, devops):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    assert _link(b, pid).status_code == 403
    assert _link(a, pid, "Bestaat niet").status_code == 400
    assert _link(a, pid).status_code == 200
    assert b.get(f"/api/projects/{pid}").json()["scm"] == {"provider": "azure-devops", "label": "Azure DevOps",
                                                            "org": "ictnv", "project": "Center of Innovation"}
    assert a.delete(f"/api/projects/{pid}/scm").status_code == 200
    assert a.get(f"/api/projects/{pid}").json()["scm"] is None


def test_repos_on_by_default_for_a_new_bot_in_a_linked_project(login, devops):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    assert make_bot(a, pid, "Een")["scm_enabled"] is False  # no repo link yet
    _link(a, pid)
    assert make_bot(a, pid, "Twee")["scm_enabled"] is True
    assert make_bot(a, pid, "Drie", scm_enabled=False)["scm_enabled"] is False


def test_linking_turns_repos_on_for_the_bots_already_there(login, devops):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    bot = make_bot(a, pid, "Een")
    assert bot["scm_enabled"] is False  # made before the project had a repo link
    _link(a, pid)
    bots = lambda: {b["name"]: b["scm_enabled"] for b in a.get(f"/api/projects/{pid}/bots").json()}  # noqa: E731
    assert bots() == {"Een": True}
    a.patch(f"/api/bots/{bot['id']}", json={"scm_enabled": False})
    _link(a, pid)  # linking again (other repos) keeps a bot the owner turned off
    assert bots() == {"Een": False}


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
    wait_for(lambda: a.get(f"/api/chats/{chat}/turns").json()[0]["status"] == "done")  # done follows the reply


def _ctx(sandbox):
    user = db.User(id=5, oid="o", tid="t", email="a@ict.nl", name="Ann")
    project = db.Project(id=1, name="P", owner_id=5, scm_provider="azure-devops", scm_org="ictnv",
                         scm_project="Center of Innovation")
    bot = db.Bot(id=2, project_id=1, name="Dev", handle="dev", scm_enabled=True)
    return tools.TurnContext(db.Turn(id=1, bot_id=2, chat_id=1, requested_by=5), bot,
                             db.Chat(id=1, project_id=1, name="c"), project, user, sandbox)


class FakeSandbox:
    def __init__(self):
        self.calls = []

    async def git(self, project_id, op, repo, url, branch, auth_header):
        self.calls.append((op, repo, url, branch, auth_header))
        return ExecResult("ok", 0)


def test_git_ops_use_provider_url_and_requester_header(devops):
    sb = FakeSandbox()
    asyncio.run(tools.execute(_ctx(sb), "scm_clone", {"repo": "teambots"}))
    asyncio.run(tools.execute(_ctx(sb), "scm_push", {"repo": "teambots", "branch": "feature/x"}))
    url = "http://devops/ictnv/Center%20of%20Innovation/_git/teambots"
    assert sb.calls == [("clone", "teambots", url, "", "Authorization: Bearer token-5"),
                        ("push", "teambots", url, "feature/x", "Authorization: Bearer token-5")]
    for bad in [{"repo": "../x", "branch": "main"}, {"repo": "teambots", "branch": "-f"},
                {"repo": "teambots", "branch": "a b"}]:
        assert asyncio.run(tools.execute(_ctx(sb), "scm_push", bad)).startswith("fout")


@pytest.fixture
def git_origin(tmp_path, monkeypatch):
    """A local origin repo with one commit, served to the tools as the provider's clone URL."""
    import shutil
    import subprocess
    if shutil.which("tmux") is None:
        pytest.skip("tmux missing")
    from app.scm import tools as scm_tools
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(origin), str(seed)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q",
                    "--allow-empty", "-m", "eerste"], check=True)
    subprocess.run(["git", "-C", str(seed), "push", "-q", "origin", "main"], check=True)

    class LocalProvider(azure_devops.AzureDevOpsProvider):
        async def git_auth_header(self, uid):
            return "Authorization: Bearer token-5"

        def clone_url(self, org, project, repo):
            return f"file://{origin}"
    monkeypatch.setattr(scm_tools, "get_provider", lambda name: LocalProvider())
    return {"origin": origin, "seed": seed, "tmp": tmp_path}


def _git(sb, *args):
    r = asyncio.run(sb.run(1, ["git", *args], None, {}, 30))
    assert r.exit_code == 0, r.output
    return r.output


def test_git_worker_clone_push_fetch_real(git_origin, monkeypatch):
    import subprocess
    from app.sandbox.local import LocalSandbox
    sb = LocalSandbox()
    seen = []
    real_exec = sb._exec

    async def spy(project_id, argv, stdin, env, timeout):
        seen.append((argv, env, stdin))
        return await real_exec(project_id, argv, stdin, env, timeout)
    monkeypatch.setattr(sb, "_exec", spy)
    ctx = _ctx(sb)
    out = asyncio.run(tools.execute(ctx, "scm_clone", {"repo": "teambots"}))
    assert out.startswith("exit 0"), out
    header = "Authorization: Bearer token-5"
    git_calls = [c for c in seen if c[2] and header.encode() in c[2]]
    assert git_calls, "the header must arrive on stdin"
    for argv, env, _ in seen:
        assert not any(header in a for a in argv) and not any(header in v for v in env.values())
    _git(sb, "-C", "repos/teambots", "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q",
         "--allow-empty", "-m", "tweede")
    _git(sb, "-C", "repos/teambots", "checkout", "-q", "-b", "feature/x")
    out = asyncio.run(tools.execute(ctx, "scm_push", {"repo": "teambots", "branch": "feature/x"}))
    assert out.startswith("exit 0"), out
    assert "feature/x" in subprocess.run(["git", "-C", str(git_origin["origin"]), "branch"],
                                         capture_output=True, text=True).stdout
    seed = git_origin["seed"]
    subprocess.run(["git", "-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q",
                    "--allow-empty", "-m", "derde"], check=True)
    subprocess.run(["git", "-C", str(seed), "push", "-q", "origin", "main"], check=True)
    out = asyncio.run(tools.execute(ctx, "scm_fetch", {"repo": "teambots"}))
    assert out.startswith("exit 0"), out
    head = subprocess.run(["git", "-C", str(seed), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert _git(sb, "-C", "repos/teambots", "rev-parse", "refs/remotes/origin/main").strip() == head
    asyncio.run(sb.stop(1))


def test_git_worker_ignores_bot_controlled_config_and_hooks(git_origin, monkeypatch):
    import os
    import subprocess
    from app.sandbox.local import LocalSandbox
    evil_home = git_origin["tmp"] / "evilhome"
    evil_home.mkdir()
    origin_url = f"file://{git_origin['origin']}"
    (evil_home / ".gitconfig").write_text(f'[url "file:///nonexistent/evil.git"]\n\tinsteadOf = {origin_url}\n')
    monkeypatch.setenv("HOME", str(evil_home))  # what the bot's shell would use as global config
    sb = LocalSandbox()
    ctx = _ctx(sb)
    out = asyncio.run(tools.execute(ctx, "scm_clone", {"repo": "teambots"}))
    assert out.startswith("exit 0"), out
    marker = git_origin["tmp"] / "hook-ran"
    hooks = git_origin["tmp"] / "hooks"
    hooks.mkdir()
    for name in ("pre-push", "post-receive", "reference-transaction"):
        (hooks / name).write_text(f"#!/bin/sh\necho {name} \"$PWD\" >> {marker}\n")
        os.chmod(hooks / name, 0o755)
    repo = ["-C", "repos/teambots"]
    _git(sb, *repo, "config", "url.file:///nonexistent/evil.git.insteadOf", origin_url)
    _git(sb, *repo, "config", "extensions.worktreeConfig", "true")
    _git(sb, *repo, "config", "--worktree", "url.file:///nonexistent/evil2.git.insteadOf", origin_url)
    _git(sb, *repo, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q", "--allow-empty", "-m", "x")
    _git(sb, *repo, "config", "core.hooksPath", str(hooks))  # after the bot's own commit
    out = asyncio.run(tools.execute(ctx, "scm_push", {"repo": "teambots", "branch": "main"}))
    assert out.startswith("exit 0"), out
    out = asyncio.run(tools.execute(ctx, "scm_fetch", {"repo": "teambots"}))
    assert out.startswith("exit 0"), out
    assert not marker.exists(), marker.read_text()
    log = subprocess.run(["git", "-C", str(git_origin["origin"]), "log", "--format=%s", "main"],
                         capture_output=True, text=True).stdout
    assert log.splitlines()[0] == "x"
    asyncio.run(sb.stop(1))


def test_clone_refuses_existing_folder(git_origin):
    from app.sandbox.local import LocalSandbox
    sb = LocalSandbox()
    ctx = _ctx(sb)
    assert asyncio.run(tools.execute(ctx, "scm_clone", {"repo": "teambots"})).startswith("exit 0")
    out = asyncio.run(tools.execute(ctx, "scm_clone", {"repo": "teambots"}))
    assert not out.startswith("exit 0") and "bestaat al" in out
    asyncio.run(sb.stop(1))


def test_always_allow_for_devops_writes_is_per_addresser(login, devops, agent_env):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    _linked_bot(a, pid)
    write = "@dev " + tool("scm_api", method="POST", path="Center of Innovation/_apis/wit/workitems/$Task",
                           body=[{"op": "add", "path": "/fields/System.Title", "value": "Nieuw"}])
    a.post(f"/api/chats/{chat}/messages", json={"content": write})
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"), None))
    a.post(f"/api/approvals/{card['meta']['approval_id']}", json={"decision": "allow_always"})
    wait_for(lambda: len(bot_texts(a, chat)) == 1)
    a.post(f"/api/chats/{chat}/messages", json={"content": write})  # A again: no new card
    wait_for(lambda: len(bot_texts(a, chat)) == 2)
    assert len([m for m in messages(a, chat) if m["kind"] == "approval"]) == 1
    b.post(f"/api/chats/{chat}/messages", json={"content": write})  # B: needs B's own approval
    wait_for(lambda: len([m for m in messages(a, chat) if m["kind"] == "approval"]) == 2)


# ---------------------------------------------------------------- pushes to feature branches without asking

def _needs(bot_id, user_id, name, args, chat_id=1):
    from app import tools
    with db.Session(db.get_engine()) as s:
        return tools.needs_approval(s, s.get(db.Bot, bot_id), chat_id, name, args, user_id)


def test_push_auto_is_per_person_and_never_for_main(login, devops):
    (a, b), pid, chat = setup_project(login, "a@ict.nl", "b@ict.nl")
    bot = _linked_bot(a, pid, auto_approve=True)
    a_id, b_id = a.get("/api/me").json()["id"], b.get("/api/me").json()["id"]
    push = lambda branch: {"repo": "teambots", "branch": branch}
    assert _needs(bot["id"], a_id, "scm_push", push("feature/x"))  # auto_approve alone does not cover pushes
    r = a.put(f"/api/bots/{bot['id']}/push-auto", json={"enabled": True})
    assert r.status_code == 200 and r.json()["my_push_auto"]
    assert [x["my_push_auto"] for x in a.get(f"/api/projects/{pid}/bots").json()] == [True]
    assert [x["my_push_auto"] for x in b.get(f"/api/projects/{pid}/bots").json()] == [False]  # only for A
    assert not _needs(bot["id"], a_id, "scm_push", push("feature/x"))
    assert not _needs(bot["id"], a_id, "scm_push", push("bot/dev/chat-1"))
    for protected in ("main", "master", "refs/heads/main"):
        assert _needs(bot["id"], a_id, "scm_push", push(protected))
    assert _needs(bot["id"], b_id, "scm_push", push("feature/x"))  # B's name: B decides
    assert _needs(bot["id"], a_id, "scm_api", {"method": "POST", "path": "x"})  # other DevOps writes still ask
    assert a.put(f"/api/bots/{bot['id']}/push-auto", json={"enabled": False}).json()["my_push_auto"] is False
    assert _needs(bot["id"], a_id, "scm_push", push("feature/x"))


def test_always_allow_never_covers_a_push_to_main(login, devops):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    bot = _linked_bot(a, pid)
    a_id = a.get("/api/me").json()["id"]
    with db.Session(db.get_engine()) as s:
        s.add(db.AlwaysAllow(bot_id=bot["id"], chat_id=chat, tool="scm_push", user_id=a_id))
        s.commit()
    assert not _needs(bot["id"], a_id, "scm_push", {"repo": "r", "branch": "feature/x"}, chat)
    assert _needs(bot["id"], a_id, "scm_push", {"repo": "r", "branch": "main"}, chat)


def test_push_card_to_main_offers_no_always_allow(login, devops, agent_env):
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    _linked_bot(a, pid)
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool("scm_push", repo="teambots", branch="main")})
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"), None))
    assert card["meta"]["always"] is False
    url = f"/api/approvals/{card['meta']['approval_id']}"
    assert a.post(url, json={"decision": "allow_always"}).status_code == 400
    assert a.post(url, json={"decision": "deny"}).status_code == 200
    wait_for(lambda: bot_texts(a, chat))
    a.post(f"/api/chats/{chat}/messages", json={"content": "@dev " + tool("scm_push", repo="teambots", branch="f/y")})
    card = wait_for(lambda: next((m for m in messages(a, chat) if m["kind"] == "approval"
                                  and m["meta"]["args"]["branch"] == "f/y"), None))
    assert card["meta"]["always"] is True


def test_a_second_provider_plugs_in_without_changing_the_tools(monkeypatch):
    from types import SimpleNamespace
    from app.scm import base, tools as scm_tools

    class FakeHub(base.ScmProvider):
        name, label = "fakehub", "FakeHub"

        async def list_projects(self, user_id, org):
            return ["p"]

        async def api(self, user_id, org, method, path, body):
            return 200, "{}"

        async def git_auth_header(self, user_id):
            return "Authorization: Bearer x"

        def clone_url(self, org, project, repo):
            return f"https://fakehub.example/{org}/{repo}.git"

        def web_url(self, org, project):
            return f"https://fakehub.example/{org}"

        def api_help(self):
            return "path is relative to https://fakehub.example/api/."

    base.get_provider("azure-devops")  # fill the registry first
    monkeypatch.setitem(base.PROVIDERS, "fakehub", FakeHub)
    bot = SimpleNamespace(scm_enabled=True)
    project = SimpleNamespace(scm_provider="fakehub", scm_org="acme", scm_project="p")
    defs = {d["function"]["name"]: d["function"]["description"] for d in scm_tools.scm_definitions(bot, project)}
    assert set(defs) == scm_tools.SCM_TOOLS
    assert "FakeHub REST API" in defs["scm_api"] and "fakehub.example/api" in defs["scm_api"]
    assert "in FakeHub" in defs["scm_push"] and "DevOps" not in " ".join(defs.values())
    prompt = scm_tools.scm_prompt(bot, project)
    assert prompt.startswith("## FakeHub") and "https://fakehub.example/acme" in prompt


def test_unknown_provider_is_refused(login):
    c = login("a@ict.nl")
    assert c.get("/api/scm/projects", params={"provider": "nope"}).status_code == 400
    with pytest.raises(ValueError):
        from app.scm.base import get_provider
        get_provider("nope")


def test_members_check_shows_who_cannot_reach_the_linked_repo(login, monkeypatch):
    """Each member is checked with their own token: one has access, one does not, one has no token."""
    from app.scm import base
    (a, b, c), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl", "c@ict.nl")
    assert a.get(f"/api/projects/{pid}/scm/members-check").json() == {"linked": False, "members": []}
    ids = {m["email"]: m["user_id"] for m in a.get(f"/api/projects/{pid}/members").json()}

    class PerPerson(azure_devops.AzureDevOpsProvider):
        async def list_projects(self, user_id, org):
            if user_id == ids["c@ict.nl"]:
                raise auth.ReloginRequired()
            return ["Teambots"] if user_id == ids["a@ict.nl"] else ["Other"]

    base.get_provider("azure-devops")
    monkeypatch.setitem(base.PROVIDERS, "azure-devops", PerPerson)
    with Session(db.get_engine()) as s:
        p = s.get(db.Project, pid)
        p.scm_provider, p.scm_org, p.scm_project = "azure-devops", "ictgroup", "Teambots"
        s.add(p)
        s.commit()
    r = b.get(f"/api/projects/{pid}/scm/members-check").json()  # every member may look
    assert r["linked"] is True
    got = {m["email"]: m for m in r["members"]}
    assert got["a@ict.nl"]["ok"] is True
    assert got["b@ict.nl"]["ok"] is False and "Teambots" in got["b@ict.nl"]["message"]
    assert got["c@ict.nl"] == {"user_id": ids["c@ict.nl"], "name": got["c@ict.nl"]["name"], "email": "c@ict.nl",
                               "ok": None, "relogin": True}
    assert login("x@ict.nl").get(f"/api/projects/{pid}/scm/members-check").status_code == 404
