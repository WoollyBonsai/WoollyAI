"""Cascaded Layer 0 (AT-SPI) + Layer 1 (RapidOCR ONNX + frame-diff cache) perception engine."""

from __future__ import annotations

import io
import time
from typing import Any

import numpy as np

from ..adapters.atspi_tree import AccessibilityTreeAdapter, DesktopSnapshot, UIElement
from ..adapters.screen import ScreenCaptureAdapter


def compute_frame_dhash(png_bytes: bytes) -> str:
    """Compute a 64-bit difference hash (dhash) to skip OCR when the screen hasn't changed."""
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(png_bytes)).convert("L").resize((9, 8))
        arr = np.asarray(img, dtype=np.int16)
        diff = arr[:, 1:] > arr[:, :-1]
        bits = "".join("1" if b else "0" for b in diff.flatten())
        return f"{int(bits, 2):016x}"
    except Exception:
        return f"len:{len(png_bytes)}"


class FastScreenParser:
    """CPU/iGPU ONNX OCR screen element parser (0 MB NVIDIA VRAM)."""

    def __init__(self) -> None:
        self._ocr: Any | None = None

    def _ensure_ocr(self):
        if self._ocr is None:
            from rapidocr_onnxruntime import RapidOCR

            self._ocr = RapidOCR()
        return self._ocr

    def parse_png(self, png_bytes: bytes, max_elements: int = 50, start_id: int = 1) -> list[UIElement]:
        try:
            from PIL import Image

            img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
            arr = np.asarray(img)
        except Exception:
            return []

        try:
            ocr = self._ensure_ocr()
            result, _elapse = ocr(arr)
        except Exception:
            return []

        if not result:
            return []

        elements: list[UIElement] = []
        next_id = start_id
        for entry in result:
            # RapidOCR returns [box_4pts, text, confidence]
            if not entry or len(entry) < 3:
                continue
            box, text, conf = entry[0], str(entry[1]).strip(), float(entry[2])
            if not text or conf < 0.45:
                continue
            xs = [int(pt[0]) for pt in box]
            ys = [int(pt[1]) for pt in box]
            x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
            elements.append(
                UIElement(
                    element_id=next_id,
                    source="ocr",
                    role="ocr_text",
                    label=text[:80],
                    x=x1,
                    y=y1,
                    width=max(2, x2 - x1),
                    height=max(2, y2 - y1),
                )
            )
            next_id += 1
            if len(elements) >= max_elements:
                break
        return elements


class CascadedDesktopPerception:
    """Runs Layer 0 AT-SPI first (<50ms, 0 VRAM), falling back to bounded Layer 1 RapidOCR."""

    def __init__(
        self,
        atspi_adapter: AccessibilityTreeAdapter,
        screen_adapter: ScreenCaptureAdapter,
        parser: FastScreenParser | None = None,
        min_atspi_elements: int = 5,
        max_width: int = 1280,
    ) -> None:
        self.atspi = atspi_adapter
        self.screen = screen_adapter
        self.parser = parser or FastScreenParser()
        self.min_atspi_elements = min_atspi_elements
        self.max_width = max_width
        self._last_dhash: str | None = None
        self._last_ocr_elements: list[UIElement] = []
        self._last_size: tuple[int, int] = (1280, 720)
        self.latest_snapshot: DesktopSnapshot | None = None

    def observe(self, mode: str = "auto", max_elements: int = 50) -> DesktopSnapshot:
        t0 = time.monotonic()
        snap = self.atspi.read_tree(max_elements=max_elements)

        # If Layer 0 returned enough interactive elements and OCR wasn't explicitly forced, skip pixels completely!
        if mode == "fast_tree" or (mode == "auto" and len(snap.elements) >= self.min_atspi_elements):
            self.latest_snapshot = snap
            return snap

        # Otherwise capture a bounded frame for Layer 1 RapidOCR (with frame-diff cache)
        try:
            frame = self.screen.capture_screen(max_width=self.max_width)
        except Exception:
            self.latest_snapshot = snap
            return snap

        snap.screen_width = frame.width
        snap.screen_height = frame.height
        self._last_size = (frame.width, frame.height)
        dhash = compute_frame_dhash(frame.png_bytes)

        if dhash == self._last_dhash and self._last_ocr_elements:
            snap.cache_hit = True
            ocr_items = list(self._last_ocr_elements)
        else:
            start_id = len(snap.elements) + 1
            ocr_items = self.parser.parse_png(
                frame.png_bytes,
                max_elements=max(1, max_elements - len(snap.elements)),
                start_id=start_id,
            )
            self._last_dhash = dhash
            self._last_ocr_elements = list(ocr_items)

        # Renumber cleanly in case cached OCR items follow fresh AT-SPI elements
        combined = list(snap.elements)
        for item in ocr_items:
            combined.append(
                UIElement(
                    element_id=len(combined) + 1,
                    source=item.source,
                    role=item.role,
                    label=item.label,
                    x=item.x,
                    y=item.y,
                    width=item.width,
                    height=item.height,
                    focused=item.focused,
                    editable=item.editable,
                )
            )
            if len(combined) >= max_elements:
                break

        snap.elements = combined
        snap.layer_used = "layer0_atspi+layer1_ocr" if snap.elements else "layer1_ocr_empty"
        snap.elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.latest_snapshot = snap
        return snap
