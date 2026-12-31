"""OS-agnostic screen capture adapter interface for bounded VLM visual context."""

from __future__ import annotations

import base64
import shutil
import subprocess
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class ScreenFrame:
    png_bytes: bytes
    width: int
    height: int
    source_width: int
    source_height: int

    def to_base64_url(self) -> str:
        b64 = base64.b64encode(self.png_bytes).decode("ascii")
        return f"data:image/png;base64,{b64}"


def downscale_png_with_ffmpeg(src_png: Path, dst_png: Path, max_width: int = 1280) -> tuple[int, int]:
    """Resize screenshot cleanly (in-memory Pillow fast path, ffmpeg fallback)."""
    try:
        from PIL import Image

        with Image.open(src_png) as img:
            orig_w, orig_h = img.size
            if orig_w > max_width:
                new_h = max(2, int(round(orig_h * (max_width / float(orig_w)))) & ~1)
                img = img.resize((max_width, new_h), Image.Resampling.BILINEAR)
            img.save(dst_png, format="PNG", optimize=False, compress_level=1)
            return int(img.width), int(img.height)
    except Exception:
        pass

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        dst_png.write_bytes(src_png.read_bytes())
        return max_width, int(max_width * 9 / 16)
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(src_png),
            "-vf", f"scale='min({max_width},iw)':-2",
            str(dst_png),
        ],
        check=True,
    )
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        out = subprocess.check_output(
            [
                ffprobe, "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x",
                str(dst_png),
            ],
            text=True,
        ).strip()
        if "x" in out:
            w, h = out.split("x", 1)
            return int(w), int(h)
    return max_width, int(max_width * 9 / 16)


class ScreenCaptureAdapter(ABC):
    @abstractmethod
    def capture_screen(self, max_width: int = 1280) -> ScreenFrame:
        raise NotImplementedError


class SpectacleWaylandAdapter(ScreenCaptureAdapter):
    """Fedora KDE Plasma 6 Wayland capture via `spectacle -b -n -o`."""

    def __init__(self, spectacle_bin: str | None = None) -> None:
        self.spectacle_bin = spectacle_bin or shutil.which("spectacle") or "/usr/bin/spectacle"

    def capture_screen(self, max_width: int = 1280) -> ScreenFrame:
        if not Path(self.spectacle_bin).exists():
            raise RuntimeError("spectacle not found for KDE Wayland screenshot capture")
        with tempfile.TemporaryDirectory(prefix="woolly_scr_") as td:
            raw_png = Path(td) / "raw.png"
            scaled_png = Path(td) / "scaled.png"
            subprocess.run(
                [self.spectacle_bin, "-b", "-n", "-f", "-o", str(raw_png)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            w, h = downscale_png_with_ffmpeg(raw_png, scaled_png, max_width=max_width)
            return ScreenFrame(
                png_bytes=scaled_png.read_bytes(),
                width=w,
                height=h,
                source_width=w,
                source_height=h,
            )


class MockScreenAdapter(ScreenCaptureAdapter):
    """Deterministic adapter for unit tests without a display."""

    # 1x1 transparent PNG
    TINY_PNG = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
    )

    def __init__(self, width: int = 1280, height: int = 720) -> None:
        self.width = width
        self.height = height
        self.capture_count = 0

    def capture_screen(self, max_width: int = 1280) -> ScreenFrame:
        self.capture_count += 1
        out_w = min(self.width, max_width)
        out_h = int(self.height * (out_w / float(self.width)))
        return ScreenFrame(
            png_bytes=self.TINY_PNG,
            width=out_w,
            height=out_h,
            source_width=self.width,
            source_height=self.height,
        )
