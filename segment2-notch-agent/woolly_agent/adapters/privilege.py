"""OS-agnostic privilege elevation adapter interface (`pkexec` on Fedora KDE)."""

from __future__ import annotations

import asyncio
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class ElevationResult:
    exit_code: int
    stdout: str
    stderr: str
    method: str


class PrivilegeElevationAdapter(ABC):
    """Never stores or reads user passwords in LLM context or daemon state."""

    @abstractmethod
    async def elevate_and_run(
        self,
        argv: list[str],
        cwd: Path,
        timeout_s: float = 120.0,
    ) -> ElevationResult:
        raise NotImplementedError


class LinuxPolkitAdapter(PrivilegeElevationAdapter):
    """Fedora KDE Plasma 6 native Polkit elevation via `/usr/bin/pkexec`."""

    def __init__(self, pkexec_path: str | None = None) -> None:
        self.pkexec_path = pkexec_path or shutil.which("pkexec") or "/usr/bin/pkexec"

    async def elevate_and_run(
        self,
        argv: list[str],
        cwd: Path,
        timeout_s: float = 120.0,
    ) -> ElevationResult:
        if not Path(self.pkexec_path).exists():
            return ElevationResult(
                exit_code=127,
                stdout="",
                stderr="pkexec binary not found; cannot request native Polkit elevation.",
                method="pkexec_missing",
            )
        if not argv:
            return ElevationResult(exit_code=1, stdout="", stderr="Empty elevated argv", method="pkexec")

        proc = await asyncio.create_subprocess_exec(
            self.pkexec_path,
            *argv,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            return ElevationResult(
                exit_code=124,
                stdout="",
                stderr=f"Elevated command timed out after {timeout_s}s",
                method="pkexec",
            )
        return ElevationResult(
            exit_code=int(proc.returncode or 0),
            stdout=out_b.decode("utf-8", errors="replace"),
            stderr=err_b.decode("utf-8", errors="replace"),
            method="pkexec",
        )


class MacOSAuthorizationAdapter(PrivilegeElevationAdapter):
    """Porting stub for macOS (`osascript` administrator privileges / Authorization Services)."""

    async def elevate_and_run(self, argv: list[str], cwd: Path, timeout_s: float = 120.0) -> ElevationResult:
        raise NotImplementedError("macOS elevation adapter not yet implemented on this host.")


class WindowsUACAdapter(PrivilegeElevationAdapter):
    """Porting stub for Windows (`ShellExecuteExW` runas verb)."""

    async def elevate_and_run(self, argv: list[str], cwd: Path, timeout_s: float = 120.0) -> ElevationResult:
        raise NotImplementedError("Windows UAC elevation adapter not yet implemented on this host.")


class MockElevationAdapter(PrivilegeElevationAdapter):
    """Deterministic adapter for automated CI testing."""

    def __init__(self, exit_code: int = 0, stdout: str = "elevated ok", stderr: str = "") -> None:
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.invocations: list[tuple[list[str], Path]] = []

    async def elevate_and_run(self, argv: list[str], cwd: Path, timeout_s: float = 120.0) -> ElevationResult:
        self.invocations.append((list(argv), cwd))
        return ElevationResult(
            exit_code=self.exit_code,
            stdout=self.stdout,
            stderr=self.stderr,
            method="mock_pkexec",
        )
