"""The project computer; see base.py."""
from functools import lru_cache

from .. import config
from .base import ExecResult, FileEntry, Sandbox, clean_path  # noqa: F401


@lru_cache(maxsize=1)
def get_sandbox() -> Sandbox:
    if config.SANDBOX_BACKEND == "docker":
        from .docker import DockerSandbox
        return DockerSandbox(config.SANDBOXD_SOCKET)
    from .local import LocalSandbox
    return LocalSandbox()
