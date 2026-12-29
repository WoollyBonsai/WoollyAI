"""Native Fedora PipeWire / ALSA audio backend (no browser WebRTC)."""

from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path
from typing import Callable

import numpy as np

from .base import AudioBackend, AudioDevice


class PipeWireNativeBackend(AudioBackend):
    """Captures raw 48 kHz 16-bit mono PCM directly via `pw-record` (or `arecord` fallback)."""

    name = "pipewire"

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._play_proc: subprocess.Popen[bytes] | None = None

    @staticmethod
    def is_available() -> bool:
        return bool(shutil.which("pw-record") or shutil.which("arecord"))

    def list_devices(self) -> list[AudioDevice]:
        devices: list[AudioDevice] = [AudioDevice(id="default", name="System Default Input (PipeWire)", is_default=True)]
        if shutil.which("pactl"):
            try:
                out = subprocess.check_output(["pactl", "list", "short", "sources"], text=True, timeout=2.0)
                for line in out.splitlines():
                    parts = line.split("\t")
                    if len(parts) >= 2 and ".monitor" not in parts[1]:
                        devices.append(AudioDevice(id=parts[1], name=parts[1], is_default=False))
            except Exception:
                pass
        return devices

    def start_capture(
        self,
        sample_rate: int = 48000,
        channels: int = 1,
        device_id: str | None = None,
        on_chunk: Callable[[np.ndarray], None] | None = None,
    ) -> None:
        if self._proc is not None:
            raise RuntimeError("Audio capture already running")

        self._chunks = []
        self._stop_event.clear()

        # Raw headerless s16le PCM to stdout so zero WAV header parsing is needed mid-stream
        if shutil.which("pw-record"):
            cmd = [
                "pw-record",
                "--format", "s16",
                "--rate", str(sample_rate),
                "--channels", str(channels),
                "--raw",
            ]
            if device_id and device_id != "default":
                cmd.extend(["--target", device_id])
            cmd.append("-")
        elif shutil.which("arecord"):
            cmd = [
                "arecord",
                "-q",
                "-f", "S16_LE",
                "-r", str(sample_rate),
                "-c", str(channels),
                "-t", "raw",
                "-",
            ]
        else:
            raise RuntimeError("Neither pw-record nor arecord is installed")

        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )

        # ~40 ms per read -> 1920 samples * 2 bytes = 3840 bytes at 48 kHz
        bytes_per_chunk = int(sample_rate * 0.04) * channels * 2

        def _reader() -> None:
            assert self._proc is not None and self._proc.stdout is not None
            leftover = b""
            while not self._stop_event.is_set():
                data = self._proc.stdout.read(bytes_per_chunk)
                if not data:
                    break
                buf = leftover + data
                usable = (len(buf) // 2) * 2
                leftover = buf[usable:]
                if usable > 0:
                    arr = np.frombuffer(buf[:usable], dtype=np.int16).copy()
                    with self._lock:
                        self._chunks.append(arr)
                    if on_chunk is not None:
                        try:
                            on_chunk(arr)
                        except Exception:
                            pass

        self._thread = threading.Thread(target=_reader, daemon=True)
        self._thread.start()

    def stop_capture(self) -> np.ndarray:
        self._stop_event.set()
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            finally:
                self._proc = None
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        with self._lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.int16)
            return np.concatenate(self._chunks)

    def play_wav(self, wav_path: Path) -> None:
        if self._play_proc is not None and self._play_proc.poll() is None:
            self._play_proc.terminate()
        player = shutil.which("paplay") or shutil.which("pw-play") or shutil.which("aplay")
        if not player:
            raise RuntimeError("No audio playback tool found (paplay/pw-play/aplay)")
        self._play_proc = subprocess.Popen(
            [player, str(wav_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
