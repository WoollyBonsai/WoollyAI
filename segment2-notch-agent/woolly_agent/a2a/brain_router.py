"""Unified two-way Brain Escalation Router (`agy` CLI, Claude Code CLI, A2A HTTP, Mock)."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Callable

from .server import A2ABrainClient


def find_agy_binary() -> str | None:
    found = shutil.which("agy")
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / "agy"
    return str(fallback) if fallback.is_file() else None


def find_claude_binary(configured: str = "claude") -> str | None:
    found = shutil.which(configured)
    if found:
        return found
    for candidate in (Path.home() / ".local" / "bin" / "claude", Path.home() / ".npm-global" / "bin" / "claude"):
        if candidate.is_file():
            return str(candidate)
    return None


class BrainRouter:
    """Dispatches opt-in scoped tasks to Antigravity (`agy`), Claude Code, or A2A HTTP endpoints."""

    def __init__(
        self,
        workspace: Path,
        a2a_endpoint_url: str = "http://127.0.0.1:8790",
        claude_command: str = "claude",
        offline_lock_getter: Callable[[], bool] | None = None,
        agy_mode: str = "plan",
        timeout_seconds: float = 120.0,
    ) -> None:
        self.workspace = workspace.resolve()
        self.a2a_client = A2ABrainClient(a2a_endpoint_url, offline_only_lock=True)
        self.claude_command = claude_command
        self.offline_lock_getter = offline_lock_getter or (lambda: True)
        self.agy_mode = agy_mode
        self.timeout_seconds = timeout_seconds

    def available_providers(self) -> dict[str, bool]:
        return {
            "agy_cli": find_agy_binary() is not None,
            "claude_code": find_claude_binary(self.claude_command) is not None,
            "a2a": bool(self.a2a_client.endpoint_url),
        }

    async def ask(
        self,
        task: str,
        context: str = "",
        provider: str = "auto",
    ) -> tuple[str, str]:
        """Execute a scoped Brain query. Returns `(resolved_provider, response_markdown)`."""
        if self.offline_lock_getter():
            raise PermissionError("Brain escalation blocked: offline_only_lock is enabled.")

        chosen = provider.strip().lower()
        if chosen == "auto":
            if find_agy_binary() is not None:
                chosen = "agy_cli"
            elif find_claude_binary(self.claude_command) is not None:
                chosen = "claude_code"
            else:
                chosen = "a2a"

        scoped_prompt = (
            "Task delegated from Woolly Local Hand.\n"
            f"Workspace: {self.workspace}\n"
            f"Request: {task.strip()}\n"
            + (f"Context / Failure Summary:\n{context.strip()}\n" if context.strip() else "")
            + "Keep edits disciplined and summarize exact changes or findings concisely."
        )

        if chosen == "agy_cli":
            out = await self._run_agy_cli(scoped_prompt)
            return "antigravity_cli", out
        if chosen == "claude_code":
            out = await self._run_claude_cli(scoped_prompt)
            return "claude_code", out
        if chosen == "a2a":
            self.a2a_client.offline_only_lock = False
            out = await self.a2a_client.escalate_task(task, context)
            return "antigravity_a2a", out
        raise ValueError(f"Unsupported brain provider: {provider}")

    async def _run_agy_cli(self, prompt: str) -> str:
        agy_bin = find_agy_binary()
        if not agy_bin:
            raise FileNotFoundError("`agy` CLI binary not found in PATH or ~/.local/bin/agy")
        argv = [
            agy_bin,
            "-p",
            prompt,
            "--add-dir",
            str(self.workspace),
            "--mode",
            self.agy_mode,
            "--output-format",
            "json",
        ]
        return await self._exec_cli(argv, "agy")

    async def _run_claude_cli(self, prompt: str) -> str:
        claude_bin = find_claude_binary(self.claude_command)
        if not claude_bin:
            raise FileNotFoundError(f"`{self.claude_command}` CLI binary not found")
        argv = [
            claude_bin,
            "-p",
            prompt,
            "--output-format",
            "json",
        ]
        return await self._exec_cli(argv, "claude")

    async def _exec_cli(self, argv: list[str], label: str) -> str:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(self.workspace),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=self.timeout_seconds)
        except asyncio.TimeoutError:
            proc.kill()
            raise TimeoutError(f"{label} CLI timed out after {self.timeout_seconds:.0f}s")

        stdout_txt = (out_b or b"").decode("utf-8", errors="replace").strip()
        stderr_txt = (err_b or b"").decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            raise RuntimeError(f"{label} CLI exited {proc.returncode}: {stderr_txt or stdout_txt}")

        if stdout_txt.startswith("{"):
            try:
                parsed = json.loads(stdout_txt)
                for key in ("result", "response", "text", "message", "output", "content"):
                    if key in parsed and isinstance(parsed[key], str) and parsed[key].strip():
                        return parsed[key].strip()
            except json.JSONDecodeError:
                pass
        return stdout_txt or "(empty Brain response)"
