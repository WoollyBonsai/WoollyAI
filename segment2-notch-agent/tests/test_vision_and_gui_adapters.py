"""Unit tests for Vision screen capture, GUI input coordinate mapping, and multimodal payloads."""

from __future__ import annotations

import asyncio
import io
import sys
from pathlib import Path

from PIL import Image, ImageDraw

SEG2_DIR = Path(__file__).resolve().parents[1]
if str(SEG2_DIR) not in sys.path:
    sys.path.insert(0, str(SEG2_DIR))

from woolly_agent.adapters.atspi_tree import MockAccessibilityTreeAdapter, UIElement
from woolly_agent.adapters.gui_input import MockGUIInputAdapter, norm_to_pixels
from woolly_agent.adapters.privilege import MockElevationAdapter
from woolly_agent.adapters.screen import MockScreenAdapter, ScreenCaptureAdapter, ScreenFrame
from woolly_agent.agent.tools import ToolRegistry
from woolly_agent.config import load_config
from woolly_agent.llm.llama_client import build_multimodal_user_message
from woolly_agent.memory.store import TieredMemoryStore
from woolly_agent.safety_gate import SafetyGate, SafetyTier
from woolly_agent.vision import CascadedDesktopPerception


def test_screen_and_gui_adapters_with_vram_budget() -> None:
    cfg = load_config()
    assert cfg.vision_enabled is False
    assert cfg.vision_backend == "kwin_dbus"
    assert cfg.gui_control_enabled is True
    assert cfg.gui_control_require_confirm is True
    assert cfg.vision_max_width == 1280
    assert cfg.vram_budget_gb <= 6.0

    screen = MockScreenAdapter(width=2048, height=1152)
    frame = screen.capture_screen(max_width=cfg.vision_max_width)
    assert frame.width == 1280
    assert frame.height == 720
    data_url = frame.to_base64_url()
    assert data_url.startswith("data:image/png;base64,")

    msg = build_multimodal_user_message("Click the Play button", image_data_url=data_url)
    assert msg["role"] == "user"
    assert isinstance(msg["content"], list)
    assert msg["content"][1]["type"] == "image_url"

    px, py = norm_to_pixels(500, 500, 1280, 720)
    assert 635 <= px <= 645
    assert 355 <= py <= 365

    gui = MockGUIInputAdapter()
    gui.click(500, 500, 1280, 720)
    gui.type_text("hello")
    gui.hotkey(["ctrl", "c"])
    assert len(gui.history) == 3
    assert gui.history[0].action == "click"
    assert gui.history[1].detail == "hello"


class _PillowTextScreenAdapter(ScreenCaptureAdapter):
    def __init__(self) -> None:
        img = Image.new("RGB", (640, 240), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.text((80, 90), "SUBMIT QUERY", fill=(0, 0, 0))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        self.png = buf.getvalue()
        self.calls = 0

    def capture_screen(self, max_width: int = 1280) -> ScreenFrame:  # noqa: ARG002
        self.calls += 1
        return ScreenFrame(png_bytes=self.png, width=640, height=240, source_width=640, source_height=240)


def test_cascaded_desktop_perception_and_gui_tools(tmp_path: Path) -> None:
    # 1) Layer 0 AT-SPI sufficiency skips screen capture completely
    rich_elements = [
        UIElement(i, "atspi", "push button", f"Btn {i}", 20 * i, 40, 60, 28)
        for i in range(1, 7)
    ]
    screen_mock = MockScreenAdapter()
    perc_fast = CascadedDesktopPerception(
        atspi_adapter=MockAccessibilityTreeAdapter(elements=rich_elements),
        screen_adapter=screen_mock,
        min_atspi_elements=5,
    )
    snap_fast = perc_fast.observe(mode="auto")
    assert snap_fast.layer_used == "layer0_atspi"
    assert screen_mock.capture_count == 0
    assert len(snap_fast.elements) == 6

    # 2) Sparse AT-SPI falls back to Layer 1 RapidOCR + dhash cache hit
    ocr_screen = _PillowTextScreenAdapter()
    perc_ocr = CascadedDesktopPerception(
        atspi_adapter=MockAccessibilityTreeAdapter(elements=[]),
        screen_adapter=ocr_screen,
        min_atspi_elements=5,
    )
    snap1 = perc_ocr.observe(mode="auto")
    assert snap1.layer_used == "layer0_atspi+layer1_ocr"
    assert snap1.cache_hit is False
    assert any("SUBMIT" in el.label.upper() for el in snap1.elements)

    snap2 = perc_ocr.observe(mode="auto")
    assert snap2.cache_hit is True
    assert len(snap2.elements) == len(snap1.elements)

    # 3) ToolRegistry desktop_observe (Tier 0) + gui_action click_element (Tier 1)
    store = TieredMemoryStore(tmp_path / "gui.db")
    gui_mock = MockGUIInputAdapter()
    enabled_flag = True
    reg = ToolRegistry(
        allowed_workspaces=[tmp_path],
        safety_gate=SafetyGate(allowed_workspaces=[tmp_path]),
        elevation_adapter=MockElevationAdapter(),
        memory_store=store,
        perception=perc_ocr,
        gui_input=gui_mock,
        gui_control_enabled_getter=lambda: enabled_flag,
    )
    obs_args = reg.validate_args("desktop_observe", {"mode": "auto"})
    obs_dec = reg.assess_safety("desktop_observe", obs_args)
    assert obs_dec.tier == SafetyTier.TIER_0_AUTO
    obs_res = asyncio.run(reg.execute("desktop_observe", obs_args, obs_dec))
    assert obs_res.ok is True
    assert "SUBMIT" in obs_res.stdout.upper()

    click_args = reg.validate_args("gui_action", {"action": "click_element", "element_id": 1})
    click_dec = reg.assess_safety("gui_action", click_args)
    assert click_dec.tier == SafetyTier.TIER_1_CONFIRM
    click_res = asyncio.run(reg.execute("gui_action", click_args, click_dec))
    assert click_res.ok is True
    assert len(gui_mock.history) == 1
    assert gui_mock.history[0].action == "click"

    # When gui_control_enabled is False, execution stays blocked safely
    enabled_flag = False
    blocked_res = asyncio.run(reg.execute("gui_action", click_args, click_dec))
    assert blocked_res.ok is False
    store.close()
