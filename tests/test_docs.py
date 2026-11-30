from tests.helpers import setup_project


def _write(c, pid, path, text, base=None, force=False):
    return c.put(f"/api/projects/{pid}/doc", params={"path": path},
                 json={"text": text, "base_version": base, "force": force})


def test_create_read_list_save(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    r = _write(a, pid, "docs/plan.md", "# Plan\n")
    assert r.status_code == 200, r.text
    v1 = r.json()["version"]
    d = b.get(f"/api/projects/{pid}/doc", params={"path": "/workspace/docs/plan.md"}).json()
    assert d == {"path": "docs/plan.md", "text": "# Plan\n", "version": v1, "readonly": False}
    assert [f["path"] for f in b.get(f"/api/projects/{pid}/docs").json()] == ["docs/plan.md"]
    r = _write(b, pid, "docs/plan.md", "# Plan\n\nmeer\n", base=v1)
    assert r.status_code == 200 and r.json()["version"] != v1


def test_conflict_and_force(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    v1 = _write(a, pid, "n.md", "een").json()["version"]
    _write(a, pid, "n.md", "twee", base=v1)
    r = _write(a, pid, "n.md", "drie", base=v1)
    assert r.status_code == 409 and r.json()["detail"]["text"] == "twee"
    assert _write(a, pid, "n.md", "nieuw").status_code == 409  # creating over an existing file
    assert _write(a, pid, "n.md", "drie", base=v1, force=True).status_code == 200
    assert a.get(f"/api/projects/{pid}/doc", params={"path": "n.md"}).json()["text"] == "drie"


def test_only_md_inside_workspace(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    for bad in ("x.txt", "../x.md", "/etc/x.md", ".git/x.md", "a/.git/HEAD.md"):
        assert _write(a, pid, bad, "x").status_code == 400, bad
        assert a.get(f"/api/projects/{pid}/doc", params={"path": bad}).status_code in (400, 404), bad
    assert a.get(f"/api/projects/{pid}/doc", params={"path": "nope.md"}).status_code == 404


def test_repo_files_readonly(login):
    from app.sandbox import get_sandbox
    import asyncio
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    asyncio.run(get_sandbox().write_file(pid, "repos/r/README.md", b"# R\n"))
    asyncio.run(get_sandbox().write_file(pid, "repos/r/node_modules/x/README.md", b"x"))
    docs = a.get(f"/api/projects/{pid}/docs").json()
    assert docs == [{"path": "repos/r/README.md", "size": 4, "readonly": True}]
    d = a.get(f"/api/projects/{pid}/doc", params={"path": "repos/r/README.md"}).json()
    assert d["readonly"] is True
    assert _write(a, pid, "repos/r/README.md", "x", base=d["version"]).status_code == 403


def test_non_member_404(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _write(a, pid, "n.md", "x")
    c = login("c@ict.nl")
    assert c.get(f"/api/projects/{pid}/docs").status_code == 404
    assert c.get(f"/api/projects/{pid}/doc", params={"path": "n.md"}).status_code == 404
    assert _write(c, pid, "n.md", "y", force=True).status_code == 404


# ---------------------------------------------------------------- remarks and bots
from tests.helpers import agent_env, make_bot, messages, tool, wait_for  # noqa: E402,F401


def _comment(c, pid, body, **kw):
    return c.post(f"/api/projects/{pid}/doc-comments",
                  json={"path": "docs/plan.md", "line_start": 3, "line_end": 3, "quote": "regel drie", "body": body} | kw)


def _threads(c, pid):
    return c.get(f"/api/projects/{pid}/doc-comments", params={"path": "docs/plan.md"}).json()


def test_plain_remark_reply_resolve(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    _write(a, pid, "docs/plan.md", "# Plan\n\nregel drie\n")
    t = _comment(a, pid, "Klopt dit?").json()
    assert t["line_start"] == 3 and t["quote"] == "regel drie" and t["items"][0]["ask"] is None
    r = b.post(f"/api/doc-comments/{t['id']}/replies", json={"body": "Ja"}).json()
    assert [i["body"] for i in r["items"]] == ["Klopt dit?", "Ja"]
    assert b.patch(f"/api/doc-comments/{t['id']}", json={"status": "resolved"}).json()["status"] == "resolved"
    got = _threads(a, pid)
    assert got["chat_id"] is None and got["threads"][0]["status"] == "resolved"
    assert login("c@ict.nl").get(f"/api/projects/{pid}/doc-comments", params={"path": "docs/plan.md"}).status_code == 404
    assert _comment(a, pid, " ").status_code == 400
    assert _comment(a, pid, "x", line_start=0).status_code == 400


def test_bot_works_on_remark_in_document_chat_and_undo(login, agent_env):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    v = _write(a, pid, "docs/plan.md", "# Plan\n\nregel drie\n").json()["version"]
    bot = make_bot(a, pid, auto_approve=True)
    new = "# Plan\n\nregel 3, korter\n"
    t = _comment(a, pid, tool("write_file", path="docs/plan.md", content=new), bot_id=bot["id"]).json()
    ask = t["items"][0]["ask"]
    assert ask["bot"]["handle"] == "dev" and ask["turn"] and ask["snapshot_id"]
    chat_id = ask["turn"]["chat_id"]
    assert wait_for(lambda: a.get(f"/api/projects/{pid}/doc", params={"path": "docs/plan.md"}).json()["text"] == new)
    done = wait_for(lambda: (x := _threads(a, pid)["threads"][0]["items"][0]["ask"])["answer"] and x)
    assert done["turn"]["status"] in ("running", "done") and done["answer"]["content"].startswith("RESULT")
    first = messages(a, chat_id)[0]
    assert first["content"].startswith("@dev Opmerking bij /workspace/docs/plan.md, regel 3:\n> regel drie")
    assert first["meta"]["doc_comment"]["thread_id"] == t["id"]
    chats = a.get(f"/api/projects/{pid}").json()["chats"]
    assert any(c["id"] == chat_id and c["name"] == "📄 docs/plan.md" for c in chats)
    # a second question reuses the same chat
    r = a.post(f"/api/doc-comments/{t['id']}/replies", json={"body": "nog korter", "bot_id": bot["id"]}).json()
    assert r["items"][1]["ask"]["turn"]["chat_id"] == chat_id
    wait_for(lambda: all(i["ask"]["turn"]["status"] == "done" for i in _threads(a, pid)["threads"][0]["items"]))
    # undo restores the file as it was before the bot
    u = a.post(f"/api/doc-snapshots/{ask['snapshot_id']}/restore").json()
    assert u["version"] == v
    assert a.get(f"/api/projects/{pid}/doc", params={"path": "docs/plan.md"}).json()["text"] == "# Plan\n\nregel drie\n"


def test_bot_approval_shows_under_remark(login, agent_env):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    _write(a, pid, "docs/plan.md", "x\n")
    bot = make_bot(a, pid)  # no auto approve: writing asks the person who asked
    t = _comment(a, pid, tool("write_file", path="docs/plan.md", content="y\n"), bot_id=bot["id"]).json()
    ap = wait_for(lambda: _threads(a, pid)["threads"][0]["items"][0]["ask"]["approvals"])
    assert ap[0]["tool"] == "write_file"
    assert a.post(f"/api/approvals/{ap[0]['id']}", json={"decision": "allow_once"}).status_code == 200
    assert wait_for(lambda: a.get(f"/api/projects/{pid}/doc", params={"path": "docs/plan.md"}).json()["text"] == "y\n")
    assert t["id"]


def test_bot_cannot_be_asked_for_repo_file_or_other_project(login, agent_env):
    import asyncio
    from app.sandbox import get_sandbox
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    other = a.post("/api/projects", json={"name": "Q"}).json()["id"]
    bot_other = make_bot(a, other)
    _write(a, pid, "docs/plan.md", "x\n")
    assert _comment(a, pid, "x", bot_id=bot_other["id"]).status_code == 404
    asyncio.run(get_sandbox().write_file(pid, "repos/r/README.md", b"# R\n"))
    bot = make_bot(a, pid)
    assert _comment(a, pid, "x", bot_id=bot["id"], path="repos/r/README.md").status_code == 403


# ---------------------------------------------------------------- repo files through a worktree
def _git_repo(pid, monkeypatch):
    """repos/r in the project's local workspace, a git repo with docs/readme.md; tb-worktree from sandbox/ on PATH."""
    import os
    import subprocess
    from app.sandbox import get_sandbox
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    monkeypatch.setenv("PATH", f"{root}/sandbox:{os.environ['PATH']}")
    ws = get_sandbox().workspace(pid)
    repo = os.path.join(ws, "repos", "r")
    os.makedirs(os.path.join(repo, "docs"))
    open(os.path.join(repo, "docs", "readme.md"), "w").write("# R\n\nregel\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", repo]
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-qm", "init"], check=True)
    return ws


def test_repo_file_opens_in_own_worktree_and_chat(login, monkeypatch, agent_env):
    import os
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    ws = _git_repo(pid, monkeypatch)
    r = a.post(f"/api/projects/{pid}/doc/worktree", json={"path": "/workspace/repos/r/docs/readme.md"})
    assert r.status_code == 200, r.text
    w = r.json()
    assert w["path"] == f"work/chat-{w['chat_id']}/r/docs/readme.md" and w["exists"] is True
    assert w["branch"].startswith("docs/") and w["branch"].endswith(f"/chat-{w['chat_id']}")
    assert os.path.exists(os.path.join(ws, w["worktree"], ".git"))
    chats = {c["id"]: c["name"] for c in a.get(f"/api/projects/{pid}").json()["chats"]}
    assert chats[w["chat_id"]].startswith("📄 r (")
    # the worktree copy is editable, the main checkout stays untouched
    d = a.get(f"/api/projects/{pid}/doc", params={"path": w["path"]}).json()
    assert d["readonly"] is False
    assert _write(a, pid, w["path"], "# R\n\nnieuw\n", base=d["version"]).status_code == 200
    assert open(os.path.join(ws, "repos/r/docs/readme.md")).read() == "# R\n\nregel\n"
    # a second file of the same repo: same chat, same worktree (one branch, one PR)
    again = a.post(f"/api/projects/{pid}/doc/worktree", json={"path": "repos/r/docs/readme.md"}).json()
    assert (again["chat_id"], again["branch"]) == (w["chat_id"], w["branch"])
    # someone else gets their own
    other = b.post(f"/api/projects/{pid}/doc/worktree", json={"path": "repos/r/docs/readme.md"}).json()
    assert other["chat_id"] != w["chat_id"] and other["branch"] != w["branch"]
    # a bot asked about the worktree file works in that chat
    bot = make_bot(a, pid, auto_approve=True)
    t = a.post(f"/api/projects/{pid}/doc-comments", json={"path": w["path"], "line_start": 3, "line_end": 3,
                                                          "quote": "nieuw", "body": "korter", "bot_id": bot["id"]}).json()
    assert t["items"][0]["ask"]["turn"]["chat_id"] == w["chat_id"]
    first = messages(a, w["chat_id"])[0]["content"]
    assert f"worktree /workspace/work/chat-{w['chat_id']}/r" in first


def test_doc_worktree_only_for_repo_files(login):
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    for bad in ("docs/x.md", "repos/x.md", "repos/../etc/x.md", "repos/.git/x.md"):
        assert a.post(f"/api/projects/{pid}/doc/worktree", json={"path": bad}).status_code == 400, bad
    assert login("c@ict.nl").post(f"/api/projects/{pid}/doc/worktree", json={"path": "repos/r/a.md"}).status_code == 404


# ---------------------------------------------------------------- @people and @bots in the text of a remark
def test_remark_for_a_person_lands_in_the_document_chat(login):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    _write(a, pid, "docs/plan.md", "# Plan\n\nregel drie\n")
    t = _comment(a, pid, "@b kijk jij hiernaar?", excerpt="  regel\n drie ").json()
    assert t["excerpt"] == "regel drie" and t["items"][0]["ask"] is None
    chat_id = _threads(a, pid)["chat_id"]
    first = messages(a, chat_id)[0]
    assert first["content"].startswith("Opmerking bij /workspace/docs/plan.md, regel 3:\n> regel drie\n"
                                       "Het gaat om dit stuk: \"regel drie\"")
    assert first["content"].endswith("@b kijk jij hiernaar?") and first["meta"]["doc_comment"]["thread_id"] == t["id"]
    unread = {c["id"]: c["unread"] for c in b.get(f"/api/projects/{pid}").json()["chats"]}
    assert unread[chat_id] == 1
    assert a.get(f"/api/chats/{chat_id}/turns").json() == []
    # a plain note (no one named) stays in the editor only
    _comment(a, pid, "alleen een notitie")
    assert len(messages(a, chat_id)) == 1


def test_bots_named_in_a_remark_work_one_after_another(login, agent_env):
    (a, b), pid, _ = setup_project(login, "a@ict.nl", "b@ict.nl")
    _write(a, pid, "docs/plan.md", "# Plan\n\nregel drie\n")
    make_bot(a, pid, name="Dev", auto_approve=True)
    make_bot(a, pid, name="Rev", auto_approve=True)
    body = "@b @rev @dev " + tool("write_file", path="docs/plan.md", content="nieuw\n")
    t = _comment(a, pid, body).json()
    first, second = t["items"]
    assert first["body"] == body and first["ask"]["bot"]["handle"] == "rev" and first["ask"]["turn"]
    assert second["body"] == "" and second["ask"]["bot"]["handle"] == "dev"
    done = wait_for(lambda: (x := _threads(a, pid)["threads"][0]["items"]) and all(
        i["ask"]["turn"] and i["ask"]["turn"]["status"] == "done" for i in x) and x, timeout=20)
    assert done[0]["ask"]["snapshot_id"] != done[1]["ask"]["snapshot_id"]
    chat_id = done[0]["ask"]["turn"]["chat_id"]
    texts = [(m["author"]["type"], m["content"]) for m in messages(a, chat_id) if m["kind"] == "text"]
    order = [c.split(" ")[0] if who == "user" else "bot" for who, c in texts]
    assert order[:3] == ["@rev", "bot", "@dev"]  # dev starts only after rev answered
    assert texts[2][1].endswith(body)  # the second bot gets the same remark
    unread = {c["id"]: c["unread"] for c in b.get(f"/api/projects/{pid}").json()["chats"]}
    assert unread[chat_id] >= 1  # @b is named in the question to the bot


def test_bot_named_on_a_readonly_file_is_refused(login, agent_env):
    import asyncio
    from app.sandbox import get_sandbox
    (a,), pid, _ = setup_project(login, "a@ict.nl")
    make_bot(a, pid)
    asyncio.run(get_sandbox().write_file(pid, "repos/r/README.md", b"# R\n"))
    assert _comment(a, pid, "@dev korter", path="repos/r/README.md").status_code == 403
    assert _comment(a, pid, "@nobody korter", path="repos/r/README.md").status_code == 200


def test_resolve_finds_chat_worktree_then_repo(login):
    from app.sandbox import get_sandbox
    import asyncio
    (a,), pid, chat = setup_project(login, "a@ict.nl")
    sb = get_sandbox()
    asyncio.run(sb.write_file(pid, "repos/r/docs/plan.md", b"main"))
    asyncio.run(sb.write_file(pid, f"work/chat-{chat}/r/docs/plan.md", b"branch"))
    asyncio.run(sb.write_file(pid, "work/chat-99999/r/docs/other.md", b"other chat"))
    url = f"/api/projects/{pid}/doc/resolve"
    assert a.get(url, params={"path": "docs/plan.md", "chat_id": chat}).json() == {"path": f"work/chat-{chat}/r/docs/plan.md"}
    assert a.get(url, params={"path": "/workspace/docs/plan.md"}).json() == {"path": "repos/r/docs/plan.md"}
    assert a.get(url, params={"path": "docs/other.md", "chat_id": chat}).status_code == 404
    _write(a, pid, "docs/plan.md", "top")
    assert a.get(url, params={"path": "docs/plan.md", "chat_id": chat}).json() == {"path": "docs/plan.md"}
    assert a.get(url, params={"path": "../x.md"}).status_code == 400
    assert login("c@ict.nl").get(url, params={"path": "docs/plan.md"}).status_code == 404
