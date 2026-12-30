"""OS-agnostic virtual keyboard & mouse input adapter for active GUI automation."""

from __future__ import annotations

import shutil
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(slots=True)
class GUIActionRecord:
    action: str
    detail: str


def norm_to_pixels(norm_x: int, norm_y: int, screen_width: int, screen_height: int) -> tuple[int, int]:
    """Convert Qwen-VL normalized [0..1000] coordinates into pixel coordinates."""
    nx = max(0, min(1000, int(norm_x)))
    ny = max(0, min(1000, int(norm_y)))
    px = round((nx / 1000.0) * max(1, screen_width - 1))
    py = round((ny / 1000.0) * max(1, screen_height - 1))
    return px, py


class GUIInputAdapter(ABC):
    @abstractmethod
    def click(self, norm_x: int, norm_y: int, screen_width: int, screen_height: int, button: str = "left") -> None:
        raise NotImplementedError

    @abstractmethod
    def type_text(self, text: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def hotkey(self, keys: list[str]) -> None:
        raise NotImplementedError


class YdotoolWaylandInputAdapter(GUIInputAdapter):
    """Fedora Wayland input adapter backed by `ydotool` (`/dev/uinput`)."""

    BUTTON_CODES = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}

    def __init__(self, ydotool_bin: str | None = None) -> None:
        self.ydotool_bin = ydotool_bin or shutil.which("ydotool") or "/usr/bin/ydotool"

    def click(self, norm_x: int, norm_y: int, screen_width: int, screen_height: int, button: str = "left") -> None:
        px, py = norm_to_pixels(norm_x, norm_y, screen_width, screen_height)
        code = self.BUTTON_CODES.get(button, "0xC0")
        subprocess.run([self.ydotool_bin, "mousemove", "--absolute", "-x", str(px), "-y", str(py)], check=True)
        subprocess.run([self.ydotool_bin, "click", code], check=True)

    def type_text(self, text: str) -> None:
        subprocess.run([self.ydotool_bin, "type", "--", text], check=True)

    def hotkey(self, keys: list[str]) -> None:
        subprocess.run([self.ydotool_bin, "key", *keys], check=True)


class MockGUIInputAdapter(GUIInputAdapter):
    """Records GUI actions deterministically for unit tests without touching real mouse/keyboard."""

    def __init__(self) -> None:
        self.history: list[GUIActionRecord] = []

    def click(self, norm_x: int, norm_y: int, screen_width: int, screen_height: int, button: str = "left") -> None:
        px, py = norm_to_pixels(norm_x, norm_y, screen_width, screen_height)
        self.history.append(GUIActionRecord("click", f"{button}@({px},{py})"))

    def type_text(self, text: str) -> None:
        self.history.append(GUIActionRecord("type", text))

    def hotkey(self, keys: list[str]) -> None:
        self.history.append(GUIActionRecord("hotkey", "+".join(keys)))
