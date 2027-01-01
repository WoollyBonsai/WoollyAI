"""OS-agnostic screen capture adapter interface & fast KDE KWin ScreenShot2 backend."""

from __future__ import annotations

import base64
import io
import os
import shutil
import subprocess
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class ScreenFrame:
    png_bytes: bytes = b""
    width: int = 1280
    height: int = 720
    source_width: int = 1280
    source_height: int = 720
    rgb_array: Any = field(default=None, repr=False)

    def ensure_png_bytes(self) -> bytes:
        if self.png_bytes:
            return self.png_bytes
        if self.rgb_array is not None:
            from PIL import Image

            buf = io.BytesIO()
            Image.fromarray(self.rgb_array).save(buf, format="PNG", compress_level=1)
            self.png_bytes = buf.getvalue()
        return self.png_bytes

    def to_base64_url(self) -> str:
        b64 = base64.b64encode(self.ensure_png_bytes()).decode("ascii")
        return f"data:image/png;base64,{b64}"


def downscale_png_with_ffmpeg(src_png: Path, dst_png: Path, max_width: int = 1280) -> tuple[int, int, int, int]:
    """Resize screenshot cleanly (in-memory Pillow fast path, ffmpeg fallback).

    Returns `(scaled_w, scaled_h, source_w, source_h)`.
    """
    try:
        from PIL import Image

        with Image.open(src_png) as img:
            orig_w, orig_h = int(img.width), int(img.height)
            if orig_w > max_width:
                new_h = max(2, int(round(orig_h * (max_width / float(orig_w)))) & ~1)
                img = img.resize((max_width, new_h), Image.Resampling.BILINEAR)
            img.save(dst_png, format="PNG", optimize=False, compress_level=1)
            return int(img.width), int(img.height), orig_w, orig_h
    except Exception:
        pass

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        dst_png.write_bytes(src_png.read_bytes())
        h = int(max_width * 9 / 16)
        return max_width, h, max_width, h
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
            return int(w), int(h), int(w), int(h)
    h = int(max_width * 9 / 16)
    return max_width, h, max_width, h


class ScreenCaptureAdapter(ABC):
    @abstractmethod
    def capture_screen(self, max_width: int = 1280) -> ScreenFrame:
        raise NotImplementedError


class KWinScreenShot2Adapter(ScreenCaptureAdapter):
    """Zero-subprocess KDE Plasma 6 Wayland capture via `org.kde.KWin.ScreenShot2` (~48 ms in RAM).

    Automatically falls back to `SpectacleWaylandAdapter` when KWin ScreenShot2 is unavailable.
    """

    def __init__(self, fallback: ScreenCaptureAdapter | None = None) -> None:
        self._fallback = fallback or SpectacleWaylandAdapter()

    def capture_screen(self, max_width: int = 1280) -> ScreenFrame:
        try:
            return self._capture_kwin_dbus(max_width=max_width)
        except Exception:
            return self._fallback.capture_screen(max_width=max_width)

    @staticmethod
    def _capture_kwin_dbus(max_width: int = 1280) -> ScreenFrame:
        import gi
        import numpy as np

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        r_fd, w_fd = os.pipe()
        try:
            fd_list = Gio.UnixFDList.new_from_array([w_fd])
            res, _ = bus.call_with_unix_fd_list_sync(
                "org.kde.KWin",
                "/org/kde/KWin/ScreenShot2",
                "org.kde.KWin.ScreenShot2",
                "CaptureActiveScreen",
                GLib.Variant(
                    "(a{sv}h)",
                    (
                        {"include-cursor": GLib.Variant("b", False), "native-resolution": GLib.Variant("b", False)},
                        0,
                    ),
                ),
                GLib.VariantType("(a{sv})"),
                Gio.DBusCallFlags.NONE,
                3000,
                fd_list,
                None,
            )
            meta = res.unpack()[0]
            src_w = int(meta["width"])
            src_h = int(meta["height"])
            stride = int(meta["stride"])
            qfmt = int(meta.get("format", 16))
            expected = stride * src_h

            chunks: list[bytes] = []
            got = 0
            while got < expected:
                chunk = os.read(r_fd, min(65536, expected - got))
                if not chunk:
                    break
                chunks.append(chunk)
                got += len(chunk)
        finally:
            try:
                os.close(r_fd)
            except OSError:
                pass

        if got < expected:
            raise RuntimeError(f"Incomplete KWin ScreenShot2 pipe read ({got}/{expected} bytes)")

        buf = np.frombuffer(b"".join(chunks), dtype=np.uint8).reshape(src_h, stride // 4, 4)[:, :src_w, :]
        # QImage::Format_RGBX8888 / RGBA8888 (16, 17, 18) -> RGB; RGB32/ARGB32 (4, 5, 6) little-endian -> BGRX
        if qfmt in (4, 5, 6):
            rgb = np.ascontiguousarray(buf[..., 2::-1])
        else:
            rgb = np.ascontiguousarray(buf[..., :3])

        out_w, out_h = src_w, src_h
        if src_w > max_width:
            out_w = max_width
            out_h = max(2, int(round(src_h * (max_width / float(src_w)))) & ~1)
            try:
                import cv2

                rgb = cv2.resize(rgb, (out_w, out_h), interpolation=cv2.INTER_LINEAR)
            except ImportError:
                from PIL import Image

                rgb = np.asarray(Image.fromarray(rgb).resize((out_w, out_h), Image.Resampling.BILINEAR))

        return ScreenFrame(
            png_bytes=b"",
            width=out_w,
            height=out_h,
            source_width=src_w,
            source_height=src_h,
            rgb_array=rgb,
        )


class SpectacleWaylandAdapter(ScreenCaptureAdapter):
    """Fedora KDE Plasma 6 Wayland capture fallback via `spectacle -b -n -o`."""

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
            w, h, sw, sh = downscale_png_with_ffmpeg(raw_png, scaled_png, max_width=max_width)
            return ScreenFrame(
                png_bytes=scaled_png.read_bytes(),
                width=w,
                height=h,
                source_width=sw,
                source_height=sh,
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


def create_screen_adapter(backend: str = "kwin_dbus") -> ScreenCaptureAdapter:
    key = (backend or "kwin_dbus").strip().lower()
    if key == "mock":
        return MockScreenAdapter()
    if key == "spectacle_wayland":
        return SpectacleWaylandAdapter()
    return KWinScreenShot2Adapter()
