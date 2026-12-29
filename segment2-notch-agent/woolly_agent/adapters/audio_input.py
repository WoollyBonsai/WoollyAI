"""OS-agnostic microphone streaming adapter for Segment 2 Voice I/O."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from typing import Callable

import numpy as np


class AudioInputAdapter(ABC):
    @abstractmethod
    def start_stream(
        self,
        sample_rate: int = 16000,
        on_chunk: Callable[[np.ndarray], None] | None = None,
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def stop_stream(self) -> np.ndarray:
        raise NotImplementedError


class PipeWireAudioAdapter(AudioInputAdapter):
    """Zero-dependency Fedora PipeWire capture (`pw-record` / `arecord`)."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()

    @staticmethod
    def is_available() -> bool:
        return bool(shutil.which("pw-record") or shutil.which("arecord"))

    def start_stream(
        self,
        sample_rate: int = 16000,
        on_chunk: Callable[[np.ndarray], None] | None = None,
    ) -> None:
        self._chunks = []
        self._stop.clear()
        if shutil.which("pw-record"):
            cmd = ["pw-record", "--format", "s16", "--rate", str(sample_rate), "--channels", "1", "--raw", "-"]
        elif shutil.which("arecord"):
            cmd = ["arecord", "-q", "-f", "S16_LE", "-r", str(sample_rate), "-c", "1", "-t", "raw", "-"]
        else:
            raise RuntimeError("No PipeWire/ALSA capture binary available")

        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        chunk_bytes = int(sample_rate * 0.032) * 2  # 512 samples * 2 bytes = 32 ms (exact Silero frame)

        def _reader() -> None:
            assert self._proc is not None and self._proc.stdout is not None
            leftover = b""
            while not self._stop.is_set():
                data = self._proc.stdout.read(chunk_bytes)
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
                        on_chunk(arr)

        self._thread = threading.Thread(target=_reader, daemon=True)
        self._thread.start()

    def stop_stream(self) -> np.ndarray:
        self._stop.set()
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            finally:
                self._proc = None
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        with self._lock:
            return np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.int16)


class MockAudioInputAdapter(AudioInputAdapter):
    def __init__(self, samples: np.ndarray | None = None) -> None:
        self._samples = samples if samples is not None else np.zeros(16000, dtype=np.int16)
        self._running = False
        self._thread: threading.Thread | None = None

    def start_stream(
        self,
        sample_rate: int = 16000,
        on_chunk: Callable[[np.ndarray], None] | None = None,
    ) -> None:
        self._running = True
        step = 512

        def _feed() -> None:
            idx = 0
            while self._running and idx < len(self._samples):
                chunk = self._samples[idx : idx + step]
                if on_chunk is not None:
                    on_chunk(chunk)
                idx += step
                time.sleep(0.01)

        self._thread = threading.Thread(target=_feed, daemon=True)
        self._thread.start()

    def stop_stream(self) -> np.ndarray:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        return self._samples.copy()


def create_audio_input_adapter(preference: str = "auto") -> AudioInputAdapter:
    if preference == "mock":
        return MockAudioInputAdapter()
    if PipeWireAudioAdapter.is_available():
        return PipeWireAudioAdapter()
    return MockAudioInputAdapter()
