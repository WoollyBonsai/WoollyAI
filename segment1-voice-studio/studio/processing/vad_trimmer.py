"""Offline CPU Silero VAD silence trimmer with 250 ms safety padding."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly


@dataclass(slots=True)
class TrimResult:
    trimmed_pcm: np.ndarray
    sample_rate: int
    raw_duration_s: float
    trimmed_duration_s: float
    trim_start_s: float
    trim_end_s: float
    speech_detected: bool
    waveform_peaks: list[float]
    trim_start_ratio: float
    trim_end_ratio: float
    vad_engine: str


def _compute_waveform_peaks(samples: np.ndarray, num_bins: int = 160) -> list[float]:
    if samples.size == 0:
        return [0.0] * num_bins
    f = np.abs(samples.astype(np.float32)) / 32768.0
    if len(f) < num_bins:
        vals = [round(float(x), 4) for x in f]
        return vals + [0.0] * (num_bins - len(vals))
    splits = np.array_split(f, num_bins)
    return [round(float(np.max(chunk)), 4) for chunk in splits]


def _resample_to_16k_float(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    f = samples.astype(np.float32) / 32768.0
    if sample_rate == 16000:
        return f
    if sample_rate == 48000:
        return resample_poly(f, 1, 3).astype(np.float32)
    from math import gcd
    g = gcd(16000, sample_rate)
    return resample_poly(f, 16000 // g, sample_rate // g).astype(np.float32)


def _detect_speech_silero(audio_16k: np.ndarray, threshold: float = 0.45) -> tuple[int, int, str] | None:
    """Return (start_sample_16k, end_sample_16k, engine_name) using Silero VAD ONNX."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        opts = VadOptions(
            threshold=threshold,
            min_speech_duration_ms=120,
            min_silence_duration_ms=200,
            speech_pad_ms=0,  # we apply exact 250 ms padding on 48 kHz PCM ourselves
        )
        segments = get_speech_timestamps(audio_16k, vad_options=opts, sampling_rate=16000)
        if not segments:
            return None
        start_16k = int(segments[0]["start"])
        end_16k = int(segments[-1]["end"])
        return start_16k, end_16k, "silero_vad_onnx"
    except Exception:
        return None


def _detect_speech_energy_fallback(audio_16k: np.ndarray) -> tuple[int, int, str] | None:
    win = 400  # 25 ms at 16 kHz
    if len(audio_16k) < win:
        return None
    n_frames = len(audio_16k) // win
    frames = audio_16k[: n_frames * win].reshape(n_frames, win)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    noise = float(np.percentile(rms, 15))
    thresh = max(0.012, noise * 3.0)
    active = np.where(rms >= thresh)[0]
    if active.size == 0:
        return None
    return int(active[0] * win), int((active[-1] + 1) * win), "energy_fallback"


def trim_with_silero_vad(
    samples_pcm16: np.ndarray,
    sample_rate: int = 48000,
    padding_ms: int = 250,
    threshold: float = 0.45,
) -> TrimResult:
    """Trim leading/trailing silence via Silero VAD while keeping >= padding_ms on both ends."""
    total_samples = len(samples_pcm16)
    raw_duration_s = round(total_samples / float(sample_rate), 4) if sample_rate else 0.0
    peaks = _compute_waveform_peaks(samples_pcm16)

    if total_samples == 0:
        return TrimResult(
            trimmed_pcm=samples_pcm16,
            sample_rate=sample_rate,
            raw_duration_s=0.0,
            trimmed_duration_s=0.0,
            trim_start_s=0.0,
            trim_end_s=0.0,
            speech_detected=False,
            waveform_peaks=peaks,
            trim_start_ratio=0.0,
            trim_end_ratio=1.0,
            vad_engine="none",
        )

    audio_16k = _resample_to_16k_float(samples_pcm16, sample_rate)
    det = _detect_speech_silero(audio_16k, threshold=threshold)
    if det is None:
        det = _detect_speech_energy_fallback(audio_16k)

    if det is None:
        # Keep full recording rather than silently discarding quiet/whispered speech
        return TrimResult(
            trimmed_pcm=samples_pcm16.copy(),
            sample_rate=sample_rate,
            raw_duration_s=raw_duration_s,
            trimmed_duration_s=raw_duration_s,
            trim_start_s=0.0,
            trim_end_s=raw_duration_s,
            speech_detected=False,
            waveform_peaks=peaks,
            trim_start_ratio=0.0,
            trim_end_ratio=1.0,
            vad_engine="none_keep_all",
        )

    start_16k, end_16k, engine = det
    scale = float(sample_rate) / 16000.0
    pad_samples = int((padding_ms / 1000.0) * sample_rate)

    start_idx = max(0, int(start_16k * scale) - pad_samples)
    end_idx = min(total_samples, int(end_16k * scale) + pad_samples)
    if end_idx <= start_idx:
        start_idx, end_idx = 0, total_samples

    trimmed = samples_pcm16[start_idx:end_idx].copy()
    return TrimResult(
        trimmed_pcm=trimmed,
        sample_rate=sample_rate,
        raw_duration_s=raw_duration_s,
        trimmed_duration_s=round(len(trimmed) / float(sample_rate), 4),
        trim_start_s=round(start_idx / float(sample_rate), 4),
        trim_end_s=round(end_idx / float(sample_rate), 4),
        speech_detected=True,
        waveform_peaks=peaks,
        trim_start_ratio=round(start_idx / float(total_samples), 4),
        trim_end_ratio=round(end_idx / float(total_samples), 4),
        vad_engine=engine,
    )
