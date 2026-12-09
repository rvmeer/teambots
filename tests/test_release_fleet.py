"""Fleet validation is offline; execution hands one pinned image to a bounded external adapter."""
import copy
import importlib.util
import json
from pathlib import Path
import time

import pytest
import yaml

_adapter_spec = importlib.util.spec_from_file_location(
    "deploy_fleet_instance", Path(__file__).resolve().parents[1] / "scripts" / "deploy-fleet-instance.py")
adapter = importlib.util.module_from_spec(_adapter_spec)
_adapter_spec.loader.exec_module(adapter)

_spec = importlib.util.spec_from_file_location(
    "release_fleet", Path(__file__).resolve().parents[1] / "scripts" / "release-fleet.py")
release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release)

IMAGE = "registry.example/teambots-app@sha256:" + "a" * 64


def instance(org="alpha"):
    return {"org": org, "url": f"https://{org}.example", "instance_id": f"audience-{org}",
            "type": "organisatie", "owner": "operator@example.org",
            "idp": {"issuer": "https://idp.example/tenant", "type": "oidc",
                    "client_id": "app-id", "client_secret": "alpha-oidc-secret"}}


def fleet_file(tmp_path, rows):
    path = tmp_path / "fleet.yaml"
    path.write_text(yaml.safe_dump({"instances": rows}), encoding="utf-8")
    return path


@pytest.mark.parametrize("change", [
    {"url": "http://alpha.example"},
    {"url": "https://user:password@alpha.example"},
    {"url": "https://alpha.example?token=secret"},
    {"url": "https://alpha.example/prefix"},
    {"url": "https://alpha .example"},
    {"org": "../alpha"},
    {"org": "1alpha"},
    {"org": "a" * 41},
    {"type": "organisation"},
    {"owner": ""},
    {"instance_id": "bad\nid"},
    {"idp": {"issuer": "https://idp.example", "type": "oidc", "client_id": "id",
             "client_secret": "https://vault.example/secrets/raw"}},
])
def test_invalid_config_never_runs_hook(tmp_path, change, monkeypatch):
    row = {**instance(), **change}
    path = fleet_file(tmp_path, [row])
    monkeypatch.setattr(release.subprocess, "Popen", lambda *a, **k: pytest.fail("hook executed"))
    assert release.main([str(path), "--image", IMAGE, "--execute", "--hook", "/bin/true"]) == 1


@pytest.mark.parametrize("key", ["org", "url", "instance_id"])
def test_duplicate_target_rejected(tmp_path, key):
    first, second = instance(), instance("beta")
    second[key] = first[key]
    with pytest.raises(release.ConfigError, match=f"duplicate {key}"):
        release.load_targets(fleet_file(tmp_path, [first, second]))


def test_duplicate_yaml_keys_rejected(tmp_path):
    path = tmp_path / "fleet.yaml"
    path.write_text("instances: []\ninstances: []\n")
    with pytest.raises(release.ConfigError, match="unique text mapping keys"):
        release.load_targets(path)


def test_optional_types_match_gateway_defaults(tmp_path):
    row = instance()
    del row["type"]
    del row["idp"]["type"]
    targets = release.load_targets(fleet_file(tmp_path, [row]))
    assert targets[0]["type"] == "organisatie"


def test_consumer_fleet_entry_matches_runtime_registry(tmp_path, monkeypatch):
    from app import fleet, oidc
    row = instance()
    row["idp"].update(type="microsoft-consumer", issuer=oidc.MS_CONSUMER)
    path = fleet_file(tmp_path, [row])
    monkeypatch.setenv("TB_FLEET_FILE", str(path))
    assert fleet.load()[0].idp.provider("Private").type == "microsoft-consumer"
    assert release.load_targets(path)[0]["org"] == row["org"]
    row["idp"]["issuer"] = "https://login.microsoftonline.com/common/v2.0"
    with pytest.raises(release.ConfigError, match="fixed consumer issuer"):
        release.load_targets(fleet_file(tmp_path, [row]))


@pytest.mark.parametrize("issuer,valid", [
    ("https://github.com", True),
    ("https://github.com/", False),
    ("https://not-github.example", False),
])
def test_github_fleet_provider_issuer(tmp_path, issuer, valid):
    row = instance()
    row["type"] = "private"
    row["idp"]["type"] = "github"
    row["idp"]["issuer"] = issuer
    path = fleet_file(tmp_path, [row])
    if valid:
        assert release.load_targets(path)[0]["type"] == "private"
    else:
        with pytest.raises(release.ConfigError, match="GitHub requires exactly"):
            release.load_targets(path)


@pytest.mark.parametrize("section", ["root", "instance", "idp"])
def test_unknown_fields_rejected_like_gateway_schema(tmp_path, section):
    row = instance()
    data = {"instances": [row]}
    if section == "root":
        data["deployments"] = {}
    elif section == "instance":
        row["ssh_host"] = "server.example"
    else:
        row["idp"]["label"] = "Not part of fleet Idp schema"
    path = tmp_path / "fleet.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(release.ConfigError):
        release.load_targets(path)


