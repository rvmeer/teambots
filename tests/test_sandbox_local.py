import asyncio
import shutil

import pytest

from app.sandbox.local import LocalSandbox

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux missing")


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def sb():
    s = LocalSandbox()
    run(s.ensure(1))
    yield s
    run(s.stop(1))


def test_session_keeps_cwd_between_commands(sb):
    assert run(sb.exec_in_session(1, 7, "mkdir -p sub && cd sub", {}, 10)).exit_code == 0
    r = run(sb.exec_in_session(1, 7, "pwd", {}, 10))
    assert r.output.strip().endswith("/sub") and r.exit_code == 0


def test_exit_code_and_timeout(sb):
    assert run(sb.exec_in_session(1, 7, "echo hoi; (exit 3)", {}, 10)).exit_code == 3
    r = run(sb.exec_in_session(1, 7, "echo voor; sleep 5", {}, 1))
    assert r.timed_out and "voor" in r.output
    assert run(sb.exec_in_session(1, 7, "echo daarna", {}, 10)).output.strip() == "daarna"


def test_exit_in_session_recreates_session(sb):
    assert run(sb.exec_in_session(1, 7, "exit 4", {}, 10)).exit_code == 4
    assert run(sb.exec_in_session(1, 7, "echo terug", {}, 10)).output.strip() == "terug"


def test_sessions_are_per_bot(sb):
    run(sb.exec_in_session(1, 1, "mkdir -p a && cd a", {}, 10))
    run(sb.exec_in_session(1, 2, "mkdir -p b && cd b", {}, 10))
    assert run(sb.exec_in_session(1, 1, "pwd", {}, 10)).output.strip().endswith("/a")
    assert run(sb.exec_in_session(1, 2, "pwd", {}, 10)).output.strip().endswith("/b")


def test_env_is_passed_to_command(sb):
    r = run(sb.exec_in_session(1, 7, 'echo "$GIT_AUTHOR_NAME"', {"GIT_AUTHOR_NAME": "Ann O'Neil"}, 10))
    assert r.output.strip() == "Ann O'Neil"


def test_files_roundtrip(sb):
    run(sb.write_file(1, "uploads/a.txt", b"hallo"))
    assert run(sb.read_file(1, "uploads/a.txt")) == b"hallo"
    entries = run(sb.list_files(1, "uploads"))
    assert [(e.path, e.size, e.is_dir) for e in entries] == [("uploads/a.txt", 5, False)]
    run(sb.delete_file(1, "uploads/a.txt"))
    assert run(sb.list_files(1, "uploads")) == []


def test_path_escape_rejected(sb):
    for bad in ["../x", "/etc/passwd", "a/../../x"]:
        with pytest.raises(ValueError):
            run(sb.read_file(1, bad))
    run(sb.exec_in_session(1, 7, "ln -s /etc link", {}, 10))
    with pytest.raises(ValueError):
        run(sb.read_file(1, "link/hosts"))


def test_run_passes_stdin_and_env(sb):
    r = run(sb.run(1, ["sh", "-c", 'read -r x; echo "$x-$TB_U"'], b"geheim\n", {"TB_U": "u"}, 10))
    assert r.output.strip() == "geheim-u" and r.exit_code == 0


def test_shared_read_refuses_project_secrets(sb):
    """What people see in the app (Bestanden, Documenten, images) never contains /workspace/.secrets,
    also not through a symlink a bot made; bots themselves still read it."""
    run(sb.write_file(1, ".secrets/api.env", b"KEY=geheim"))
    assert run(sb.read_file(1, ".secrets/api.env")) == b"KEY=geheim"
    with pytest.raises(FileNotFoundError):
        run(sb.read_file(1, ".secrets/api.env", shared=True))
    run(sb.exec_in_session(1, 7, "ln -sf .secrets/api.env plaatje.png && ln -sfn .secrets geheim", {}, 10))
    for path in ["plaatje.png", "geheim/api.env"]:
        with pytest.raises(FileNotFoundError):
            run(sb.read_file(1, path, shared=True))
    run(sb.write_file(1, "uploads/b.txt", b"open"))
    assert run(sb.read_file(1, "uploads/b.txt", shared=True)) == b"open"
