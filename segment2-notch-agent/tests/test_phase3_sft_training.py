"""Unit & integration tests for profile indexing, todo/brain tools, trace collection, and QLoRA SFT export."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import zipfile
from pathlib import Path

SEG2_DIR = Path(__file__).resolve().parents[1]
if str(SEG2_DIR) not in sys.path:
    sys.path.insert(0, str(SEG2_DIR))

_sft_spec = importlib.util.spec_from_file_location("seg2_build_sft_dataset", SEG2_DIR / "training" / "build_sft_dataset.py")
assert _sft_spec and _sft_spec.loader
_sft_mod = importlib.util.module_from_spec(_sft_spec)
_sft_spec.loader.exec_module(_sft_mod)
build_sft_bundle = _sft_mod.build_sft_bundle
validate_sft_record = _sft_mod.validate_sft_record

from woolly_agent.a2a.brain_router import BrainRouter
from woolly_agent.adapters.privilege import MockElevationAdapter
from woolly_agent.agent.state_machine import AgentOrchestrator
from woolly_agent.agent.tools import ToolRegistry
from woolly_agent.config import load_config
from woolly_agent.llm.llama_client import AgentActionPlan, MockLLMClient
from woolly_agent.memory.audit import AuditLogger
from woolly_agent.memory.profiler import USER_SECTION_MARKER, write_and_index_profile
from woolly_agent.memory.store import TieredMemoryStore
from woolly_agent.memory.traces import TraceRecorder
from woolly_agent.safety_gate import SafetyGate, SafetyTier


def test_trace_recorder_and_sft_bundle_export(tmp_path: Path) -> None:
    cfg = load_config()
    assert "Ehehe" in cfg.tts_startup_greeting

    mem = TieredMemoryStore(tmp_path / "mem.db")
    audit = AuditLogger(tmp_path / "audit.jsonl")
    traces = TraceRecorder(tmp_path / "traces.jsonl")
    sg = SafetyGate(allowed_workspaces=[tmp_path])
    tools = ToolRegistry(
        allowed_workspaces=[tmp_path],
        safety_gate=sg,
        elevation_adapter=MockElevationAdapter(),
        memory_store=mem,
    )

    llm_ok = MockLLMClient([
        AgentActionPlan(action="tool_call", tool_name="system_monitor", arguments_json="{}"),
        AgentActionPlan(action="final_answer", final_markdown="18.5 GB RAM free!"),
    ])
    orch = AgentOrchestrator(
        llm=llm_ok,
        tools=tools,
        memory=mem,
        audit=audit,
        trace_recorder=traces,
    )
    res_ok = asyncio.run(orch.run_turn("check free RAM"))
    assert "18.5 GB" in res_ok.markdown
    recorded_lines = traces.trace_path.read_text(encoding="utf-8").splitlines()
    assert len(recorded_lines) == 1
    assert validate_sft_record(json.loads(recorded_lines[0]))

    async def _deny_all(_payload: dict) -> bool:
        return False

    llm_deny = MockLLMClient([
        AgentActionPlan(action="tool_call", tool_name="shell_exec", arguments_json='{"command": "sudo rm -rf /tmp/x"}'),
        AgentActionPlan(action="final_answer", final_markdown="Denied by user."),
    ])
    orch_deny = AgentOrchestrator(
        llm=llm_deny,
        tools=tools,
        memory=mem,
        audit=audit,
        on_confirm=_deny_all,
        trace_recorder=traces,
    )
    asyncio.run(orch_deny.run_turn("delete temp"))
    assert len(traces.trace_path.read_text(encoding="utf-8").splitlines()) == 1

    # Profile generation + custom user edit preservation
    md_p = tmp_path / "user_profile.md"
    js_p = tmp_path / "system_profile.json"
    write_and_index_profile(SEG2_DIR.parent, mem, profile_md_path=md_p, profile_json_path=js_p)
    assert md_p.is_file() and js_p.is_file()
    md_p.write_text(md_p.read_text() + "- Custom user fact: Loves dark matcha.\n", encoding="utf-8")
    write_and_index_profile(SEG2_DIR.parent, mem, profile_md_path=md_p, profile_json_path=js_p)
    assert "Loves dark matcha" in md_p.read_text()
    assert len(mem.search("matcha", kind="workspace")) >= 1

    out_dir = tmp_path / "sft_out"
    out_zip = tmp_path / "woolly_kaggle_qwen_bundle.zip"
    report = build_sft_bundle(traces.trace_path, out_dir, out_zip, val_ratio=0.15, profile_json=js_p)
    assert report["seed_examples"] >= 14
    assert report["profile_examples"] >= 3
    assert report["trace_examples"] == 1
    assert out_zip.is_file()

    with zipfile.ZipFile(out_zip, "r") as zf:
        assert {"train.jsonl", "val.jsonl"}.issubset(set(zf.namelist()))
    mem.close()


def test_todo_clock_battery_and_two_way_brain_lock(tmp_path: Path) -> None:
    mem = TieredMemoryStore(tmp_path / "todo_brain.db")
    sg = SafetyGate(allowed_workspaces=[tmp_path])
    offline_flag = True
    router = BrainRouter(workspace=tmp_path, offline_lock_getter=lambda: offline_flag)
    reg = ToolRegistry(
        allowed_workspaces=[tmp_path],
        safety_gate=sg,
        elevation_adapter=MockElevationAdapter(),
        memory_store=mem,
        offline_lock_getter=lambda: offline_flag,
        brain_router=router,
    )

    # 1) To-Do lifecycle: add -> list -> complete -> delete
    a1 = reg.validate_args("todo_manage", {"action": "add", "title": "Test agy two-way", "priority": "high"})
    r1 = asyncio.run(reg.execute("todo_manage", a1, reg.assess_safety("todo_manage", a1)))
    assert r1.ok is True
    todo_id = json.loads(r1.stdout)["added"]["id"]

    a2 = reg.validate_args("todo_manage", {"action": "list"})
    r2 = asyncio.run(reg.execute("todo_manage", a2, reg.assess_safety("todo_manage", a2)))
    assert "Test agy two-way" in r2.stdout

    a3 = reg.validate_args("todo_manage", {"action": "complete", "todo_id": todo_id})
    r3 = asyncio.run(reg.execute("todo_manage", a3, reg.assess_safety("todo_manage", a3)))
    assert r3.ok is True and "Completed" in r3.stdout

    a4 = reg.validate_args("todo_manage", {"action": "delete", "todo_id": todo_id})
    r4 = asyncio.run(reg.execute("todo_manage", a4, reg.assess_safety("todo_manage", a4)))
    assert r4.ok is True

    # 2) system_monitor includes local_datetime
    sm_args = reg.validate_args("system_monitor", {})
    sm_res = asyncio.run(reg.execute("system_monitor", sm_args, reg.assess_safety("system_monitor", sm_args)))
    assert sm_res.ok is True
    sm_json = json.loads(sm_res.stdout)
    assert "local_datetime" in sm_json

    # 3) ask_brain strictly blocked when offline_only_lock=True
    ab_args = reg.validate_args("ask_brain", {"task": "refactor module", "provider": "agy_cli"})
    ab_dec = reg.assess_safety("ask_brain", ab_args)
    assert ab_dec.tier == SafetyTier.TIER_0_AUTO
    ab_res = asyncio.run(reg.execute("ask_brain", ab_args, ab_dec))
    assert ab_res.ok is False
    assert "offline_only_lock=true" in ab_res.stderr

    # Unlocked -> requires Tier 1 confirm in UI
    offline_flag = False
    ab_dec2 = reg.assess_safety("ask_brain", ab_args)
    assert ab_dec2.tier == SafetyTier.TIER_1_CONFIRM
    mem.close()
