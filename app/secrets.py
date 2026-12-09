"""Secrets from Key Vault (managed identity), with an env override for tests and local runs.

`teambots-admins` is read as TB_SECRET_TEAMBOTS_ADMINS when that variable is set.
"""
import base64
import hashlib
import os
from functools import lru_cache

from cryptography.fernet import Fernet

from . import config


def _env_name(name: str) -> str:
    return "TB_SECRET_" + name.upper().replace("-", "_")


@lru_cache(maxsize=1)
def _client():
    from azure.identity import DefaultAzureCredential
    from azure.keyvault.secrets import SecretClient
    return SecretClient(vault_url=config.KEYVAULT_URL, credential=DefaultAzureCredential())


def get_secret(name: str) -> str:
    env = os.environ.get(_env_name(name))
    if env is not None:
        return env
    if not config.KEYVAULT_URL:
        raise RuntimeError(f"secret {name} not set: no TB_KEYVAULT_URL and no {_env_name(name)}")
    return _client().get_secret(name).value or ""


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    key = get_secret("teambots-secret-key")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode() if value else ""


def decrypt(value: str) -> str:
    return _fernet().decrypt(value.encode()).decode() if value else ""
