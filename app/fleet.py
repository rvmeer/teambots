"""Validated, operator-managed instance registry. URLs never come from request input."""
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, field_validator
from typing import Literal

from . import oidc


class Idp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issuer: str
    client_id: str
    client_secret: str
    type: Literal["oidc", "github", "microsoft-consumer"] = "oidc"

    def provider(self, label: str) -> oidc.Provider:
        return oidc.Provider(self.issuer, self.client_id, self.client_secret, label, self.type)


class Instance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    org: str
    url: str
    instance_id: str
    type: Literal["organisatie", "private"] = "organisatie"
    owner: str
    idp: Idp

    @field_validator("instance_id", "owner")
    @classmethod
    def nonempty(cls, value):
        if not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError("instance_id en owner mogen niet leeg zijn of stuurtekens bevatten")
        return value

    @field_validator("org")
    @classmethod
    def org_slug(cls, value):
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", value):
            raise ValueError("org moet een unieke korte slug zijn")
        return value

    @field_validator("url")
    @classmethod
    def base_url(cls, value):
        oidc.https_url(value)
        if urlsplit(value).query or urlsplit(value).path not in ("", "/"):
            raise ValueError("Instance-URL moet een HTTPS-origin zijn")
        return value.rstrip("/")


def load() -> list[Instance]:
    path = os.environ.get("TB_FLEET_FILE")
    if not path:
        raise ValueError("TB_FLEET_FILE ontbreekt in gateway-modus")
    source = Path(path)
    if source.stat().st_size > 1024 * 1024:
        raise ValueError("fleet.yaml mag maximaal 1 MiB groot zijn")
    raw = yaml.load(source.read_text(), Loader=RegistryLoader)
    if not isinstance(raw, dict) or set(raw) != {"instances"} or not isinstance(raw["instances"], list):
        raise ValueError("fleet.yaml vereist een instances-lijst")
    if not 1 <= len(raw["instances"]) <= 1000:
        raise ValueError("fleet.yaml vereist 1 t/m 1000 instances")
    rows = [Instance.model_validate(row) for row in raw["instances"]]
    if any(len({getattr(r, field) for r in rows}) != len(rows) for field in ("org", "instance_id", "url")):
        raise ValueError("org, URL en instance_id moeten uniek zijn")
    for row in rows:
        row.idp.provider(row.org)
        if not row.instance_id:
            raise ValueError("instance_id ontbreekt")
    return rows


class RegistryLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in seen:
                raise ValueError("fleet.yaml vereist unieke tekstsleutels")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)
