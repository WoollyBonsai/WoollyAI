"""Integration tests for AgentOrchestrator state machine, Safety Gate, loops, and Brain lock."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

SEG2_DIR = Path(__file__).resolve().parents[1]
if str(SEG2_DIR) not in sys.path:
    sys.path.insert(0, str(SEG2_DIR))

from woolly_agent.adapters.privilege import MockElevationAdapter
from woolly_agent.agent.state_machine import AgentOrchestrator
from woolly_agent.agent.tools import ToolRegistry
from woolly_agent.llm.llama_client import AgentActionPlan, MockLLMClient
from woolly_agent.memory.audit import AuditLogger
from woolly_agent.memory.store import TieredMemoryStore
from woolly_agent.safety_gate import SafetyGate


def _make_orchestrator(tmp_path: Path, plans: list[AgentActionPlan], offline_lock: bool = True, on_confirm=None, on_brain=None):
    mem = TieredMemoryStore(tmp_path / "mem.db")
    audit = AuditLogger(tmp_path / "audit.jsonl")
    sg = SafetyGate(allowed_workspaces=[tmp_path])
    elev = MockElevationAdapter(stdout="check-update ok")
    tools = ToolRegistry(
        allowed_workspaces=[tmp_path],
        safety_gate=sg,
        elevation_adapter=elev,
        memory_store=mem,
        max_stdout_bytes=200,
    )
    llm = MockLLMClient(plans)
    orch = AgentOrchestrator(
        llm=llm,
        tools=tools,
        memory=mem,
        audit=audit,
        max_steps=6,
        offline_only_lock=offline_lock,
        consecutive_failures_trigger=2,
        on_confirm=on_confirm,
        on_brain_escalate=on_brain,
    )
    return orch, elev, audit, mem


def test_tier0_auto_run_and_grounded_answer(tmp_path: Path) -> None:
    plans = [
        AgentActionPlan(
            action="tool_call",
            tool_name="shell_exec",
            arguments_json='{"command": "echo hello_woolly"}',
        ),
        AgentActionPlan(action="final_answer", final_markdown="Output was `hello_woolly`."),
    ]
    orch, _elev, audit, mem = _make_orchestrator(tmp_path, plans)
    res = asyncio.run(orch.run_turn("say hello"))
    assert "hello_woolly" in res.markdown
    assert res.tools_used[0]["exit_code"] == 0
    assert "SAFETY_GATE" not in res.state_history
    assert audit.log_path.is_file()
    mem.close()


def test_tier2_denial_never_executes_and_reports_honestly(tmp_path: Path) -> None:
    prompts_seen: list[dict] = []

    async def deny_all(payload: dict) -> bool:
        prompts_seen.append(payload)
        return False

    plans = [
        AgentActionPlan(
            action="tool_call",
            tool_name="shell_exec",
            arguments_json='{"command": "sudo dnf check-update"}',
        ),
        AgentActionPlan(action="final_answer", final_markdown="Denied by user, so nothing ran."),
    ]
    orch, elev, audit, mem = _make_orchestrator(tmp_path, plans, on_confirm=deny_all)
    res = asyncio.run(orch.run_turn("check fedora updates"))
    assert len(prompts_seen) == 1
    assert prompts_seen[0]["tier"] == 2
    assert elev.invocations == []
    assert res.tools_used[0]["denied"] is True
    audit_lines = [json.loads(ln) for ln in audit.log_path.read_text().splitlines()]
    assert any(e["event"] == "safety_decision" and e["approved"] is False for e in audit_lines)
    mem.close()


def test_tier2_approved_uses_elevation_adapter(tmp_path: Path) -> None:
    async def approve_all(_payload: dict) -> bool:
        return True

    plans = [
        AgentActionPlan(
            action="tool_call",
            tool_name="shell_exec",
            arguments_json='{"command": "sudo dnf check-update"}',
        ),
        AgentActionPlan(action="final_answer", final_markdown="Checked updates via pkexec."),
    ]
    orch, elev, _audit, mem = _make_orchestrator(tmp_path, plans, on_confirm=approve_all)
    res = asyncio.run(orch.run_turn("check fedora updates"))
    assert len(elev.invocations) == 1
    assert elev.invocations[0][0] == ["dnf", "check-update"]
    assert res.tools_used[0]["exit_code"] == 0
    mem.close()


def test_loop_breaker_and_offline_brain_lock(tmp_path: Path) -> None:
    # Identical repeated call triggers loop breaker
    dup_plan = AgentActionPlan(action="tool_call", tool_name="system_monitor", arguments_json="{}")
    orch, _elev, _audit, mem = _make_orchestrator(tmp_path, [dup_plan, dup_plan])
    res = asyncio.run(orch.run_turn("monitor"))
    assert "Loop breaker" in res.markdown
    mem.close()

    # Consecutive failures with offline_only_lock=True must NEVER call on_brain
    brain_called = False

    async def fake_brain(_p: str, _err: str) -> str:
        nonlocal brain_called
        brain_called = True
        return "brain result"

    async def approve(_payload: dict) -> bool:
        return True

    fail_plans = [
        AgentActionPlan(action="tool_call", tool_name="fs_read", arguments_json='{"path": "missing_1.txt"}'),
        AgentActionPlan(action="tool_call", tool_name="fs_read", arguments_json='{"path": "missing_2.txt"}'),
        AgentActionPlan(action="final_answer", final_markdown="Both files missing."),
    ]
    orch_locked, _e, _a, mem2 = _make_orchestrator(
        tmp_path, fail_plans, offline_lock=True, on_confirm=approve, on_brain=fake_brain
    )
    asyncio.run(orch_locked.run_turn("read missing files"))
    assert brain_called is False
    mem2.close()

    # With offline_only_lock=False and explicit approval, Brain escalation runs
    orch_unlocked, _e, _a, mem3 = _make_orchestrator(
        tmp_path, fail_plans, offline_lock=False, on_confirm=approve, on_brain=fake_brain
    )
    res_esc = asyncio.run(orch_unlocked.run_turn("read missing files"))
    assert brain_called is True
    assert res_esc.escalated_to_brain is True
    assert res_esc.markdown == "brain result"
    mem3.close()
