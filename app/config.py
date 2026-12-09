"""Runtime configuration, read from TB_* environment variables."""
import os


def _flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default) == "1"


DATA_DIR = os.environ.get("TB_DATA_DIR", "./data")
# Approval cards for tool calls (run_command, write_file, scm writes and pushes). Off by default: every action is
# allowed. Set TB_APPROVALS=1 to bring back the rules in app/tools.py (needs_approval).
APPROVALS = _flag("TB_APPROVALS")
os.makedirs(DATA_DIR, exist_ok=True)
DB_URL = os.environ.get("TB_DB_URL", f"sqlite:///{DATA_DIR}/teambots.db")
# Browser-facing base URL; builds the Entra redirect URI (`{PUBLIC_URL}/auth/callback`).
PUBLIC_URL = os.environ.get("TB_PUBLIC_URL", "http://localhost:8080").rstrip("/")
# Notification links may use the gateway; authentication callbacks always keep the direct PUBLIC_URL.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")


def project_url(project_id: int, chat_id: int | None = None) -> str:
    org = os.environ.get("TEAMBOTS_INSTANCE", "")
    base = PUBLIC_BASE_URL or PUBLIC_URL
    pid = f"{org}:{project_id}" if org and base != PUBLIC_URL else str(project_id)
    return f"{base}/?project={pid}" + (f"&chat={chat_id}" if chat_id is not None else "")

TENANT_ID = os.environ.get("TB_TENANT_ID", "")
CLIENT_ID = os.environ.get("TB_CLIENT_ID", "")
KEYVAULT_URL = os.environ.get("TB_KEYVAULT_URL", "")
FOUNDRY_ENDPOINT = os.environ.get("TB_FOUNDRY_ENDPOINT", "https://tandi-openai.cognitiveservices.azure.com/")
FOUNDRY_RESOURCE_ID = os.environ.get("TB_FOUNDRY_RESOURCE_ID", "")
# "local" runs project computers as plain subprocesses (development and tests only); "docker" goes through sandboxd.
SANDBOX_BACKEND = os.environ.get("TB_SANDBOX", "local")
SANDBOXD_SOCKET = os.environ.get("TB_SANDBOXD_SOCKET", "")
# sandboxd on another host (a separate sandbox VM, or e.g. Hetzner over WireGuard): https://<host>:8443. Set, it
# wins over the socket. The token must match sandboxd's TB_SANDBOXD_TOKEN; SANDBOXD_CA is the CA file that signed
# sandboxd's certificate (empty: the system CAs).
SANDBOXD_URL = os.environ.get("TB_SANDBOXD_URL", "").rstrip("/")
SANDBOXD_TOKEN = os.environ.get("TB_SANDBOXD_TOKEN", "")
SANDBOXD_CA = os.environ.get("TB_SANDBOXD_CA", "")
IDLE_MINUTES = int(os.environ.get("TB_IDLE_MINUTES", "120"))
MAX_UPLOAD_MB = int(os.environ.get("TB_MAX_UPLOAD_MB", "25"))
MAX_STEPS = int(os.environ.get("TB_MAX_STEPS", "40"))
# Days the content of model calls and tool calls (prompts, arguments, output) is kept for tracing (trace.py).
TRACE_DAYS = int(os.environ.get("TB_TRACE_DAYS", "7"))
DEVOPS_ORG = os.environ.get("TB_DEVOPS_ORG", "ictnv")
# Backup of every project's /workspace/knowledge: "<org>/<project>/<repo>" in Azure DevOps, a branch per project
# (knowledge.py, besluit 037). Empty: no sync.
KNOWLEDGE_REPO = os.environ.get("TB_KNOWLEDGE_REPO", "").strip()
TIMEZONE = os.environ.get("TB_TIMEZONE", "Europe/Amsterdam")
# Planned tasks (schedules.py): at least this many minutes between two runs, and at most this many active per project.
SCHEDULE_MIN_MINUTES = int(os.environ.get("TB_SCHEDULE_MIN_MINUTES", "15"))
SCHEDULE_MAX_PER_PROJECT = int(os.environ.get("TB_SCHEDULE_MAX_PER_PROJECT", "20"))
# Password-less login by email for tests and local development. Never set this on a server.
DEV_LOGIN = _flag("TB_DEV_LOGIN")
LOGIN_ONLY = _flag("TB_LOGIN_ONLY")
# Swagger UI for the read-only API at /api/v1/docs (api/discovery.py), off unless set to "1". It shows only
# /api/v1, never the app's other routes; the spec at /api/v1/openapi.json is always there for agents.
ENABLE_DOCS = _flag("TB_ENABLE_DOCS")
# Automatic @mention (app/router.py): a Microsoft-Decision deployment in the same Foundry resource guesses who a
# message without @ is meant for. Empty: the feature is off everywhere.
ROUTER_MODEL = os.environ.get("TB_ROUTER_MODEL", "")
ROUTER_THRESHOLD_HUMAN = float(os.environ.get("TB_ROUTER_THRESHOLD_HUMAN", "0.75"))
ROUTER_THRESHOLD_BOT = float(os.environ.get("TB_ROUTER_THRESHOLD_BOT", "0.85"))  # a bot starts work at once
ROUTER_MARGIN = float(os.environ.get("TB_ROUTER_MARGIN", "0.2"))  # lead of the top choice over number two
ROUTER_TIMEOUT = float(os.environ.get("TB_ROUTER_TIMEOUT", "3"))  # seconds; on timeout the message goes as is
# Project computer from a repo's devcontainer.json (app/devcontainer.py, decision 034): images are built with ACR
# Tasks in this registry (resource id and login server, set by deploy.sh). Empty: the setting is not offered.
ACR_ID = os.environ.get("TB_ACR_ID", "")
ACR_SERVER = os.environ.get("TB_ACR_SERVER", "")
# Registries the app may fetch devcontainer features from (OCI); other features make the build fail.
DEVCONTAINER_FEATURE_REGISTRIES = [h.strip() for h in os.environ.get(
    "TB_DEVCONTAINER_FEATURE_REGISTRIES", "ghcr.io,mcr.microsoft.com").split(",") if h.strip()]
