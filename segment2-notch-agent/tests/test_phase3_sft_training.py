"""Unit & integration tests for Segment 2 trace collection and QLoRA SFT dataset export."""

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
from woolly_agent.adapters.privilege import MockElevationAdapter
from woolly_agent.agent.state_machine import AgentOrchestrator
from woolly_agent.agent.tools import ToolRegistry
from woolly_agent.config import load_config
from woolly_agent.llm.llama_client import AgentActionPlan, MockLLMClient
from woolly_agent.memory.audit import AuditLogger
from woolly_agent.memory.store import TieredMemoryStore
from woolly_agent.memory.traces import TraceRecorder
from woolly_agent.safety_gate import SafetyGate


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

    # Run a clean turn -> trace MUST be recorded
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
    assert traces.trace_path.is_file()
    recorded_lines = traces.trace_path.read_text(encoding="utf-8").splitlines()
    assert len(recorded_lines) == 1
    assert validate_sft_record(json.loads(recorded_lines[0]))

    # Denied turn MUST NOT pollute verified training traces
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

    # Export Kaggle SFT zip bundle combining seed examples + verified live trace
    out_dir = tmp_path / "sft_out"
    out_zip = tmp_path / "woolly_kaggle_qwen_bundle.zip"
    report = build_sft_bundle(traces.trace_path, out_dir, out_zip, val_ratio=0.15)
    assert report["seed_examples"] >= 10
    assert report["trace_examples"] == 1
    assert report["train_count"] >= 8
    assert report["val_count"] >= 1
    assert out_zip.is_file()

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())
        assert {"train.jsonl", "val.jsonl"}.issubset(names)
    mem.close()
