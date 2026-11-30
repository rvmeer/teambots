"""Compute targets: where a project's computer runs (project property `compute_target`).

`local` is the sandboxd configured as before (TB_SANDBOXD_SOCKET, or TB_SANDBOXD_URL). More hosts come from the
secret `teambots-compute-targets` (Key Vault; TB_SECRET_TEAMBOTS_COMPUTE_TARGETS locally), a JSON object:

    {"azure-sbx": {"label": "Azure sandbox-VM", "provider": "azure",
                   "url": "https://10.60.1.5:8443", "token": "...", "ca": "/etc/teambots/tls/ca.crt",
                   "bridge_url": "http://10.60.0.4:8091"},
     "hetzner-1": {"label": "Hetzner (EU)", "provider": "hetzner",
                   "url": "https://10.99.0.2:8443", "token": "...", "ca": "/etc/teambots/tls/ca.crt",
                   "bridge_url": "http://10.99.0.1:8091"}}

Every host runs the same sandboxd (docker-compose.sandbox-host.yml); the provider is informative here: starting,
stopping or creating the host itself is a later step (HostProvider in the plan). `bridge_url` is how containers on
that host reach the app's bridge for coding bots.

`TargetRouter` is the Sandbox the app uses: each call goes to the sandboxd of the project's target.
"""
import json
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache

from .. import config

log = logging.getLogger(__name__)

LOCAL = "local"
SECRET = "teambots-compute-targets"
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


@dataclass(frozen=True)
class Target:
    name: str
    label: str
    provider: str = "local"
    url: str = ""
    token: str = field(default="", repr=False)
    ca: str = ""
    bridge_url: str = ""


def _parse(raw: str) -> dict[str, Target]:
    out: dict[str, Target] = {}
    for name, t in (json.loads(raw) if raw.strip() else {}).items():
        if name == LOCAL or not _NAME.match(name) or not isinstance(t, dict) or not t.get("url"):
            log.warning("compute target %r skipped: invalid name or no url", name)
            continue
        out[name] = Target(name=name, label=str(t.get("label") or name), provider=str(t.get("provider") or "other"),
                           url=str(t["url"]).rstrip("/"), token=str(t.get("token") or ""), ca=str(t.get("ca") or ""),
                           bridge_url=str(t.get("bridge_url") or "").rstrip("/"))
    return out


@lru_cache(maxsize=1)
def targets() -> dict[str, Target]:
    """All targets, `local` first. An unreadable or missing secret leaves only `local`."""
    found = {LOCAL: Target(name=LOCAL, label="Standaard (deze omgeving)")}
    if config.SANDBOX_BACKEND != "docker":
        return found
    try:
        from ..secrets import get_secret
        raw = get_secret(SECRET)
    except Exception:
        raw = ""  # not configured: only the default host
    try:
        found |= _parse(raw)
    except (ValueError, TypeError):
        log.exception("secret %s is not valid JSON; only the default host is used", SECRET)
    return found


def choices() -> list[dict]:
    """For the admin screen: name, label and provider, never the url or token."""
    return [{"name": t.name, "label": t.label, "provider": t.provider} for t in targets().values()]


def bridge_url(target: str, default: str) -> str:
    t = targets().get(target)
    return (t.bridge_url if t and t.bridge_url else default)


class TargetRouter:
    """Sandbox that forwards each call to the backend of the project's compute target. Every Sandbox method takes
    the project id first; the target of a project comes from the database and is cached (set by `assign`)."""

    def __init__(self, default, make=None):
        self.default = default
        self._make = make or _make_backend
        self._backends: dict[str, object] = {LOCAL: default}
        self._of: dict[int, str] = {}

    def assign(self, project_id: int, target: str) -> None:
        self._of[int(project_id)] = target

    def target_of(self, project_id: int) -> str:
        pid = int(project_id)
        if pid not in self._of:
            self._of[pid] = _target_from_db(pid)
        return self._of[pid]

    def backend(self, target: str):
        if target not in self._backends:
            t = targets().get(target)
            if t is None:
                raise RuntimeError(f"rekenomgeving {target!r} is niet (meer) ingesteld")
            self._backends[target] = self._make(t)
        return self._backends[target]

    def for_project(self, project_id: int):
        return self.backend(self.target_of(project_id))

    def __getattr__(self, name: str):
        attr = getattr(self.default, name)  # AttributeError for what the backends don't offer (e.g. workspace)
        if not callable(attr):
            return attr

        def call(project_id, *args, **kwargs):
            return getattr(self.for_project(project_id), name)(project_id, *args, **kwargs)
        return call


def _make_backend(t: Target):
    from .docker import DockerSandbox
    return DockerSandbox(url=t.url, token=t.token, ca=t.ca)


def _target_from_db(project_id: int) -> str:
    from sqlmodel import Session
    from .. import db
    with Session(db.get_engine()) as session:
        p = session.get(db.Project, project_id)
    return (p.compute_target if p is not None and p.compute_target else LOCAL)
