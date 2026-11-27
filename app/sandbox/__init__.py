"""The project computer; see base.py."""
from functools import lru_cache

from .. import config
from .base import ExecResult, FileEntry, Sandbox, clean_path  # noqa: F401


@lru_cache(maxsize=1)
def get_sandbox() -> Sandbox:
    if config.SANDBOX_BACKEND == "docker":
        from .docker import DockerSandbox
        if config.SANDBOXD_URL:
            return DockerSandbox(url=config.SANDBOXD_URL, token=config.SANDBOXD_TOKEN, ca=config.SANDBOXD_CA)
        return DockerSandbox(config.SANDBOXD_SOCKET)
    from .local import LocalSandbox
    return LocalSandbox()
