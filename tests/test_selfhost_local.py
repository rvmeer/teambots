"""Self-host configuration and installer checks, without a Docker daemon.

The real smoke test is `sh deploy/selfhost/local.sh up` on a machine with Docker: it builds, starts and checks
/healthz, the page and a development login through caddy."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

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


def test_selfhost_enables_copilot_but_allows_an_override():
    compose = (SELFHOST / "docker-compose.yml").read_text()
    app = compose.split("\n  app:\n", 1)[1].split("\n  drawio:\n", 1)[0]
    assert "TB_COPILOT_CLI: ${TB_COPILOT_CLI:-1}" in app
    assert "TB_COPILOT_CLI=1" in (SELFHOST / ".env.example").read_text()


@pytest.fixture
def installer(tmp_path, monkeypatch):
    directory = tmp_path / "selfhost"
    directory.mkdir()
    shutil.copy2(SELFHOST / "install.sh", directory)
    shutil.copy2(SELFHOST / ".env.example", directory)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$DOCKER_CALLS"\n')
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("SKIP_FIREWALL", "1")
    calls = tmp_path / "docker-calls"
    monkeypatch.setenv("DOCKER_CALLS", str(calls))

    def install(login, login_only=False, omit_models=False, repeat=False, fail_start=False):
        settings = {
            "TB_PUBLIC_URL": "https://bots.example.org",
            "TB_SECRET_TEAMBOTS_ADMINS": "owner@example.org",
            "TB_LLM_BASE_URL": "https://models.example.org",
            "TB_LLM_API_KEY": "test-key",
            "TB_MODELS": "test-deployment",
            **login,
        }
        if login_only:
            settings["TB_LOGIN_ONLY"] = "1"
        if login_only or omit_models:
            for key in ("TB_LLM_BASE_URL", "TB_LLM_API_KEY", "TB_MODELS"):
                settings.pop(key)
        (directory / ".env").write_text("".join(f"{key}={value}\n" for key, value in settings.items()))
        if fail_start:
            docker.write_text(docker.read_text() + 'case "$*" in *"up -d"*) exit 1 ;; esac\n')
        (directory / ".env").chmod(0o644)
        result = subprocess.run(["sh", str(directory / "install.sh")], capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            assert (directory / ".env").stat().st_mode & 0o777 == 0o600
        if repeat:
            before = (directory / ".env").read_text()
            result = subprocess.run(["sh", str(directory / "install.sh")], capture_output=True, text=True, timeout=10)
            assert (directory / ".env").read_text() == before
        return result, calls.read_text()

    return install


@pytest.mark.parametrize("login", [
    {"TB_TENANT_ID": "tenant", "TB_CLIENT_ID": "client", "TB_SECRET_TEAMBOTS_ENTRA_CLIENT_SECRET": "test"},
    {"TB_GOOGLE_CLIENT_ID": "client", "TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_SECRET": "test"},
    {"TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_ID": "client", "TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_SECRET": "test"},
    {"TB_GITHUB_LOGIN_CLIENT_ID": "client", "TB_SECRET_TEAMBOTS_GITHUB_LOGIN_CLIENT_SECRET": "test"},
    {"TB_SECRET_TEAMBOTS_GITHUB_LOGIN_CLIENT_ID": "client", "TB_SECRET_TEAMBOTS_GITHUB_LOGIN_CLIENT_SECRET": "test"},
])
def test_installer_accepts_each_complete_login_provider(installer, login):
    result, calls = installer(login)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "compose --parallel 1 build\n" in calls
    assert "compose up -d --remove-orphans --wait --wait-timeout 180\n" in calls


def test_installer_accepts_login_only_without_model_settings(installer):
    result, calls = installer({
        "TB_GOOGLE_CLIENT_ID": "client",
        "TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_SECRET": "test",
    }, login_only=True, repeat=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "compose --parallel 1 build\n" in calls
    assert "compose up -d --remove-orphans --wait --wait-timeout 180\n" in calls


def test_installer_does_not_report_success_when_start_or_health_check_fails(installer):
    result, _ = installer({
        "TB_GOOGLE_CLIENT_ID": "client",
        "TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_SECRET": "test",
    }, fail_start=True)
    assert result.returncode != 0
    assert "Klaar:" not in result.stdout


def test_installer_still_requires_models_outside_login_only(installer):
    result, calls = installer({
        "TB_GOOGLE_CLIENT_ID": "client",
        "TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_SECRET": "test",
    }, omit_models=True)
    assert result.returncode == 2
    assert "TB_LLM_BASE_URL TB_LLM_API_KEY TB_MODELS" in result.stdout
    assert "build" not in calls and "compose up" not in calls


@pytest.mark.parametrize("login", [
    {},
    {"TB_TENANT_ID": "tenant", "TB_CLIENT_ID": "client"},
    {"TB_GOOGLE_CLIENT_ID": "client"},
    {"TB_SECRET_TEAMBOTS_GITHUB_LOGIN_CLIENT_SECRET": "test"},
    {"TB_SECRET_TEAMBOTS_GITHUB_CLIENT_ID": "repo-client", "TB_SECRET_TEAMBOTS_GITHUB_CLIENT_SECRET": "test"},
])
def test_installer_refuses_missing_or_incomplete_login(installer, login):
    result, calls = installer(login)
    assert result.returncode == 2
    assert "login: volledige Entra-, Google- of GitHub-configuratie" in result.stdout
    assert "build" not in calls and "compose up" not in calls
