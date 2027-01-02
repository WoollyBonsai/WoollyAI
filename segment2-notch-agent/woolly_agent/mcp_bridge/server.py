"""Built-in local MCP JSON-RPC 2.0 server (stdio) strictly routed through SafetyGate."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

if __package__ in (None, ""):
    _SEG2_ROOT = Path(__file__).resolve().parents[2]
    if str(_SEG2_ROOT) not in sys.path:
        sys.path.insert(0, str(_SEG2_ROOT))
    from woolly_agent.adapters.atspi_tree import AtspiWaylandTreeAdapter
    from woolly_agent.adapters.gui_input import YdotoolWaylandInputAdapter
    from woolly_agent.adapters.privilege import LinuxPolkitAdapter
    from woolly_agent.adapters.screen import create_screen_adapter
    from woolly_agent.adapters.system_actions import FedoraKDEActionsAdapter
    from woolly_agent.agent.tools import ToolRegistry
    from woolly_agent.config import load_config
    from woolly_agent.memory.audit import AuditLogger
    from woolly_agent.memory.store import TieredMemoryStore
    from woolly_agent.safety_gate import SafetyGate, SafetyTier
    from woolly_agent.vision import CascadedDesktopPerception
else:
    from ..adapters.atspi_tree import AtspiWaylandTreeAdapter
    from ..adapters.gui_input import YdotoolWaylandInputAdapter
    from ..adapters.privilege import LinuxPolkitAdapter
    from ..adapters.screen import create_screen_adapter
    from ..adapters.system_actions import FedoraKDEActionsAdapter
    from ..agent.tools import ToolRegistry
    from ..config import load_config
    from ..memory.audit import AuditLogger
    from ..memory.store import TieredMemoryStore
    from ..safety_gate import SafetyGate, SafetyTier
    from ..vision import CascadedDesktopPerception


MCPApprovalHook = Callable[[str, dict[str, Any], int, str], Awaitable[bool]]


class LocalMCPServer:
    """Exposes Woolly's local tools over standard MCP (JSON-RPC 2.0), never bypassing SafetyGate."""

    SERVER_INFO = {"name": "woolly-local-hand", "version": "0.1.0"}
    PROTOCOL_VERSION = "2024-11-05"

    def __init__(
        self,
        tools: ToolRegistry,
        audit: AuditLogger,
        approval_hook: MCPApprovalHook | None = None,
    ) -> None:
        self.tools = tools
        self.audit = audit
        self.approval_hook = approval_hook

    def list_tools_payload(self) -> list[dict[str, Any]]:
        out = []
        for name, model in self.tools.SCHEMAS.items():
            out.append({
                "name": name,
                "description": f"Woolly SafetyGate-enforced local tool: {name}",
                "inputSchema": model.model_json_schema(),
            })
        return out

    async def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method", "")
        req_id = req.get("id")
        params = req.get("params") or {}

        if method == "notifications/initialized":
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": self.PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": self.SERVER_INFO,
                },
            }

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self.list_tools_payload()},
            }

        if method == "tools/call":
            name = str(params.get("name", ""))
            arguments = params.get("arguments") or {}
            try:
                parsed_args = self.tools.validate_args(name, arguments)
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": f"Schema validation error: {exc}"}],
                    },
                }

            decision = self.tools.assess_safety(name, parsed_args)
            approved = True
            if decision.tier > SafetyTier.TIER_0_AUTO:
                if self.approval_hook is None:
                    approved = False
                else:
                    approved = await self.approval_hook(
                        name,
                        arguments if isinstance(arguments, dict) else {},
                        int(decision.tier),
                        decision.reason,
                    )

            self.audit.record("mcp_tool_call", {
                "tool": name,
                "command": decision.command,
                "tier": int(decision.tier),
                "approved": approved,
            })

            if not approved:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": True,
                        "content": [{
                            "type": "text",
                            "text": (
                                f"BLOCKED by Woolly SafetyGate ({decision.risk_label}): "
                                f"{decision.reason}. Explicit local user confirmation required."
                            ),
                        }],
                    },
                }

            res = await self.tools.execute(name, parsed_args, decision)
            text = res.stdout if res.ok else f"Exit {res.exit_code}\n{res.stderr}\n{res.stdout}".strip()
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": not res.ok,
                    "content": [{"type": "text", "text": text}],
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    async def serve_stdio(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
                continue
            resp = await self.handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp) + "\n")
                sys.stdout.flush()


def main() -> None:
    cfg = load_config()
    sg = SafetyGate(allowed_workspaces=cfg.allowed_workspaces)
    mem = TieredMemoryStore(cfg.memory_db_path)
    audit = AuditLogger(cfg.audit_log_path)
    screen_adapter = create_screen_adapter(cfg.vision_backend)
    perception = CascadedDesktopPerception(
        atspi_adapter=AtspiWaylandTreeAdapter(),
        screen_adapter=screen_adapter,
        max_width=cfg.vision_max_width,
    )
    tools = ToolRegistry(
        allowed_workspaces=cfg.allowed_workspaces,
        safety_gate=sg,
        elevation_adapter=LinuxPolkitAdapter(),
        memory_store=mem,
        max_stdout_bytes=cfg.max_stdout_bytes,
        max_stderr_bytes=cfg.max_stderr_bytes,
        offline_lock_getter=lambda: cfg.offline_only_lock,
        perception=perception,
        gui_input=YdotoolWaylandInputAdapter(),
        gui_control_enabled_getter=lambda: cfg.gui_control_enabled,
        system_actions=FedoraKDEActionsAdapter(screen_adapter=screen_adapter),
    )
    server = LocalMCPServer(tools=tools, audit=audit)
    asyncio.run(server.serve_stdio())


if __name__ == "__main__":
    main()
