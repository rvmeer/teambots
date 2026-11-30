"""Local backend: the workspace is a folder under TB_DATA_DIR and commands run as plain
subprocesses on this machine. Development and tests only; it gives no isolation."""
import asyncio
import os

from .. import config
from .base import ExecResult, SandboxBase


class LocalSandbox(SandboxBase):
    def workspace(self, project_id: int) -> str:
        return os.path.realpath(os.path.join(config.DATA_DIR, "workspaces", f"p{int(project_id)}"))

    async def ensure(self, project_id: int) -> None:
        os.makedirs(self.workspace(project_id), exist_ok=True)

    async def set_memory(self, project_id: int, gb: int) -> None:
        """Local processes have no memory limit."""

    async def set_image(self, project_id: int, image: str, token: str = "") -> dict:
        """The local backend has no images."""
        return {"pulled": False}

    async def outdated(self, project_id: int) -> bool:
        """The local backend has no images."""
        return False

    async def stop(self, project_id: int) -> None:
        await self._exec(project_id, ["bash", "-c", f"{self._tmux(project_id)} kill-server 2>/dev/null; true"],
                         None, {}, 10)

    async def _exec(self, project_id, argv, stdin, env, timeout) -> ExecResult:
        full_env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        full_env.update(env)
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=self.workspace(project_id), env=full_env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(stdin), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            out, _ = await proc.communicate()
            return ExecResult(out.decode("utf-8", "surrogateescape"), -1, True)
        return ExecResult(out.decode("utf-8", "surrogateescape"), proc.returncode)
