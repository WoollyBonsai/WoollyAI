"""External MCP stdio client (`mcp_servers.json`) & Claude Code (`claude mcp serve`) bridge."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class MCPServerSpec:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    cwd: str | None = None
    enabled: bool = True
    requires_brain_escalation: bool = False
    description: str = ""


def load_mcp_registry(config_path: Path, repo_root: Path | None = None) -> dict[str, MCPServerSpec]:
    if not config_path.is_file():
        return {}
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    servers = raw.get("mcpServers", {})
    out: dict[str, MCPServerSpec] = {}
    for name, item in servers.items():
        cwd = item.get("cwd")
        if cwd and repo_root and not Path(cwd).is_absolute():
            cwd = str((repo_root / cwd).resolve())
        out[name] = MCPServerSpec(
            name=name,
            command=str(item["command"]),
            args=[str(a) for a in item.get("args", [])],
            cwd=cwd,
            enabled=bool(item.get("enabled", True)),
            requires_brain_escalation=bool(item.get("requires_brain_escalation", False)),
            description=str(item.get("description", "")),
        )
    return out


class MCPStdioClient:
    """Connects to any external local MCP server (including `claude mcp serve`) over stdio JSON-RPC."""

    def __init__(self, spec: MCPServerSpec, offline_only_lock: bool = True) -> None:
        self.spec = spec
        self.offline_only_lock = offline_only_lock
        self._proc: asyncio.subprocess.Process | None = None
        self._next_id = 1

    async def __aenter__(self) -> "MCPStdioClient":
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        await self.close()

    async def connect(self) -> dict[str, Any]:
        if self.spec.requires_brain_escalation and self.offline_only_lock:
            raise PermissionError(
                f"External MCP Brain '{self.spec.name}' is blocked while offline_only_lock=True."
            )
        self._proc = await asyncio.create_subprocess_exec(
            self.spec.command,
            *self.spec.args,
            cwd=self.spec.cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        init_res = await self._rpc(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "woolly-notch-daemon", "version": "0.1.0"},
            },
        )
        await self._notify("notifications/initialized", {})
        return init_res

    async def list_tools(self) -> list[dict[str, Any]]:
        res = await self._rpc("tools/list", {})
        return list(res.get("tools", []))

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._rpc("tools/call", {"name": name, "arguments": arguments})

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        payload = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n"
        self._proc.stdin.write(payload.encode("utf-8"))
        await self._proc.stdin.drain()

    async def _rpc(self, method: str, params: dict[str, Any], timeout_s: float = 15.0) -> dict[str, Any]:
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        req_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n"
        self._proc.stdin.write(payload.encode("utf-8"))
        await self._proc.stdin.drain()

        while True:
            raw_line = await asyncio.wait_for(self._proc.stdout.readline(), timeout=timeout_s)
            if not raw_line:
                err_txt = ""
                if self._proc.stderr:
                    err_txt = (await self._proc.stderr.read()).decode("utf-8", errors="replace")
                raise RuntimeError(f"MCP server '{self.spec.name}' closed stdout unexpectedly: {err_txt}")
            msg = json.loads(raw_line.decode("utf-8"))
            if msg.get("id") != req_id:
                continue
            if "error" in msg:
                raise RuntimeError(f"MCP error from '{self.spec.name}': {msg['error']}")
            return msg.get("result", {})

    async def close(self) -> None:
        if self._proc is not None:
            if self._proc.stdin and not self._proc.stdin.is_closing():
                self._proc.stdin.close()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                self._proc.terminate()
            self._proc = None
