"""Integration tests for built-in MCP server/client, Claude Code bridge lock, and A2A protocol."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from fastapi.testclient import TestClient

SEG2_DIR = Path(__file__).resolve().parents[1]
if str(SEG2_DIR) not in sys.path:
    sys.path.insert(0, str(SEG2_DIR))

from woolly_agent.a2a.server import A2ABrainClient, create_a2a_app
from woolly_agent.adapters.privilege import MockElevationAdapter
from woolly_agent.agent.state_machine import AgentOrchestrator
from woolly_agent.agent.tools import ToolRegistry
from woolly_agent.config import AgentConfig
from woolly_agent.llm.llama_client import AgentActionPlan, MockLLMClient
from woolly_agent.mcp_bridge.client import MCPServerSpec, MCPStdioClient
from woolly_agent.mcp_bridge.server import LocalMCPServer
from woolly_agent.memory.audit import AuditLogger
from woolly_agent.memory.store import TieredMemoryStore
from woolly_agent.safety_gate import SafetyGate, SafetyTier


def test_local_mcp_server_enforces_safety_gate(tmp_path: Path) -> None:
    mem = TieredMemoryStore(tmp_path / "m.db")
    audit = AuditLogger(tmp_path / "audit.jsonl")
    sg = SafetyGate(allowed_workspaces=[tmp_path])
    tools = ToolRegistry([tmp_path], sg, MockElevationAdapter(), mem)
    srv = LocalMCPServer(tools=tools, audit=audit, approval_hook=None)

    # Tier 0 command runs
    resp0 = asyncio.run(srv.handle_request({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "shell_exec", "arguments": {"command": "pwd"}},
    }))
    assert resp0["result"]["isError"] is False
    assert str(tmp_path) in resp0["result"]["content"][0]["text"]

    # Tier 2 command MUST be blocked without explicit approval
    resp2 = asyncio.run(srv.handle_request({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "shell_exec", "arguments": {"command": "sudo rm -rf /"}},
    }))
    assert resp2["result"]["isError"] is True
    assert "BLOCKED by Woolly SafetyGate" in resp2["result"]["content"][0]["text"]
    mem.close()


def test_mcp_stdio_client_and_offline_lock(tmp_path: Path) -> None:
    # 1. Spawn built-in MCP server over real stdio subprocess
    spec = MCPServerSpec(
        name="woolly-local-hand",
        command=sys.executable,
        args=["-m", "woolly_agent.mcp_bridge.server"],
        cwd=str(SEG2_DIR),
        requires_brain_escalation=False,
    )

    async def _run() -> None:
        async with MCPStdioClient(spec, offline_only_lock=True) as client:
            tools = await client.list_tools()
            names = {t["name"] for t in tools}
            assert {"shell_exec", "fs_read", "system_monitor"}.issubset(names)
            res = await client.call_tool("system_monitor", {})
            assert res["isError"] is False

    asyncio.run(_run())

    # 2. Verify external Claude Code MCP bridge is blocked when offline_only_lock=True
    claude_spec = MCPServerSpec(
        name="claude-code",
        command="claude",
        args=["mcp", "serve"],
        requires_brain_escalation=True,
    )
    locked_client = MCPStdioClient(claude_spec, offline_only_lock=True)
    try:
        asyncio.run(locked_client.connect())
        assert False, "Should have blocked external MCP server while offline_only_lock=True"
    except PermissionError as exc:
        assert "offline_only_lock" in str(exc)


def test_a2a_agent_card_and_task_lifecycle(tmp_path: Path) -> None:
    cfg = AgentConfig(repo_root=SEG2_DIR.parent, allowed_workspaces=[tmp_path])
    mem = TieredMemoryStore(tmp_path / "m.db")
    audit = AuditLogger(tmp_path / "audit.jsonl")
    sg = SafetyGate(allowed_workspaces=[tmp_path])
    tools = ToolRegistry([tmp_path], sg, MockElevationAdapter(), mem)
    llm = MockLLMClient([
        AgentActionPlan(action="tool_call", tool_name="system_monitor", arguments_json="{}"),
        AgentActionPlan(action="final_answer", final_markdown="A2A task completed cleanly."),
    ])
    orch = AgentOrchestrator(llm=llm, tools=tools, memory=mem, audit=audit, offline_only_lock=True)
    app = create_a2a_app(cfg, orch)

    with TestClient(app) as client:
        card = client.get("/.well-known/agent-card.json")
        assert card.status_code == 200
        assert card.json()["name"] == "Woolly Local Hand"

        task_res = client.post("/a2a/tasks", json={"prompt": "check disk"})
        assert task_res.status_code == 200
        data = task_res.json()
        assert data["state"] == "completed"
        assert "A2A task completed cleanly." in data["result_markdown"]

        fetched = client.get(f"/a2a/tasks/{data['task_id']}")
        assert fetched.status_code == 200
        assert fetched.json()["task_id"] == data["task_id"]

    # Verify A2ABrainClient respects offline_only_lock
    brain = A2ABrainClient("http://127.0.0.1:8790", offline_only_lock=True)
    try:
        asyncio.run(brain.escalate_task("help", "failed"))
        assert False, "Expected PermissionError when offline_only_lock=True"
    except PermissionError:
        pass
    mem.close()


def test_external_mcp_call_tool_and_offline_lock(tmp_path: Path) -> None:
    mem = TieredMemoryStore(tmp_path / "ext_mcp.db")
    sg = SafetyGate(allowed_workspaces=[tmp_path])
    specs = {
        "woolly-local-hand": MCPServerSpec(
            name="woolly-local-hand",
            command=sys.executable,
            args=["-m", "woolly_agent.mcp_bridge.server"],
            cwd=str(SEG2_DIR),
            enabled=True,
            requires_brain_escalation=False,
        ),
        "claude-code": MCPServerSpec(
            name="claude-code",
            command="claude",
            args=["mcp", "serve"],
            enabled=True,
            requires_brain_escalation=True,
        ),
    }
    offline_flag = True
    reg = ToolRegistry(
        allowed_workspaces=[tmp_path],
        safety_gate=sg,
        elevation_adapter=MockElevationAdapter(),
        memory_store=mem,
        offline_lock_getter=lambda: offline_flag,
        external_mcp_servers=specs,
    )
    ok_args = reg.validate_args(
        "external_mcp_call",
        {"server_name": "woolly-local-hand", "tool_name": "system_monitor", "arguments": {}},
    )
    ok_dec = reg.assess_safety("external_mcp_call", ok_args)
    assert ok_dec.tier == SafetyTier.TIER_1_CONFIRM
    res = asyncio.run(reg.execute("external_mcp_call", ok_args, ok_dec))
    assert res.ok is True
    assert "ram_total_gb" in res.stdout or "disk_free_gb" in res.stdout

    blocked_args = reg.validate_args(
        "external_mcp_call",
        {"server_name": "claude-code", "tool_name": "read", "arguments": {}},
    )
    blocked_dec = reg.assess_safety("external_mcp_call", blocked_args)
    assert blocked_dec.tier == SafetyTier.TIER_0_AUTO
    blocked_res = asyncio.run(reg.execute("external_mcp_call", blocked_args, blocked_dec))
    assert blocked_res.ok is False
    assert "offline_only_lock=True" in blocked_res.stderr
    mem.close()
