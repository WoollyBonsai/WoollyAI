"""OS-agnostic audio capture/playback interface and calibration analyzer."""

from __future__ import annotations

import math
import time
import wave
from abc import ABC, abstractmethod
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Callable

import numpy as np


@dataclass(slots=True)
class AudioDevice:
    id: str
    name: str
    is_default: bool = False
    sample_rate: int = 48000
    channels: int = 1


@dataclass(slots=True)
class CalibrationReport:
    duration_s: float
    noise_floor_dbfs: float
    peak_dbfs: float
    clipping_samples: int
    echo_risk: bool
    status: str  # "good" | "too_quiet" | "noisy" | "clipping" | "echo_risk"
    warnings: list[str]
    recommendations: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


def pcm16_to_dbfs(samples: np.ndarray) -> tuple[float, float, int]:
    """Return (rms_dbfs, peak_dbfs, clipping_count) for int16 mono PCM."""
    if samples.size == 0:
        return -96.0, -96.0, 0
    f = samples.astype(np.float64) / 32768.0
    rms = float(np.sqrt(np.mean(f * f)))
    peak = float(np.max(np.abs(f)))
    clipping = int(np.sum(np.abs(samples) >= 32760))
    rms_db = 20.0 * math.log10(max(rms, 1e-5))
    peak_db = 20.0 * math.log10(max(peak, 1e-5))
    return round(rms_db, 2), round(peak_db, 2), clipping


def analyze_calibration(samples: np.ndarray, sample_rate: int = 48000) -> CalibrationReport:
    """Evaluate a ~5-second room & microphone calibration recording."""
    duration_s = round(len(samples) / float(sample_rate), 2)
    if len(samples) == 0:
        return CalibrationReport(
            duration_s=0.0,
            noise_floor_dbfs=-96.0,
            peak_dbfs=-96.0,
            clipping_samples=0,
            echo_risk=False,
            status="too_quiet",
            warnings=["No audio samples captured from microphone."],
            recommendations=["Check microphone selection and PipeWire input volume."],
        )

    frame_len = max(1, int(sample_rate * 0.05))  # 50 ms frames
    num_frames = len(samples) // frame_len
    frame_rms = []
    for i in range(max(1, num_frames)):
        chunk = samples[i * frame_len : (i + 1) * frame_len]
        rms_db, _, _ = pcm16_to_dbfs(chunk)
        frame_rms.append(rms_db)

    # 25th percentile represents room noise floor during quiet moments
    noise_floor = float(np.percentile(frame_rms, 25))
    _, peak_db, clipping = pcm16_to_dbfs(samples)

    # Simple echo/reverb heuristic: sustained high tail variance without clear silence drops
    p90 = float(np.percentile(frame_rms, 90))
    p10 = float(np.percentile(frame_rms, 10))
    echo_risk = (p90 - p10) < 6.0 and noise_floor > -42.0

    warnings: list[str] = []
    recommendations: list[str] = []
    status = "good"

    if clipping > 5 or peak_db > -1.0:
        status = "clipping"
        warnings.append(f"Microphone clipping detected ({clipping} clipped samples, peak {peak_db} dBFS).")
        recommendations.append("Lower input gain by 15-25% so peaks stay in the -18 to -6 dBFS green zone.")
    elif peak_db < -38.0:
        status = "too_quiet"
        warnings.append(f"Input signal is very quiet (peak {peak_db} dBFS).")
        recommendations.append("Move closer to the microphone or increase PipeWire input gain.")
    elif noise_floor > -38.0:
        status = "noisy"
        warnings.append(f"High background noise floor ({noise_floor:.1f} dBFS).")
        recommendations.append("Close windows, reduce fan noise, or use a directional mic closer to your mouth.")
    if echo_risk:
        if status == "good":
            status = "echo_risk"
        warnings.append("Sustained mid-level room reflections detected (possible echo).")
        recommendations.append("Record closer to soft surfaces or reduce speaker bleed; use headphones.")

    if not warnings:
        recommendations.append("Room and mic levels look clean. Target -18 to -6 dBFS peaks while speaking.")

    return CalibrationReport(
        duration_s=duration_s,
        noise_floor_dbfs=round(noise_floor, 2),
        peak_dbfs=round(peak_db, 2),
        clipping_samples=clipping,
        echo_risk=echo_risk,
        status=status,
        warnings=warnings,
        recommendations=recommendations,
    )


def write_pcm16_wav(path: Path, samples: np.ndarray, sample_rate: int = 48000, channels: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.asarray(samples, dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())


def read_pcm16_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        if sw != 2:
            raise ValueError(f"Expected 16-bit PCM WAV, got sample width {sw}")
        raw = wf.readframes(wf.getnframes())
    arr = np.frombuffer(raw, dtype=np.int16)
    if ch > 1:
        arr = arr.reshape(-1, ch).mean(axis=1).astype(np.int16)
    return arr, sr


class AudioBackend(ABC):
    """Platform adapter interface for native OS audio capture & playback."""

    name: str = "abstract"

    @abstractmethod
    def list_devices(self) -> list[AudioDevice]:
        raise NotImplementedError

    @abstractmethod
    def start_capture(
        self,
        sample_rate: int = 48000,
        channels: int = 1,
        device_id: str | None = None,
        on_chunk: Callable[[np.ndarray], None] | None = None,
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def stop_capture(self) -> np.ndarray:
        """Stop capture and return mono int16 PCM numpy array."""
        raise NotImplementedError

    @abstractmethod
    def play_wav(self, wav_path: Path) -> None:
        raise NotImplementedError

    def record_fixed(
        self,
        seconds: float,
        sample_rate: int = 48000,
        channels: int = 1,
        device_id: str | None = None,
        on_chunk: Callable[[np.ndarray], None] | None = None,
    ) -> np.ndarray:
        self.start_capture(sample_rate=sample_rate, channels=channels, device_id=device_id, on_chunk=on_chunk)
        time.sleep(seconds)
        return self.stop_capture()
