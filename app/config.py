"""Runtime configuration, read from TB_* environment variables."""
import os


def _flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default) == "1"


DATA_DIR = os.environ.get("TB_DATA_DIR", "./data")
os.makedirs(DATA_DIR, exist_ok=True)
DB_URL = os.environ.get("TB_DB_URL", f"sqlite:///{DATA_DIR}/teambots.db")
# Browser-facing base URL; builds the Entra redirect URI (`{PUBLIC_URL}/auth/callback`).
PUBLIC_URL = os.environ.get("TB_PUBLIC_URL", "http://localhost:8080").rstrip("/")
TENANT_ID = os.environ.get("TB_TENANT_ID", "")
CLIENT_ID = os.environ.get("TB_CLIENT_ID", "")
KEYVAULT_URL = os.environ.get("TB_KEYVAULT_URL", "")
FOUNDRY_ENDPOINT = os.environ.get("TB_FOUNDRY_ENDPOINT", "https://tandi-openai.cognitiveservices.azure.com/")
FOUNDRY_RESOURCE_ID = os.environ.get("TB_FOUNDRY_RESOURCE_ID", "")
# "local" runs project computers as plain subprocesses (development and tests only); "docker" goes through sandboxd.
SANDBOX_BACKEND = os.environ.get("TB_SANDBOX", "local")
SANDBOXD_SOCKET = os.environ.get("TB_SANDBOXD_SOCKET", "")
IDLE_MINUTES = int(os.environ.get("TB_IDLE_MINUTES", "120"))
MAX_UPLOAD_MB = int(os.environ.get("TB_MAX_UPLOAD_MB", "25"))
MAX_STEPS = int(os.environ.get("TB_MAX_STEPS", "40"))
DEVOPS_ORG = os.environ.get("TB_DEVOPS_ORG", "ictnv")
TIMEZONE = os.environ.get("TB_TIMEZONE", "Europe/Amsterdam")
# Password-less login by email for tests and local development. Never set this on a server.
DEV_LOGIN = _flag("TB_DEV_LOGIN")
