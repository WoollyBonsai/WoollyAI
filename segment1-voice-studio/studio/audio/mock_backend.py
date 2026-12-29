"""Deterministic mock audio backend for automated CI/unit testing."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from .base import AudioBackend, AudioDevice


def synthesize_speech_like_pcm(
    duration_s: float = 2.0,
    sample_rate: int = 48000,
    leading_silence_s: float = 0.6,
    trailing_silence_s: float = 0.6,
    amplitude: float = 0.25,
) -> np.ndarray:
    """Create a realistic synthetic 48 kHz mono PCM waveform with silence + voiced speech."""
    total_samples = int(duration_s * sample_rate)
    lead_n = min(total_samples, int(leading_silence_s * sample_rate))
    trail_n = min(max(0, total_samples - lead_n), int(trailing_silence_s * sample_rate))
    speech_n = max(0, total_samples - lead_n - trail_n)

    rng = np.random.default_rng(42)
    out = (rng.normal(0.0, 0.001, size=total_samples) * 32767.0).astype(np.float64)
    if speech_n > 0:
        t = np.arange(speech_n, dtype=np.float64) / float(sample_rate)
        # Fundamental + formants + slow syllable envelope so VAD detects speech cleanly
        env = 0.55 + 0.45 * np.sin(2.0 * np.pi * 3.5 * t)
        voiced = (
            0.60 * np.sin(2.0 * np.pi * 165.0 * t)
            + 0.25 * np.sin(2.0 * np.pi * 330.0 * t)
            + 0.15 * np.sin(2.0 * np.pi * 660.0 * t)
        )
        speech = voiced * env * amplitude * 32767.0
        out[lead_n : lead_n + speech_n] += speech
    return np.clip(out, -32768, 32767).astype(np.int16)


class MockAudioBackend(AudioBackend):
    name = "mock"

    def __init__(self, script_samples: np.ndarray | None = None) -> None:
        self._custom_samples = script_samples
        self._running = False
        self._chunks: list[np.ndarray] = []
        self._thread: threading.Thread | None = None
        self.last_played: Path | None = None

    def list_devices(self) -> list[AudioDevice]:
        return [AudioDevice(id="mock-0", name="Mock Studio Microphone", is_default=True)]

    def start_capture(
        self,
        sample_rate: int = 48000,
        channels: int = 1,
        device_id: str | None = None,
        on_chunk: Callable[[np.ndarray], None] | None = None,
    ) -> None:
        self._running = True
        self._chunks = []
        source = (
            self._custom_samples
            if self._custom_samples is not None
            else synthesize_speech_like_pcm(duration_s=1.8, sample_rate=sample_rate)
        )
        step = int(sample_rate * 0.04)

        def _feed() -> None:
            idx = 0
            while self._running:
                end = min(idx + step, len(source))
                if idx >= len(source):
                    idx = 0
                    end = min(step, len(source))
                chunk = source[idx:end].copy()
                self._chunks.append(chunk)
                if on_chunk is not None:
                    on_chunk(chunk)
                idx = end
                time.sleep(0.02)

        self._thread = threading.Thread(target=_feed, daemon=True)
        self._thread.start()

    def stop_capture(self) -> np.ndarray:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._custom_samples is not None:
            return self._custom_samples.copy()
        return np.concatenate(self._chunks) if self._chunks else synthesize_speech_like_pcm()

    def play_wav(self, wav_path: Path) -> None:
        self.last_played = wav_path
