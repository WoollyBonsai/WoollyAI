"""Schema-validated local tools for the Woolly agent daemon."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from pydantic import BaseModel, Field, ValidationError

from ..adapters.gui_input import GUIInputAdapter, MockGUIInputAdapter
from ..adapters.privilege import PrivilegeElevationAdapter
from ..mcp_bridge.client import MCPServerSpec, MCPStdioClient
from ..memory.store import TieredMemoryStore
from ..rag import inspect_installed_cli_help, search_web_duckduckgo
from ..safety_gate import SafetyDecision, SafetyGate, SafetyTier
from ..vision import CascadedDesktopPerception


class ShellExecArgs(BaseModel):
    command: str = Field(..., min_length=1, max_length=2000)
    cwd: str | None = None


class FsReadArgs(BaseModel):
    path: str = Field(..., min_length=1)
    start_line: int = Field(default=1, ge=1)
    end_line: int = Field(default=200, ge=1, le=800)


class FsListArgs(BaseModel):
    path: str = "."


class FsWriteArgs(BaseModel):
    path: str = Field(..., min_length=1)
    content: str


class GitInspectArgs(BaseModel):
    action: str = Field(default="status", pattern="^(status|diff|log)$")
    cwd: str | None = None


class SystemMonitorArgs(BaseModel):
    pass


class MemorySearchArgs(BaseModel):
    query: str = Field(..., min_length=1)
    limit: int = Field(default=5, ge=1, le=15)


class MemorySaveArgs(BaseModel):
    kind: str = Field(default="note", pattern="^(note|recipe|workspace|doc)$")
    title: str = Field(..., min_length=1)
    content: str = Field(..., min_length=1)
    tags: str = ""


class InspectCliHelpArgs(BaseModel):
    command: str = Field(..., min_length=1, max_length=64)
    topic: str | None = None


class RagSearchArgs(BaseModel):
    query: str = Field(..., min_length=1)
    limit: int = Field(default=5, ge=1, le=15)
    kind: str | None = Field(default=None, pattern="^(note|recipe|workspace|doc|web_cache)$")


class WebSearchArgs(BaseModel):
    query: str = Field(..., min_length=1, max_length=240)
    max_results: int = Field(default=5, ge=1, le=8)


class DesktopObserveArgs(BaseModel):
    mode: str = Field(default="auto", pattern="^(auto|fast_tree|ocr)$")
    max_elements: int = Field(default=40, ge=5, le=80)


class GuiActionArgs(BaseModel):
    action: str = Field(..., pattern="^(click_element|click_norm|type_text|hotkey)$")
    element_id: int | None = Field(default=None, ge=1)
    norm_x: int | None = Field(default=None, ge=0, le=1000)
    norm_y: int | None = Field(default=None, ge=0, le=1000)
    text: str | None = None
    keys: list[str] | None = None
    button: str = Field(default="left", pattern="^(left|right|middle)$")


class ExternalMcpCallArgs(BaseModel):
    server_name: str = Field(..., min_length=1, max_length=64)
    tool_name: str = Field(..., min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)


@dataclass(slots=True)
class ToolExecutionResult:
    ok: bool
    exit_code: int
    stdout: str
    stderr: str
    tier: SafetyTier
    truncated: bool = False


def truncate_bytes(text: str, max_bytes: int) -> tuple[str, bool]:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text, False
    cut = raw[:max_bytes].decode("utf-8", errors="ignore")
    return cut + f"\n... [truncated {len(raw) - max_bytes} bytes]", True


class ToolRegistry:
    """Validates schemas, computes SafetyDecision for every action, and executes safely."""

    SCHEMAS: dict[str, type[BaseModel]] = {
        "shell_exec": ShellExecArgs,
        "fs_read": FsReadArgs,
        "fs_list": FsListArgs,
        "fs_write": FsWriteArgs,
        "git_inspect": GitInspectArgs,
        "system_monitor": SystemMonitorArgs,
        "memory_search": MemorySearchArgs,
        "memory_save": MemorySaveArgs,
        "inspect_cli_help": InspectCliHelpArgs,
        "rag_search": RagSearchArgs,
        "web_search": WebSearchArgs,
        "desktop_observe": DesktopObserveArgs,
        "gui_action": GuiActionArgs,
        "external_mcp_call": ExternalMcpCallArgs,
    }

    def __init__(
        self,
        allowed_workspaces: list[Path],
        safety_gate: SafetyGate,
        elevation_adapter: PrivilegeElevationAdapter,
        memory_store: TieredMemoryStore,
        max_stdout_bytes: int = 12288,
        max_stderr_bytes: int = 4096,
        offline_lock_getter: Callable[[], bool] | None = None,
        perception: CascadedDesktopPerception | None = None,
        gui_input: GUIInputAdapter | None = None,
        gui_control_enabled_getter: Callable[[], bool] | None = None,
        external_mcp_servers: dict[str, MCPServerSpec] | None = None,
    ) -> None:
        self.allowed_workspaces = [p.resolve() for p in allowed_workspaces]
        self.default_cwd = self.allowed_workspaces[0]
        self.safety_gate = safety_gate
        self.elevation_adapter = elevation_adapter
        self.memory_store = memory_store
        self.max_stdout_bytes = max_stdout_bytes
        self.max_stderr_bytes = max_stderr_bytes
        self.offline_lock_getter = offline_lock_getter or (lambda: True)
        self.perception = perception
        self.gui_input = gui_input or MockGUIInputAdapter()
        self.gui_control_enabled_getter = gui_control_enabled_getter or (lambda: False)
        self.external_mcp_servers = external_mcp_servers or {}

    @property
    def tool_names(self) -> list[str]:
        return list(self.SCHEMAS.keys())

    def tool_descriptions_text(self) -> str:
        lines = []
        for name, model in self.SCHEMAS.items():
            fields = ", ".join(
                f'"{k}": <{(v.annotation.__name__ if hasattr(v.annotation, "__name__") else str(v.annotation))}>'
                for k, v in model.model_fields.items()
            )
            lines.append(f"- {name}: {{{fields}}}")
        return "\n".join(lines)

    def validate_args(self, tool_name: str, raw_args: dict[str, Any] | str) -> BaseModel:
        if tool_name not in self.SCHEMAS:
            raise ValueError(f"Unknown tool '{tool_name}'. Allowed: {self.tool_names}")
        data = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
        if not isinstance(data, dict):
            raise ValueError("Tool arguments must decode to a JSON object")
        return self.SCHEMAS[tool_name].model_validate(data)

    def _resolve_workspace_path(self, raw_path: str) -> Path:
        p = Path(os.path.expanduser(raw_path))
        if not p.is_absolute():
            p = self.default_cwd / p
        resolved = p.resolve()
        if not any(resolved == ws or ws in resolved.parents for ws in self.allowed_workspaces):
            raise PermissionError(f"Path '{resolved}' is outside allowed workspaces: {self.allowed_workspaces}")
        return resolved

    def _safe_cwd(self, raw_cwd: str | None) -> Path:
        if not raw_cwd:
            return self.default_cwd
        p = Path(os.path.expanduser(raw_cwd))
        if not p.is_absolute():
            p = self.default_cwd / p
        try:
            resolved = p.resolve()
            if resolved.is_dir():
                return resolved
        except Exception:
            pass
        return self.default_cwd

    def assess_safety(self, tool_name: str, parsed_args: BaseModel) -> SafetyDecision:
        if tool_name == "shell_exec":
            assert isinstance(parsed_args, ShellExecArgs)
            cwd = self._safe_cwd(parsed_args.cwd)
            return self.safety_gate.evaluate(parsed_args.command, cwd=cwd)

        if tool_name == "fs_write":
            assert isinstance(parsed_args, FsWriteArgs)
            try:
                target = self._resolve_workspace_path(parsed_args.path)
                return SafetyDecision(
                    tier=SafetyTier.TIER_1_CONFIRM,
                    command=f"fs_write {target}",
                    cwd=str(self.default_cwd),
                    reason=f"Writes file inside allowed workspace ({target})",
                    risk_label="TIER 1 — WORKSPACE WRITE",
                    explanation=f"Creates or overwrites {target.name} inside your workspace.",
                )
            except PermissionError as exc:
                return SafetyDecision(
                    tier=SafetyTier.TIER_2_CRITICAL,
                    command=f"fs_write {parsed_args.path}",
                    cwd=str(self.default_cwd),
                    reason=str(exc),
                    risk_label="TIER 2 — EXTERNAL FILE WRITE",
                    explanation="Attempts to write outside allowed workspace directories.",
                )

        if tool_name == "git_inspect":
            assert isinstance(parsed_args, GitInspectArgs)
            cwd = self._safe_cwd(parsed_args.cwd)
            return self.safety_gate.evaluate(f"git {parsed_args.action}", cwd=cwd)

        if tool_name == "web_search":
            assert isinstance(parsed_args, WebSearchArgs)
            if self.offline_lock_getter():
                return SafetyDecision(
                    tier=SafetyTier.TIER_0_AUTO,
                    command=f"web_search {parsed_args.query}",
                    cwd=str(self.default_cwd),
                    reason="Blocked locally because offline_only_lock is enabled",
                    risk_label="TIER 0 — OFFLINE LOCK ACTIVE",
                    explanation="Refuses outbound web query while offline_only_lock is true.",
                )
            return SafetyDecision(
                tier=SafetyTier.TIER_1_CONFIRM,
                command=f"web_search: {parsed_args.query}",
                cwd=str(self.default_cwd),
                reason="Queries external web search and caches snippets locally",
                risk_label="TIER 1 — EXTERNAL WEB SEARCH",
                explanation=f"Searches the web for '{parsed_args.query[:60]}' and saves snippets to local RAG.",
            )

        if tool_name == "gui_action":
            assert isinstance(parsed_args, GuiActionArgs)
            if not self.gui_control_enabled_getter():
                return SafetyDecision(
                    tier=SafetyTier.TIER_0_AUTO,
                    command=f"gui_action {parsed_args.action}",
                    cwd=str(self.default_cwd),
                    reason="Disabled ([gui_control].enabled = false in config.toml)",
                    risk_label="TIER 0 — GUI CONTROL DISABLED",
                    explanation="Refuses GUI input while virtual keyboard/mouse automation is disabled.",
                )
            return SafetyDecision(
                tier=SafetyTier.TIER_1_CONFIRM,
                command=f"gui_action {parsed_args.action} (id={parsed_args.element_id}, text={parsed_args.text!r})",
                cwd=str(self.default_cwd),
                reason="Controls desktop mouse/keyboard via Wayland input adapter",
                risk_label="TIER 1 — VIRTUAL DESKTOP INPUT",
                explanation=f"Executes GUI action '{parsed_args.action}' on your desktop.",
            )

        if tool_name == "external_mcp_call":
            assert isinstance(parsed_args, ExternalMcpCallArgs)
            spec = self.external_mcp_servers.get(parsed_args.server_name)
            if spec and spec.requires_brain_escalation and self.offline_lock_getter():
                return SafetyDecision(
                    tier=SafetyTier.TIER_0_AUTO,
                    command=f"mcp:{parsed_args.server_name}.{parsed_args.tool_name}",
                    cwd=str(self.default_cwd),
                    reason="Blocked locally while offline_only_lock is enabled",
                    risk_label="TIER 0 — OFFLINE LOCK ACTIVE",
                    explanation="Refuses Brain-escalated external MCP call when offline_only_lock is true.",
                )
            return SafetyDecision(
                tier=SafetyTier.TIER_1_CONFIRM,
                command=f"mcp:{parsed_args.server_name}.{parsed_args.tool_name}",
                cwd=str(self.default_cwd),
                reason=f"Invokes external MCP server '{parsed_args.server_name}' tool '{parsed_args.tool_name}'",
                risk_label="TIER 1 — EXTERNAL MCP TOOL",
                explanation=f"Calls configured MCP tool '{parsed_args.tool_name}' on server '{parsed_args.server_name}'.",
            )

        # fs_read, fs_list, system_monitor, memory_search, memory_save, inspect_cli_help, rag_search, desktop_observe
        return SafetyDecision(
            tier=SafetyTier.TIER_0_AUTO,
            command=f"{tool_name}",
            cwd=str(self.default_cwd),
            reason=f"Safe internal tool '{tool_name}'",
            risk_label="TIER 0 — SAFE READ-ONLY",
            explanation=f"Runs built-in tool {tool_name}.",
        )

    @staticmethod
    def _read_linux_ram_swap() -> dict[str, Any]:
        meminfo_path = Path("/proc/meminfo")
        if not meminfo_path.is_file():
            return {}
        vals: dict[str, int] = {}
        for line in meminfo_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                num_str = parts[1].strip().split()[0]
                if num_str.isdigit():
                    vals[parts[0].strip()] = int(num_str)  # kB
        kb_to_gb = 1.0 / (1024.0 * 1024.0)
        total_kb = vals.get("MemTotal", 0)
        avail_kb = vals.get("MemAvailable", vals.get("MemFree", 0))
        used_kb = max(0, total_kb - avail_kb)
        swap_total_kb = vals.get("SwapTotal", 0)
        swap_free_kb = vals.get("SwapFree", 0)
        return {
            "ram_total_gb": round(total_kb * kb_to_gb, 2),
            "ram_used_gb": round(used_kb * kb_to_gb, 2),
            "ram_available_gb": round(avail_kb * kb_to_gb, 2),
            "ram_used_percent": round((used_kb / total_kb) * 100.0, 1) if total_kb else 0.0,
            "swap_total_gb": round(swap_total_kb * kb_to_gb, 2),
            "swap_free_gb": round(swap_free_kb * kb_to_gb, 2),
        }

    async def execute(
        self,
        tool_name: str,
        parsed_args: BaseModel,
        decision: SafetyDecision,
        sudo_password: str | None = None,
    ) -> ToolExecutionResult:
        if tool_name == "shell_exec":
            assert isinstance(parsed_args, ShellExecArgs)
            cwd = self._safe_cwd(parsed_args.cwd)
            if decision.requires_elevation and decision.elevated_argv:
                elev = await self.elevation_adapter.elevate_and_run(
                    decision.elevated_argv,
                    cwd=cwd,
                    timeout_s=120.0,
                    password=sudo_password,
                )
                out, t1 = truncate_bytes(elev.stdout, self.max_stdout_bytes)
                err, t2 = truncate_bytes(elev.stderr, self.max_stderr_bytes)
                return ToolExecutionResult(
                    ok=(elev.exit_code == 0),
                    exit_code=elev.exit_code,
                    stdout=out,
                    stderr=err,
                    tier=decision.tier,
                    truncated=(t1 or t2),
                )
            proc = await asyncio.create_subprocess_shell(
                parsed_args.command,
                cwd=str(cwd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=120.0)
            except asyncio.TimeoutError:
                proc.kill()
                return ToolExecutionResult(
                    ok=False, exit_code=124, stdout="", stderr="Command timed out after 120s", tier=decision.tier
                )
            out, t1 = truncate_bytes(out_b.decode("utf-8", errors="replace"), self.max_stdout_bytes)
            err, t2 = truncate_bytes(err_b.decode("utf-8", errors="replace"), self.max_stderr_bytes)
            rc = int(proc.returncode or 0)
            return ToolExecutionResult(ok=(rc == 0), exit_code=rc, stdout=out, stderr=err, tier=decision.tier, truncated=(t1 or t2))

        if tool_name == "fs_read":
            assert isinstance(parsed_args, FsReadArgs)
            target = self._resolve_workspace_path(parsed_args.path)
            if not target.is_file():
                return ToolExecutionResult(
                    ok=False, exit_code=1, stdout="", stderr=f"File not found: {target}", tier=decision.tier
                )
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
            slice_lines = lines[parsed_args.start_line - 1 : parsed_args.end_line]
            out, trunc = truncate_bytes("\n".join(slice_lines), self.max_stdout_bytes)
            return ToolExecutionResult(ok=True, exit_code=0, stdout=out, stderr="", tier=decision.tier, truncated=trunc)

        if tool_name == "fs_list":
            assert isinstance(parsed_args, FsListArgs)
            target = self._resolve_workspace_path(parsed_args.path)
            if not target.is_dir():
                return ToolExecutionResult(
                    ok=False, exit_code=1, stdout="", stderr=f"Directory not found: {target}", tier=decision.tier
                )
            entries = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir())
            out, trunc = truncate_bytes("\n".join(entries), self.max_stdout_bytes)
            return ToolExecutionResult(ok=True, exit_code=0, stdout=out, stderr="", tier=decision.tier, truncated=trunc)

        if tool_name == "fs_write":
            assert isinstance(parsed_args, FsWriteArgs)
            target = self._resolve_workspace_path(parsed_args.path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(parsed_args.content, encoding="utf-8")
            return ToolExecutionResult(
                ok=True, exit_code=0, stdout=f"Wrote {len(parsed_args.content)} chars to {target}", stderr="", tier=decision.tier
            )

        if tool_name == "git_inspect":
            assert isinstance(parsed_args, GitInspectArgs)
            cwd = self._safe_cwd(parsed_args.cwd)
            sub = ["git", parsed_args.action]
            if parsed_args.action == "log":
                sub.extend(["-n", "10", "--oneline"])
            proc = await asyncio.create_subprocess_exec(
                *sub, cwd=str(cwd), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            out_b, err_b = await proc.communicate()
            out, t1 = truncate_bytes(out_b.decode("utf-8", errors="replace"), self.max_stdout_bytes)
            err, t2 = truncate_bytes(err_b.decode("utf-8", errors="replace"), self.max_stderr_bytes)
            rc = int(proc.returncode or 0)
            return ToolExecutionResult(ok=(rc == 0), exit_code=rc, stdout=out, stderr=err, tier=decision.tier, truncated=(t1 or t2))

        if tool_name == "system_monitor":
            disk = shutil.disk_usage(self.default_cwd)
            mem_stats = self._read_linux_ram_swap()
            info: dict[str, Any] = {
                "cwd": str(self.default_cwd),
                **mem_stats,
                "disk_total_gb": round(disk.total / (1024**3), 2),
                "disk_free_gb": round(disk.free / (1024**3), 2),
                "load_avg": [round(x, 2) for x in os.getloadavg()] if hasattr(os, "getloadavg") else None,
            }
            return ToolExecutionResult(ok=True, exit_code=0, stdout=json.dumps(info, indent=2), stderr="", tier=decision.tier)

        if tool_name == "memory_search":
            assert isinstance(parsed_args, MemorySearchArgs)
            items = self.memory_store.search(parsed_args.query, limit=parsed_args.limit)
            out = json.dumps(
                [{"id": i.item_id, "kind": i.kind, "title": i.title, "content": i.content} for i in items],
                indent=2,
            )
            return ToolExecutionResult(ok=True, exit_code=0, stdout=out, stderr="", tier=decision.tier)

        if tool_name == "memory_save":
            assert isinstance(parsed_args, MemorySaveArgs)
            item = self.memory_store.save(parsed_args.kind, parsed_args.title, parsed_args.content, parsed_args.tags)
            return ToolExecutionResult(
                ok=True, exit_code=0, stdout=f"Saved {item.kind} '{item.title}' ({item.item_id})", stderr="", tier=decision.tier
            )

        if tool_name == "inspect_cli_help":
            assert isinstance(parsed_args, InspectCliHelpArgs)
            ok, out, err = await inspect_installed_cli_help(
                parsed_args.command,
                topic=parsed_args.topic,
                memory_store=self.memory_store,
            )
            trunc_out, trunc = truncate_bytes(out, self.max_stdout_bytes)
            return ToolExecutionResult(
                ok=ok,
                exit_code=0 if ok else 1,
                stdout=trunc_out,
                stderr=err,
                tier=decision.tier,
                truncated=trunc,
            )

        if tool_name == "rag_search":
            assert isinstance(parsed_args, RagSearchArgs)
            items = self.memory_store.search(parsed_args.query, limit=parsed_args.limit, kind=parsed_args.kind)
            out = json.dumps(
                [
                    {
                        "id": i.item_id,
                        "kind": i.kind,
                        "title": i.title,
                        "content": i.content[:600],
                    }
                    for i in items
                ],
                indent=2,
            )
            return ToolExecutionResult(ok=True, exit_code=0, stdout=out, stderr="", tier=decision.tier)

        if tool_name == "web_search":
            assert isinstance(parsed_args, WebSearchArgs)
            if self.offline_lock_getter():
                return ToolExecutionResult(
                    ok=False,
                    exit_code=1,
                    stdout="",
                    stderr="Blocked by offline_only_lock=true. Turn off offline lock in the tray or use rag_search / inspect_cli_help instead.",
                    tier=decision.tier,
                )
            try:
                hits = await search_web_duckduckgo(
                    parsed_args.query,
                    max_results=parsed_args.max_results,
                    memory_store=self.memory_store,
                )
            except Exception as exc:
                return ToolExecutionResult(
                    ok=False,
                    exit_code=1,
                    stdout="",
                    stderr=f"Web search failed: {exc}",
                    tier=decision.tier,
                )
            out, trunc = truncate_bytes(json.dumps(hits, indent=2), self.max_stdout_bytes)
            return ToolExecutionResult(ok=True, exit_code=0, stdout=out, stderr="", tier=decision.tier, truncated=trunc)

        if tool_name == "desktop_observe":
            assert isinstance(parsed_args, DesktopObserveArgs)
            if self.perception is None:
                return ToolExecutionResult(
                    ok=False,
                    exit_code=1,
                    stdout="",
                    stderr="Desktop perception engine is not configured.",
                    tier=decision.tier,
                )
            snap = await asyncio.to_thread(self.perception.observe, parsed_args.mode, parsed_args.max_elements)
            out, trunc = truncate_bytes(snap.to_compact_prompt(parsed_args.max_elements), self.max_stdout_bytes)
            return ToolExecutionResult(ok=True, exit_code=0, stdout=out, stderr="", tier=decision.tier, truncated=trunc)

        if tool_name == "gui_action":
            assert isinstance(parsed_args, GuiActionArgs)
            if not self.gui_control_enabled_getter():
                return ToolExecutionResult(
                    ok=False,
                    exit_code=1,
                    stdout="",
                    stderr="Blocked: [gui_control].enabled is false in config.toml.",
                    tier=decision.tier,
                )
            if parsed_args.action == "click_element":
                if parsed_args.element_id is None or self.perception is None or self.perception.latest_snapshot is None:
                    return ToolExecutionResult(
                        ok=False,
                        exit_code=1,
                        stdout="",
                        stderr="No cached desktop_observe snapshot. Call desktop_observe first before click_element.",
                        tier=decision.tier,
                    )
                snap = self.perception.latest_snapshot
                el = snap.get_element(parsed_args.element_id)
                if el is None:
                    return ToolExecutionResult(
                        ok=False,
                        exit_code=1,
                        stdout="",
                        stderr=f"Element ID {parsed_args.element_id} not found in latest desktop_observe snapshot.",
                        tier=decision.tier,
                    )
                nx, ny = el.center_norm(snap.screen_width, snap.screen_height)
                await asyncio.to_thread(
                    self.gui_input.click, nx, ny, snap.screen_width, snap.screen_height, parsed_args.button
                )
                return ToolExecutionResult(
                    ok=True,
                    exit_code=0,
                    stdout=f"Clicked [{el.element_id}] '{el.label}' at norm=({nx},{ny}) on {snap.screen_width}x{snap.screen_height}",
                    stderr="",
                    tier=decision.tier,
                )
            if parsed_args.action == "click_norm":
                if parsed_args.norm_x is None or parsed_args.norm_y is None:
                    return ToolExecutionResult(
                        ok=False, exit_code=1, stdout="", stderr="click_norm requires norm_x and norm_y.", tier=decision.tier
                    )
                sw = self.perception.latest_snapshot.screen_width if (self.perception and self.perception.latest_snapshot) else 1280
                sh = self.perception.latest_snapshot.screen_height if (self.perception and self.perception.latest_snapshot) else 720
                await asyncio.to_thread(self.gui_input.click, parsed_args.norm_x, parsed_args.norm_y, sw, sh, parsed_args.button)
                return ToolExecutionResult(
                    ok=True, exit_code=0, stdout=f"Clicked norm=({parsed_args.norm_x},{parsed_args.norm_y})", stderr="", tier=decision.tier
                )
            if parsed_args.action == "type_text":
                if not parsed_args.text:
                    return ToolExecutionResult(ok=False, exit_code=1, stdout="", stderr="type_text requires text.", tier=decision.tier)
                await asyncio.to_thread(self.gui_input.type_text, parsed_args.text)
                return ToolExecutionResult(
                    ok=True, exit_code=0, stdout=f"Typed {len(parsed_args.text)} chars.", stderr="", tier=decision.tier
                )
            if parsed_args.action == "hotkey":
                if not parsed_args.keys:
                    return ToolExecutionResult(ok=False, exit_code=1, stdout="", stderr="hotkey requires keys list.", tier=decision.tier)
                await asyncio.to_thread(self.gui_input.hotkey, parsed_args.keys)
                return ToolExecutionResult(
                    ok=True, exit_code=0, stdout=f"Pressed hotkey: {'+'.join(parsed_args.keys)}", stderr="", tier=decision.tier
                )

        if tool_name == "external_mcp_call":
            assert isinstance(parsed_args, ExternalMcpCallArgs)
            spec = self.external_mcp_servers.get(parsed_args.server_name)
            if spec is None:
                return ToolExecutionResult(
                    ok=False,
                    exit_code=1,
                    stdout="",
                    stderr=f"Unknown MCP server '{parsed_args.server_name}'. Configured: {sorted(self.external_mcp_servers)}",
                    tier=decision.tier,
                )
            if not spec.enabled:
                return ToolExecutionResult(
                    ok=False,
                    exit_code=1,
                    stdout="",
                    stderr=f"MCP server '{spec.name}' is disabled in mcp_servers.json.",
                    tier=decision.tier,
                )
            try:
                async with MCPStdioClient(spec, offline_only_lock=self.offline_lock_getter()) as client:
                    res = await client.call_tool(parsed_args.tool_name, parsed_args.arguments)
            except Exception as exc:
                return ToolExecutionResult(
                    ok=False,
                    exit_code=1,
                    stdout="",
                    stderr=f"External MCP call failed: {exc}",
                    tier=decision.tier,
                )
            text = "\n".join(str(c.get("text", "")) for c in res.get("content", []) if isinstance(c, dict)) or json.dumps(res)
            trunc_out, trunc = truncate_bytes(text, self.max_stdout_bytes)
            return ToolExecutionResult(
                ok=not bool(res.get("isError", False)),
                exit_code=1 if res.get("isError") else 0,
                stdout=trunc_out,
                stderr="",
                tier=decision.tier,
                truncated=trunc,
            )

        raise ValueError(f"Unhandled tool: {tool_name}")
