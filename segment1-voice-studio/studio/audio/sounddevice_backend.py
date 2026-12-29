"""Cross-platform PortAudio backend via `sounddevice` (Windows/macOS/Linux)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

import numpy as np

from .base import AudioBackend, AudioDevice, read_pcm16_wav


class SoundDeviceBackend(AudioBackend):
    name = "sounddevice"

    def __init__(self) -> None:
        import sounddevice as sd

        self._sd = sd
        self._stream = None
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()

    @staticmethod
    def is_available() -> bool:
        try:
            import sounddevice  # noqa: F401
            return True
        except Exception:
            return False

    def list_devices(self) -> list[AudioDevice]:
        devs = self._sd.query_devices()
        default_in = self._sd.default.device[0] if self._sd.default.device else None
        out: list[AudioDevice] = []
        for idx, d in enumerate(devs):
            if int(d.get("max_input_channels", 0)) > 0:
                out.append(
                    AudioDevice(
                        id=str(idx),
                        name=str(d["name"]),
                        is_default=(idx == default_in),
                        sample_rate=int(d.get("default_samplerate", 48000)),
                    )
                )
        return out or [AudioDevice(id="default", name="Default Input", is_default=True)]

    def start_capture(
        self,
        sample_rate: int = 48000,
        channels: int = 1,
        device_id: str | None = None,
        on_chunk: Callable[[np.ndarray], None] | None = None,
    ) -> None:
        if self._stream is not None:
            raise RuntimeError("Audio capture already running")
        self._chunks = []
        dev = None if (not device_id or device_id == "default") else int(device_id)

        def _callback(indata: np.ndarray, frames: int, time_info, status) -> None:  # noqa: ARG001
            arr = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
            with self._lock:
                self._chunks.append(arr)
            if on_chunk is not None:
                on_chunk(arr)

        self._stream = self._sd.InputStream(
            samplerate=sample_rate,
            channels=channels,
            dtype="int16",
            blocksize=int(sample_rate * 0.04),
            device=dev,
            callback=_callback,
        )
        self._stream.start()

    def stop_capture(self) -> np.ndarray:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        with self._lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.int16)
            return np.concatenate(self._chunks)

    def play_wav(self, wav_path: Path) -> None:
        samples, sr = read_pcm16_wav(wav_path)
        self._sd.stop()
        self._sd.play(samples, samplerate=sr)