def test_preflight_validates_entire_fleet_before_execution(tmp_path, monkeypatch):
    row = copy.deepcopy(instance("beta"))
    del row["idp"]["client_id"]
    path = fleet_file(tmp_path, [instance(), row])
    monkeypatch.setattr(release, "run_hook", lambda *a: pytest.fail("partial release"))
    assert release.main([str(path), "--image", IMAGE, "--execute", "--hook", "/bin/true"]) == 1


def test_same_immutable_revision_and_gateway_last(tmp_path, monkeypatch):
    path = fleet_file(tmp_path, [instance(), instance("beta")])
    calls = []
    monkeypatch.setattr(release, "run_hook", lambda *a: calls.append(a))
    args = [str(path), "--image", IMAGE, "--gateway-url", "https://gateway.example",
            "--gateway-instance-id", "audience-gateway"]
    assert release.main(args) == 0
    assert calls == []  # dry-run is the default
    assert release.main(args + ["--execute", "--hook", "/bin/true"]) == 0
    assert [c[1]["org"] for c in calls] == ["alpha", "beta", "gateway"]
    assert {c[2] for c in calls} == {IMAGE}
    assert all(c[3] == path.resolve() for c in calls)
    assert release.main([str(path), "--image", "registry.example/app:latest"]) == 1


def test_hook_failure_stops_release(tmp_path, monkeypatch):
    path = fleet_file(tmp_path, [instance(), instance("beta")])
    calls = []

    def fail(*args):
        calls.append(args[1]["org"])
        raise release.ConfigError("adapter failed")

    monkeypatch.setattr(release, "run_hook", fail)
    assert release.main([str(path), "--image", IMAGE, "--execute", "--hook", "/bin/true"]) == 1
    assert calls == ["alpha"]


def test_hook_argv_and_timeout(tmp_path):
    # A real child ensures the timeout does not leave a release waiting indefinitely.
    hook = tmp_path / "hook.sh"
    hook.write_text("#!/bin/sh\nexec sleep 30\n")
    hook.chmod(0o700)
    started = time.monotonic()
    with pytest.raises(release.ConfigError, match="timed out"):
        release.run_hook(hook, {**instance(), "owner": None}, IMAGE, tmp_path / "fleet.yaml", 0.1)
    assert time.monotonic() - started < 7


def test_hook_receives_digest_without_shell_interpolation(tmp_path):
    hook = tmp_path / "hook.py"
    output = tmp_path / "args.json"
    import sys
    hook.write_text(f"#!{sys.executable}\nimport json,sys\n"
                    f"open({str(output)!r}, 'w').write(json.dumps(sys.argv[1:]))\n")
    hook.chmod(0o700)
    target = instance()
    target["instance_id"] = "audience;not-a-command"
    release.run_hook(hook, target, IMAGE, tmp_path / "fleet.yaml", 5)
    args = json.loads(output.read_text())
    assert args[args.index("--instance-id") + 1] == "audience;not-a-command"
    assert args[args.index("--image") + 1] == IMAGE


def target_manifest(tmp_path, **changes):
    path = tmp_path / "targets.yaml"
    target = {"ssh_host": "deploy@alpha.example", "port": 2222,
              "compose_path": "/opt/teambots/docker-compose.yml", "service": "app"}
    path.write_text(yaml.safe_dump({"targets": {"alpha": {**target, **changes}}}))
    return path


def adapter_args(tmp_path, target_path):
    return ["--org", "alpha", "--url", "https://alpha.example", "--instance-id", "audience-alpha",
            "--type", "organisatie", "--image", IMAGE, "--fleet", str(tmp_path / "fleet.yaml"),
            "--targets", str(target_path)]


def test_adapter_uses_explicit_ssh_argv_and_fixed_remote_command(tmp_path, monkeypatch):
    from types import SimpleNamespace
    calls = []
    monkeypatch.delenv("TB_FLEET_SSH_KEY_FILE", raising=False)
    monkeypatch.delenv("TB_FLEET_KNOWN_HOSTS_FILE", raising=False)

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(adapter.subprocess, "run", run)
    assert adapter.main(adapter_args(tmp_path, target_manifest(tmp_path))) == 0
    command, kwargs = calls[0]
    assert command == ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                       "-o", "StrictHostKeyChecking=yes", "-p", "2222", "--",
                       "deploy@alpha.example", "python3 -"]
    assert kwargs["timeout"] == 540 and kwargs["check"] is True
    assert not kwargs.get("shell")
    assert IMAGE in kwargs["input"]
    compile(kwargs["input"], "<remote-fleet-adapter>", "exec")


