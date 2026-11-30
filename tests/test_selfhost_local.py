"""deploy/selfhost local profile (compose.local.yml + local.sh): static checks, Docker is not needed here.

The real smoke test is `sh deploy/selfhost/local.sh up` on a machine with Docker: it builds, starts and checks
/healthz, the page and a development login through caddy."""
import subprocess
from pathlib import Path

SELFHOST = Path(__file__).resolve().parent.parent / "deploy" / "selfhost"


def test_local_script_is_valid_sh():
    subprocess.run(["sh", "-n", str(SELFHOST / "local.sh")], check=True)


def test_local_env_has_what_compose_needs():
    env = dict(line.split("=", 1) for line in (SELFHOST / "local.env").read_text().splitlines()
               if line and not line.startswith("#"))
    assert env["TB_CADDY_ADDRESS"] == ":80"  # plain HTTP, no certificate
    assert env["TB_PUBLIC_URL"] == f"http://localhost:{env['TB_LOCAL_PORT']}"
    assert env["TB_DATA_PATH"].strip("./") + "/" in (SELFHOST / ".gitignore").read_text()


def test_local_overlay_mounts_existing_mock_and_stays_on_localhost():
    overlay = (SELFHOST / "compose.local.yml").read_text()
    mount = next(line.split("- ", 1)[1].split(":")[0] for line in overlay.splitlines() if "mock_llm.py:" in line)
    assert (SELFHOST / mount).resolve().is_file()
    assert '"127.0.0.1:${TB_LOCAL_PORT:-8080}:80"' in overlay
    assert "compose.https.yml" not in (SELFHOST / "local.sh").read_text()
