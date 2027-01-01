"""OS-agnostic accessibility tree & clipboard Layer 0 desktop perception adapter."""

from __future__ import annotations

import shutil
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(slots=True)
class UIElement:
    element_id: int
    source: str  # "atspi" | "ocr" | "vlm"
    role: str
    label: str
    x: int
    y: int
    width: int
    height: int
    focused: bool = False
    editable: bool = False

    def center_pixels(self) -> tuple[int, int]:
        return self.x + max(1, self.width) // 2, self.y + max(1, self.height) // 2

    def center_norm(self, screen_width: int, screen_height: int) -> tuple[int, int]:
        cx, cy = self.center_pixels()
        nx = max(0, min(1000, round((cx / max(1, screen_width - 1)) * 1000)))
        ny = max(0, min(1000, round((cy / max(1, screen_height - 1)) * 1000)))
        return nx, ny


@dataclass(slots=True)
class DesktopSnapshot:
    active_app: str = ""
    active_window: str = ""
    screen_width: int = 1280
    screen_height: int = 720
    physical_width: int = 1280
    physical_height: int = 720
    elements: list[UIElement] = field(default_factory=list)
    clipboard_preview: str = ""
    elapsed_ms: float = 0.0
    layer_used: str = "layer0_atspi"
    cache_hit: bool = False

    def get_element(self, element_id: int) -> UIElement | None:
        for el in self.elements:
            if el.element_id == element_id:
                return el
        return None

    def to_compact_prompt(self, max_elements: int = 45) -> str:
        header = (
            f"Desktop ({self.layer_used}, {self.elapsed_ms:.0f}ms"
            f"{', cached' if self.cache_hit else ''}): "
            f"app='{self.active_app or 'unknown'}', window='{self.active_window or 'unknown'}', "
            f"frame={self.screen_width}x{self.screen_height}, screen={self.physical_width}x{self.physical_height}"
        )
        lines = [header]
        if self.clipboard_preview:
            lines.append(f"Clipboard: {self.clipboard_preview[:160]!r}")
        if not self.elements:
            lines.append("Elements: (none detected)")
            return "\n".join(lines)
        lines.append("Elements:")
        for el in self.elements[:max_elements]:
            cx, cy = el.center_pixels()
            flags = []
            if el.focused:
                flags.append("focused")
            if el.editable:
                flags.append("editable")
            flag_str = f" [{','.join(flags)}]" if flags else ""
            lines.append(f"[{el.element_id}] ({el.source}:{el.role}) \"{el.label[:70]}\" @({cx},{cy}){flag_str}")
        if len(self.elements) > max_elements:
            lines.append(f"... +{len(self.elements) - max_elements} more elements")
        return "\n".join(lines)


class AccessibilityTreeAdapter(ABC):
    @abstractmethod
    def read_tree(self, max_elements: int = 60, max_depth: int = 9) -> DesktopSnapshot:
        raise NotImplementedError


def _read_wayland_clipboard(max_chars: int = 200) -> str:
    wl_paste = shutil.which("wl-paste")
    if not wl_paste:
        return ""
    try:
        out = subprocess.check_output(
            [wl_paste, "-n", "--type", "text/plain"],
            timeout=0.4,
            stderr=subprocess.DEVNULL,
        )
        return out.decode("utf-8", errors="ignore").strip()[:max_chars]
    except Exception:
        return ""


class AtspiWaylandTreeAdapter(AccessibilityTreeAdapter):
    """Fedora KDE / Linux Layer 0 accessibility tree reader via `gi.repository.Atspi`."""

    INTERACTIVE_ROLES = frozenset({
        "push button", "toggle button", "check box", "radio button",
        "text", "entry", "password text", "combo box", "menu item",
        "page tab", "link", "list item", "icon", "slider", "spin button",
        "document web", "label", "heading",
    })

    def read_tree(self, max_elements: int = 60, max_depth: int = 9) -> DesktopSnapshot:
        t0 = time.monotonic()
        elements: list[UIElement] = []
        active_app = ""
        active_win = ""

        try:
            import gi

            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi

            desktop = Atspi.get_desktop(0)
            app_count = desktop.get_child_count()
            candidate_windows = []

            for i in range(app_count):
                app = desktop.get_child_at_index(i)
                if not app:
                    continue
                app_name = app.get_name() or ""
                for j in range(app.get_child_count()):
                    win = app.get_child_at_index(j)
                    if not win:
                        continue
                    try:
                        st = win.get_state_set()
                        is_active = bool(st and (st.contains(Atspi.StateType.ACTIVE) or st.contains(Atspi.StateType.FOCUSED)))
                    except Exception:
                        is_active = False
                    candidate_windows.append((1 if is_active else 0, app_name, win))

            candidate_windows.sort(key=lambda item: item[0], reverse=True)
            if candidate_windows:
                _, active_app, top_win = candidate_windows[0]
                active_win = top_win.get_name() or ""

                def _walk(node, depth: int) -> None:
                    if len(elements) >= max_elements or depth > max_depth or node is None:
                        return
                    try:
                        role_name = node.get_role_name() or ""
                        name = (node.get_name() or "").strip()
                        st = node.get_state_set()
                        visible = bool(st and st.contains(Atspi.StateType.VISIBLE))
                        if visible and name and role_name in self.INTERACTIVE_ROLES:
                            comp = node.get_component_iface()
                            if comp is not None:
                                rect = comp.get_extents(Atspi.CoordType.SCREEN)
                                if rect.width > 2 and rect.height > 2:
                                    focused = bool(st.contains(Atspi.StateType.FOCUSED))
                                    editable = bool(st.contains(Atspi.StateType.EDITABLE))
                                    elements.append(
                                        UIElement(
                                            element_id=len(elements) + 1,
                                            source="atspi",
                                            role=role_name,
                                            label=name[:90],
                                            x=int(rect.x),
                                            y=int(rect.y),
                                            width=int(rect.width),
                                            height=int(rect.height),
                                            focused=focused,
                                            editable=editable,
                                        )
                                    )
                        child_n = min(node.get_child_count(), 40)
                        for idx in range(child_n):
                            if len(elements) >= max_elements:
                                break
                            _walk(node.get_child_at_index(idx), depth + 1)
                    except Exception:
                        return

                _walk(top_win, 0)
        except Exception:
            pass

        elapsed = (time.monotonic() - t0) * 1000.0
        return DesktopSnapshot(
            active_app=active_app,
            active_window=active_win,
            elements=elements,
            clipboard_preview=_read_wayland_clipboard(),
            elapsed_ms=elapsed,
            layer_used="layer0_atspi",
        )


class MockAccessibilityTreeAdapter(AccessibilityTreeAdapter):
    """Deterministic Layer 0 accessibility mock for tests."""

    def __init__(
        self,
        active_app: str = "Firefox",
        active_window: str = "Woolly Docs",
        elements: list[UIElement] | None = None,
    ) -> None:
        self.active_app = active_app
        self.active_window = active_window
        self.elements = elements if elements is not None else []
        self.calls = 0

    def read_tree(self, max_elements: int = 60, max_depth: int = 9) -> DesktopSnapshot:  # noqa: ARG002
        self.calls += 1
        return DesktopSnapshot(
            active_app=self.active_app,
            active_window=self.active_window,
            elements=list(self.elements[:max_elements]),
            elapsed_ms=2.0,
            layer_used="layer0_atspi",
        )