def test_adapter_pipeline_secure_file_environment(tmp_path, monkeypatch):
    from types import SimpleNamespace
    target_path = target_manifest(tmp_path)
    key, hosts = tmp_path / "key", tmp_path / "known_hosts"
    monkeypatch.setenv("TB_FLEET_TARGETS", str(target_path))
    monkeypatch.setenv("TB_FLEET_SSH_KEY_FILE", str(key))
    monkeypatch.setenv("TB_FLEET_KNOWN_HOSTS_FILE", str(hosts))
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(adapter.subprocess, "run", run)
    assert adapter.main(adapter_args(tmp_path, target_path)[:-2]) == 0
    assert calls[0][calls[0].index("-i") + 1] == str(key)
    assert "UserKnownHostsFile=" + str(hosts) in calls[0]
    assert "IdentitiesOnly=yes" in calls[0]


@pytest.mark.parametrize("changes", [
    {"ssh_host": "-oProxyCommand=bad"},
    {"ssh_host": "host;touch marker"},
    {"compose_path": "/opt/$(touch marker)/compose.yml"},
    {"compose_path": "/opt/../compose.yml"},
    {"service": "app;bad"},
    {"port": True},
    {"port": 70000},
    {"unexpected": "field"},
])
def test_adapter_rejects_unsafe_targets_before_ssh(tmp_path, monkeypatch, changes):
    monkeypatch.setattr(adapter.subprocess, "run", lambda *a, **k: pytest.fail("SSH executed"))
    assert adapter.main(adapter_args(tmp_path, target_manifest(tmp_path, **changes))) == 1


def test_adapter_ssh_timeout_is_failure(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise adapter.subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(adapter.subprocess, "run", fail)
    assert adapter.main(adapter_args(tmp_path, target_manifest(tmp_path))) == 1


@pytest.mark.parametrize("failure", [None, "missing-service", "pull"])
def test_remote_compose_pin_and_failure_handling(tmp_path, monkeypatch, failure, capsys):
    from types import SimpleNamespace
    import urllib.request
    base = tmp_path / "compose.yaml"
    base.write_text("services: {}\n")
    calls = []
    config = {"compose_path": str(base), "service": "web-app", "image": IMAGE,
              "org": "alpha", "instance_id": "audience-alpha", "url": "https://alpha.example",
              "remote_timeout": 60}

    def run(command, **kwargs):
        calls.append(command)
        assert kwargs["timeout"] <= 60
        assert not kwargs.get("shell")
        if command[-2:] == ["config", "--services"]:
            return SimpleNamespace(stdout="other-app" if failure == "missing-service" else "web-app\nsandboxd")
        if command[-3:] == ["config", "--format", "json"]:
            return SimpleNamespace(stdout=json.dumps({"services": {"web-app": {"image": IMAGE}}}))
        if "pull" in command and failure == "pull":
            raise adapter.subprocess.CalledProcessError(1, command, stderr="DO NOT PRINT SECRET")
        if "ps" in command:
            return SimpleNamespace(stdout="container-1")
        if command[:2] == ["docker", "inspect"]:
            return SimpleNamespace(stdout=IMAGE)
        return SimpleNamespace(stdout="")

    class Healthy:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(adapter.subprocess, "run", run)
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Healthy())
    if failure:
        with pytest.raises(SystemExit) as error:
            exec(compile(adapter.REMOTE, "<remote-fleet-adapter>", "exec"), {"config": config})
        assert error.value.code == 1
        assert not any("up" in cmd for cmd in calls)
    else:
        exec(compile(adapter.REMOTE, "<remote-fleet-adapter>", "exec"), {"config": config})
        pull = next(cmd for cmd in calls if "pull" in cmd)
        up = next(cmd for cmd in calls if "up" in cmd)
        assert pull[-3:] == ["pull", "--quiet", "web-app"]
        assert up[-7:] == ["up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", "web-app"]
        assert "-f" in up and str(base) in up
    override = tmp_path / ".fleet-web-app.override.json"
    if failure == "missing-service":
        assert not override.exists()
    else:
        document = json.loads(override.read_text())
        assert document["services"]["web-app"]["image"] == IMAGE
        assert document["services"]["web-app"]["environment"]["TEAMBOTS_INSTANCE"] == "alpha"
    assert "DO NOT PRINT SECRET" not in str(capsys.readouterr())


def test_provided_adapter_contract_stops_on_first_subprocess_failure(tmp_path, monkeypatch):
    path = fleet_file(tmp_path, [instance(), instance("beta")])
    hook = Path(__file__).resolve().parents[1] / "scripts" / "deploy-fleet-instance.py"
    commands = []

    class Failed:
        def wait(self, timeout):
            assert timeout == 600
            return 1

    def popen(command, **kwargs):
        commands.append(command)
        assert kwargs == {"start_new_session": True}
        return Failed()

    monkeypatch.setattr(release.subprocess, "Popen", popen)
    assert release.main([str(path), "--image", IMAGE, "--execute", "--hook", str(hook)]) == 1
    assert len(commands) == 1
    assert commands[0] == [str(hook), "--org", "alpha", "--url", "https://alpha.example",
                           "--instance-id", "audience-alpha", "--type", "organisatie",
                           "--image", IMAGE, "--fleet", str(path.resolve())]
