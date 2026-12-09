import os
import tempfile

# Settings are read at import time, so the test environment is set before any app module loads.
_BASE = tempfile.mkdtemp(prefix="tb-tests-")
os.environ.update({
    "TB_DATA_DIR": _BASE,
    "TB_DEV_LOGIN": "1",
    "TB_SANDBOX": "local",
    "TB_SECRET_TEAMBOTS_SECRET_KEY": "test-secret-key",
    "TB_SECRET_TEAMBOTS_ADMINS": "admin@ict.nl",
    "TB_SECRET_TEAMBOTS_ENTRA_CLIENT_SECRET": "test-client-secret",
    "TB_TENANT_ID": "tenant-test",
    "TB_CLIENT_ID": "client-test",
    "TB_PUBLIC_URL": "http://testserver",
    "TB_MODELS": "gpt-4o",
    "TB_SECRET_TEAMBOTS_MCP_KEY_PEPPER": "test-pepper-test-pepper-test-pepper-0123",
    "TB_APPROVALS": "1",  # the approval tests need the cards; the default (off) is tested with monkeypatch
})

import pytest  # noqa: E402

from app import config, db  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    db.configure(f"sqlite:///{tmp_path}/teambots.db")
    db.init_db()
    from app import auth
    auth._token_cache.clear()  # user ids repeat across fresh databases
    auth._redeemed.clear()
    from app import admins
    admins._loaded_at = None  # re-read the admin list from the env per test
    from app import agent
    agent._scheduled.clear()  # turn ids repeat across fresh databases
    agent._cancelled.clear()
    agent._bot_locks.clear()  # bot ids repeat too, and a lock stays bound to the previous test's event loop
    from app import coding
    coding.reset_slots()
    from app.mcp import server as mcp_server
    mcp_server.limiter.clear()
    yield


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from app.main import create_app
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def login():
    """login(email, name) -> a TestClient signed in through the dev login."""
    from fastapi.testclient import TestClient
    from app.main import create_app
    app = create_app()
    clients = []

    def _login(email: str, name: str = "") -> TestClient:
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        r = c.post("/auth/dev-login", json={"email": email, "name": name or email.split("@")[0]})
        assert r.status_code == 200, r.text
        return c

    yield _login
    for c in clients:
        c.__exit__(None, None, None)
