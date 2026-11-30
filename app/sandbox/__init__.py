"""The project computer; see base.py."""
from functools import lru_cache

from .. import config
from .base import ExecResult, FileEntry, Sandbox, clean_path  # noqa: F401


@lru_cache(maxsize=1)
def get_sandbox() -> Sandbox:
    if config.SANDBOX_BACKEND == "docker":
        from .docker import DockerSandbox
        from .targets import TargetRouter
        if config.SANDBOXD_URL:
            default = DockerSandbox(url=config.SANDBOXD_URL, token=config.SANDBOXD_TOKEN, ca=config.SANDBOXD_CA)
        else:
            default = DockerSandbox(config.SANDBOXD_SOCKET)
        return TargetRouter(default)  # per project: the sandboxd of its compute target (targets.py)
    from .local import LocalSandbox
    return LocalSandbox()


def assign_target(project_id: int, target: str) -> None:
    """After an admin moved a project to another compute target; a no-op without targets (local development)."""
    sb = get_sandbox()
    if hasattr(sb, "assign"):
        sb.assign(project_id, target)
