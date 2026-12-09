#!/usr/bin/env python3
"""SSH/Compose adapter for release-fleet.py; operator credentials and registry access must already exist."""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from urllib.parse import urlsplit

import yaml


REMOTE = r'''
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

deadline = time.monotonic() + config["remote_timeout"]

def command(args, label, timeout=120):
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("remote deployment deadline reached")
        return subprocess.run(args, cwd=base.parent, check=True, capture_output=True,
                              text=True, timeout=min(timeout, remaining)).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError(label + " failed") from None

base = Path(config["compose_path"])
service = config["service"]
try:
    if not base.is_file():
        raise RuntimeError("compose file does not exist")
    with (base.parent / ".fleet-release.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original = ["docker", "compose", "-f", str(base)]
        if service not in command(original + ["config", "--services"], "compose preflight").splitlines():
            raise RuntimeError("requested compose service does not exist")
        override = base.parent / (".fleet-" + service + ".override.json")
        pending = override.with_suffix(".json.new")
        document = {"services": {service: {"image": config["image"], "environment": {
            "TB_VERSION": config["image"].split("@", 1)[1],
            "TEAMBOTS_INSTANCE": config["org"], "TB_INSTANCE_ID": config["instance_id"]}}}}
        created = False
        try:
            fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            created = True
            with os.fdopen(fd, "w") as stream:
                json.dump(document, stream)
            pending.replace(override)
        finally:
            if created and pending.exists():
                pending.unlink()
        compose = original + ["-f", str(override)]
        merged = json.loads(command(compose + ["config", "--format", "json"], "override validation"))
        if merged["services"][service]["image"] != config["image"]:
            raise RuntimeError("compose did not preserve the requested image digest")
        command(compose + ["pull", "--quiet", service], "image pull")
        command(compose + ["up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", service],
                "compose start", timeout=150)
        container = command(compose + ["ps", "-q", service], "container lookup").splitlines()
        if len(container) != 1:
            raise RuntimeError("expected exactly one running app container")
        image = command(["docker", "inspect", "--format", "{{.Config.Image}}", container[0]],
                        "running image verification")
        if image != config["image"]:
            raise RuntimeError("running container image differs from requested digest")
        for attempt in range(3):
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("remote deployment deadline reached")
                with urllib.request.urlopen(config["url"] + "/healthz", timeout=min(10, remaining)) as response:
                    if response.status != 200:
                        raise RuntimeError("health endpoint did not return HTTP 200")
                break
            except Exception:
                if attempt == 2:
                    raise RuntimeError("HTTPS health check failed") from None
                time.sleep(2)
    print("fleet target ready: " + config["org"], flush=True)
except Exception as error:
    # Never print docker compose config, env files, command output or HTTP response bodies.
    print("fleet adapter: " + (str(error) if isinstance(error, RuntimeError) else
                              "remote deployment failed"), file=sys.stderr)
    sys.exit(1)
'''


class _TargetsLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in seen:
                raise ValueError("targets YAML requires unique text mapping keys")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def load_target(path, org):
    try:
        if path.stat().st_size > 1024 * 1024:
            raise ValueError("targets manifest exceeds 1 MiB")
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_TargetsLoader)
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError("cannot read targets manifest") from None
    if not isinstance(raw, dict) or set(raw) != {"targets"} or not isinstance(raw["targets"], dict):
        raise ValueError("targets manifest requires only a targets mapping")
    if org not in raw["targets"]:
        raise ValueError("requested organisation is missing from targets")
    for slug, target in raw["targets"].items():
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", slug):
            raise ValueError("invalid target organisation slug")
        validate_target(target)
    return validate_target(raw["targets"][org])


def validate_target(target):
    if not isinstance(target, dict) or set(target) - {"ssh_host", "port", "compose_path", "service"}:
        raise ValueError("target missing or contains unknown fields")
    host = target.get("ssh_host")
    if (not isinstance(host, str) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.@:-]{0,253}", host)
            or host.count("@") > 1):
        raise ValueError("ssh_host must be an SSH config alias or hostname, optionally user@host")
    port = target.get("port", 22)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("SSH port must be an integer between 1 and 65535")
    path = target.get("compose_path")
    if (not isinstance(path, str) or not re.fullmatch(r"/[a-zA-Z0-9_./-]+", path)
            or ".." in PurePosixPath(path).parts or path.endswith("/")):
        raise ValueError("compose_path must be an absolute file path without traversal or shell characters")
    service = target.get("service", "app")
    if not isinstance(service, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", service):
        raise ValueError("invalid compose service")
    return {"ssh_host": host, "port": port, "compose_path": path, "service": service}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("org", "url", "instance-id", "type", "image", "fleet"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--targets", type=Path, default=os.environ.get("TB_FLEET_TARGETS"),
                        help="Separate operator manifest (or TB_FLEET_TARGETS)")
    parser.add_argument("--timeout", type=int, default=540, help="Total SSH command timeout, seconds (1..1800)")
    args = parser.parse_args(argv)
    try:
        if not args.targets:
            raise ValueError("--targets or TB_FLEET_TARGETS is required")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", args.org):
            raise ValueError("invalid organisation slug")
        if args.type not in ("organisatie", "private", "gateway"):
            raise ValueError("invalid target type")
        parts = urlsplit(args.url)
        if (parts.scheme != "https" or not parts.hostname or parts.path not in ("", "/")
                or parts.username is not None or parts.password is not None or parts.query or parts.fragment
                or any(c.isspace() for c in args.url) or "\\" in args.url):
            raise ValueError("url must be an HTTPS origin")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]*@sha256:[a-f0-9]{64}", args.image):
            raise ValueError("image must be an immutable repository@sha256 digest")
        if not args.instance_id.strip() or any(ord(c) < 32 for c in args.instance_id):
            raise ValueError("invalid instance ID")
        if not 1 <= args.timeout <= 1800:
            raise ValueError("timeout must be between 1 and 1800 seconds")
        target = load_target(args.targets, args.org)
        config = {**target, "org": args.org, "url": args.url.rstrip("/"),
                  "image": args.image, "instance_id": args.instance_id,
                  "remote_timeout": max(1, args.timeout - 20)}
        script = "import json\nconfig = json.loads(" + repr(json.dumps(config)) + ")\n" + REMOTE
        command = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                   "-o", "StrictHostKeyChecking=yes"]
        key_file = os.environ.get("TB_FLEET_SSH_KEY_FILE")
        known_hosts = os.environ.get("TB_FLEET_KNOWN_HOSTS_FILE")
        if key_file:
            command += ["-i", str(Path(key_file).resolve()), "-o", "IdentitiesOnly=yes"]
        if known_hosts:
            command += ["-o", "UserKnownHostsFile=" + str(Path(known_hosts).resolve())]
        command += ["-p", str(target["port"]), "--", target["ssh_host"], "python3 -"]
        subprocess.run(command, input=script, text=True, check=True, timeout=args.timeout)
    except (ValueError, OSError, subprocess.SubprocessError):
        print("deploy-fleet-instance: validation or SSH deployment failed; verify target configuration and adapter logs",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
