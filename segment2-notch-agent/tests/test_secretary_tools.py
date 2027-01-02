"""Tests for Virtual Secretary / Intern tools, DOCX extraction, scroll HID, and expanded SFT dataset."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SFT_SPEC = importlib.util.spec_from_file_location("seg2_build_sft_dataset", ROOT / "training" / "build_sft_dataset.py")
assert _SFT_SPEC is not None and _SFT_SPEC.loader is not None
_sft_mod = importlib.util.module_from_spec(_SFT_SPEC)
_SFT_SPEC.loader.exec_module(_sft_mod)
curated_seed_examples = _sft_mod.curated_seed_examples
validate_sft_record = _sft_mod.validate_sft_record
from woolly_agent.adapters.gui_input import MockGUIInputAdapter
from woolly_agent.adapters.privilege import MockElevationAdapter
from woolly_agent.adapters.system_actions import MockSystemActionsAdapter, extract_docx_text
from woolly_agent.agent.tools import ToolRegistry
from woolly_agent.memory.store import TieredMemoryStore
from woolly_agent.safety_gate import SafetyGate, SafetyTier


def _make_registry(tmp_path: Path, gui_enabled: bool = True) -> tuple[ToolRegistry, MockSystemActionsAdapter, MockGUIInputAdapter]:
    mem = TieredMemoryStore(tmp_path / "mem.db")
    sys_act = MockSystemActionsAdapter()
    gui = MockGUIInputAdapter()
    reg = ToolRegistry(
        allowed_workspaces=[tmp_path],
        safety_gate=SafetyGate([tmp_path]),
        elevation_adapter=MockElevationAdapter(),
        memory_store=mem,
        gui_input=gui,
        gui_control_enabled_getter=lambda: gui_enabled,
        system_actions=sys_act,
    )
    return reg, sys_act, gui


def test_extract_docx_text(tmp_path: Path) -> None:
    docx_path = tmp_path / "memo.docx"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Hello Woolly Secretary</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Second line item</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(docx_path, "w") as zf:
        zf.writestr("word/document.xml", xml)

    extracted = extract_docx_text(docx_path)
    assert "Hello Woolly Secretary" in extracted
    assert "Second line item" in extracted


def _assess_and_exec(reg: ToolRegistry, name: str, raw_args: dict) -> tuple[object, object]:
    parsed = reg.validate_args(name, raw_args)
    decision = reg.assess_safety(name, parsed)
    res = asyncio.run(reg.execute(name, parsed, decision))
    return decision, res


def test_screenshot_open_and_scroll(tmp_path: Path) -> None:
    reg, sys_act, gui = _make_registry(tmp_path, gui_enabled=True)

    d_shot, res_shot = _assess_and_exec(reg, "screenshot_capture", {"copy_to_clipboard": True})
    assert d_shot.tier == SafetyTier.TIER_0_AUTO
    assert res_shot.ok
    assert "mock_shot.png" in res_shot.stdout
    assert sys_act.calls[-1][0] == "screenshot"

    d_app, res_app = _assess_and_exec(reg, "open_item", {"target": "google-chrome", "kind": "app"})
    assert d_app.tier == SafetyTier.TIER_0_AUTO
    assert res_app.ok

    d_url = reg.assess_safety("open_item", reg.validate_args("open_item", {"target": "https://mail.google.com", "kind": "url"}))
    assert d_url.tier == SafetyTier.TIER_1_CONFIRM

    d_scroll, res_scroll = _assess_and_exec(reg, "gui_action", {"action": "scroll", "scroll_y": -5})
    assert d_scroll.tier == SafetyTier.TIER_1_CONFIRM
    assert res_scroll.ok
    assert gui.history[-1].action == "scroll"
    assert gui.history[-1].detail == "-5"


def test_read_document_safety_and_execution(tmp_path: Path) -> None:
    reg, _, _ = _make_registry(tmp_path)
    doc = tmp_path / "notes.txt"
    doc.write_text("agenda item 1", encoding="utf-8")

    d_safe, res = _assess_and_exec(reg, "read_document", {"path": str(doc)})
    assert d_safe.tier == SafetyTier.TIER_0_AUTO
    assert res.ok
    assert "agenda item 1" in res.stdout

    d_secret = reg.assess_safety("read_document", reg.validate_args("read_document", {"path": str(Path.home() / ".ssh" / "id_ed25519")}))
    assert d_secret.tier == SafetyTier.TIER_2_CRITICAL

    d_ext = reg.assess_safety("read_document", reg.validate_args("read_document", {"path": "/var/log/boot.log"}))
    assert d_ext.tier == SafetyTier.TIER_1_CONFIRM


def test_print_and_power_safety_tiers(tmp_path: Path) -> None:
    reg, sys_act, _ = _make_registry(tmp_path)

    d_pstat = reg.assess_safety("print_manage", reg.validate_args("print_manage", {"action": "status"}))
    assert d_pstat.tier == SafetyTier.TIER_0_AUTO

    d_print, res_print = _assess_and_exec(reg, "print_manage", {
        "action": "print_file",
        "file_path": str(tmp_path / "doc.pdf"),
        "printer": "HP_LaserJet_1020",
        "copies": 2,
    })
    assert d_print.tier == SafetyTier.TIER_1_CONFIRM
    assert res_print.ok
    assert sys_act.calls[-1][0] == "print_manage"

    d_pwr_get = reg.assess_safety("power_manage", reg.validate_args("power_manage", {"action": "get"}))
    assert d_pwr_get.tier == SafetyTier.TIER_0_AUTO

    d_pwr_set, res_pwr = _assess_and_exec(reg, "power_manage", {"action": "set_profile", "profile": "performance"})
    assert d_pwr_set.tier == SafetyTier.TIER_1_CONFIRM
    assert res_pwr.ok


def test_curated_sft_examples_validate() -> None:
    seeds = curated_seed_examples()
    assert len(seeds) >= 55
    for rec in seeds:
        assert validate_sft_record(rec)


def test_woolai_notebook_cells_parse() -> None:
    import ast
    import json

    nb_path = ROOT / "training" / "WoolAI.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    code_cells = [c for c in nb["cells"] if c["cell_type"] == "code"]
    assert len(code_cells) >= 10
    for cell in code_cells:
        lines = [line for line in cell["source"] if not line.lstrip().startswith("!")]
        ast.parse("".join(lines))
