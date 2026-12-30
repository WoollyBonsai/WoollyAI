"""Unit tests for Vision screen capture, GUI input coordinate mapping, and multimodal payloads."""

from __future__ import annotations

import sys
from pathlib import Path

SEG2_DIR = Path(__file__).resolve().parents[1]
if str(SEG2_DIR) not in sys.path:
    sys.path.insert(0, str(SEG2_DIR))

from woolly_agent.adapters.gui_input import MockGUIInputAdapter, norm_to_pixels
from woolly_agent.adapters.screen import MockScreenAdapter
from woolly_agent.config import load_config
from woolly_agent.llm.llama_client import build_multimodal_user_message


def test_screen_and_gui_adapters_with_vram_budget() -> None:
    cfg = load_config()
    assert cfg.vision_enabled is False
    assert cfg.gui_control_enabled is False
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
