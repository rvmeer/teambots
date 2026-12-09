#!/usr/bin/env python3
"""Validate fleet.yaml and optionally call an operator-provided deploy hook with one image digest."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from urllib.parse import urlsplit

import yaml


class ConfigError(ValueError):
    pass


class _FleetLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in seen:
                raise ConfigError("fleet YAML requires unique text mapping keys")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def text(value, field):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise ConfigError(f"{field}: expected non-empty text without control characters")
    return value


def https_url(value, field):
    value = text(value, field)
    if any(c.isspace() for c in value) or "\\" in value:
        raise ConfigError(f"{field}: invalid HTTPS URL")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ConfigError(f"{field}: invalid HTTPS URL") from None
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment or port == 0):
        raise ConfigError(f"{field}: expected HTTPS URL without credentials, query or fragment")
    return value.rstrip("/")


def load_targets(path):
    try:
        if path.stat().st_size > 1024 * 1024:
            raise ConfigError("fleet.yaml exceeds 1 MiB")
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_FleetLoader)
    except (OSError, yaml.YAMLError, UnicodeError):
        raise ConfigError("cannot read fleet YAML") from None
    if (not isinstance(data, dict) or set(data) != {"instances"}
            or not isinstance(data.get("instances"), list) or not data["instances"]):
        raise ConfigError("fleet requires a non-empty instances list")
    if len(data["instances"]) > 1000:
        raise ConfigError("fleet exceeds 1000 targets")
    targets = []
    seen = {key: set() for key in ("org", "url", "instance_id")}
    for index, row in enumerate(data["instances"]):
        prefix = f"instances[{index}]"
        if not isinstance(row, dict):
            raise ConfigError(f"{prefix}: expected mapping")
        if set(row) - {"org", "url", "instance_id", "type", "owner", "idp"}:
            raise ConfigError(f"{prefix}: unknown fields; keep deployment settings in a separate manifest")
        org = text(row.get("org"), f"{prefix}.org")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", org):
            raise ConfigError(f"{prefix}.org: expected lowercase slug starting with a letter (max 40 characters)")
        target = {"org": org, "url": https_url(row.get("url"), f"{prefix}.url"),
                  "instance_id": text(row.get("instance_id"), f"{prefix}.instance_id")}
        if urlsplit(target["url"]).path not in ("", "/"):
            raise ConfigError(f"{prefix}.url: instance must use a dedicated HTTPS origin")
        if row.get("type", "organisatie") not in ("organisatie", "private"):
            raise ConfigError(f"{prefix}.type: expected organisatie or private")
        text(row.get("owner"), f"{prefix}.owner")
        idp = row.get("idp")
        if not isinstance(idp, dict) or idp.get("type", "oidc") not in ("oidc", "github", "microsoft-consumer"):
            raise ConfigError(f"{prefix}.idp: expected OIDC, GitHub or Microsoft-consumer mapping")
        if set(idp) - {"issuer", "client_id", "client_secret", "type"}:
            raise ConfigError(f"{prefix}.idp: unknown fields")
        https_url(idp.get("issuer"), f"{prefix}.idp.issuer")
        if idp.get("type") == "github" and idp["issuer"] != "https://github.com":
            raise ConfigError(f"{prefix}.idp.issuer: GitHub requires exactly https://github.com")
        if (idp.get("type") == "microsoft-consumer" and
                idp["issuer"] != "https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad/v2.0"):
            raise ConfigError(f"{prefix}.idp.issuer: Microsoft-consumer requires its fixed consumer issuer")
        text(idp.get("client_id"), f"{prefix}.idp.client_id")
        secret = text(idp.get("client_secret"), f"{prefix}.idp.client_secret")
        if not re.fullmatch(r"[a-zA-Z0-9-]{1,127}", secret):
            raise ConfigError(f"{prefix}.idp.client_secret: expected secret reference name, not a value or URI")
        for key in seen:
            if target[key] in seen[key]:
                raise ConfigError(f"{prefix}: duplicate {key}")
            seen[key].add(target[key])
        target["type"] = row.get("type", "organisatie")
        targets.append(target)
    return targets


def run_hook(hook, target, image, fleet, timeout):
    # No shell interpolation and no captured credentials/output persisted by this entrypoint.
    command = [str(hook), "--org", target["org"], "--url", target["url"],
               "--instance-id", target["instance_id"], "--type", target["type"],
               "--image", image, "--fleet", str(fleet)]
    process = subprocess.Popen(command, start_new_session=True)
    try:
        code = process.wait(timeout=timeout)
    except BaseException as exc:
        # Also terminate hook descendants (az/ssh/docker); timeout alone only kills the direct child.
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
        if isinstance(exc, subprocess.TimeoutExpired):
            raise ConfigError(f"deploy hook timed out for {target['org']}") from None
        raise
    if code:
        raise ConfigError(f"deploy hook failed for {target['org']} (exit {code}); release stopped")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fleet", type=Path)
    parser.add_argument("--image", required=True, help="Prebuilt app image, repository@sha256:<64 hex>")
    parser.add_argument("--gateway-url", help="Include the gateway itself in this release")
    parser.add_argument("--gateway-instance-id")
    parser.add_argument("--hook", type=Path, help="Existing executable deploy adapter; never run through a shell")
    parser.add_argument("--execute", action="store_true", help="Without this flag only validate and print targets")
    parser.add_argument("--timeout", type=int, default=600, help="Seconds per target (1..3600); sequential, fail-fast")
    args = parser.parse_args(argv)
    try:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]*@sha256:[a-f0-9]{64}", args.image):
            raise ConfigError("--image must be an immutable repository@sha256 digest")
        if not 1 <= args.timeout <= 3600:
            raise ConfigError("--timeout must be between 1 and 3600 seconds")
        targets = load_targets(args.fleet)
        if bool(args.gateway_url) != bool(args.gateway_instance_id):
            raise ConfigError("--gateway-url and --gateway-instance-id must be supplied together")
        if args.gateway_url:
            gateway_url = https_url(args.gateway_url, "--gateway-url")
            gateway_id = text(args.gateway_instance_id, "--gateway-instance-id")
            if urlsplit(gateway_url).path not in ("", "/"):
                raise ConfigError("--gateway-url must use a dedicated HTTPS origin")
            if any(t["url"] == gateway_url or t["instance_id"] == gateway_id or t["org"] == "gateway"
                   for t in targets):
                raise ConfigError("gateway target must have a unique org, URL and instance_id")
            # Instances first: upgrade the user-facing gateway only after its backends succeeded.
            targets.append({"org": "gateway", "url": gateway_url, "instance_id": gateway_id, "type": "gateway"})
        hook = args.hook.resolve() if args.hook else None
        if args.execute and (not hook or not hook.is_file() or not os.access(hook, os.X_OK)):
            raise ConfigError("--execute requires an executable --hook")
        fleet = args.fleet.resolve()
        for target in targets:
            print(json.dumps({**target, "image": args.image, "execute": args.execute}), flush=True)
            if args.execute:
                run_hook(hook, target, args.image, fleet, args.timeout)
    except (ConfigError, OSError) as exc:
        print(f"release-fleet: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
