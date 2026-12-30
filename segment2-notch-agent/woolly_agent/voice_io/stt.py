"""STT providers (`faster-whisper` CPU int8, Xeon LAN HTTP, Mock) + Silero VAD auto-stop."""

from __future__ import annotations

import io
import math
import time
import wave
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

import httpx
import numpy as np


class STTProvider(ABC):
    @abstractmethod
    def transcribe(self, pcm16: np.ndarray, sample_rate: int = 16000) -> str:
        raise NotImplementedError


class FasterWhisperSTT(STTProvider):
    """Runs CTranslate2 faster-whisper (stock or Segment 1 fine-tuned checkpoint) on CPU int8."""

    def __init__(
        self,
        model_path: str,
        device: str = "cpu",
        compute_type: str = "int8",
        language: str = "en",
    ) -> None:
        self.model_path = model_path
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self._model = None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        from faster_whisper import WhisperModel

        target = self.model_path
        if not Path(target).exists():
            # Fallback to HuggingFace model ID only when local directory does not exist yet
            target = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
        self._model = WhisperModel(target, device=self.device, compute_type=self.compute_type)

    def transcribe(self, pcm16: np.ndarray, sample_rate: int = 16000) -> str:
        if pcm16.size == 0:
            return ""
        self._ensure_loaded()
        assert self._model is not None
        audio_f = pcm16.astype(np.float32) / 32768.0
        segments, _info = self._model.transcribe(
            audio_f,
            language=self.language,
            vad_filter=True,
            beam_size=3,
        )
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()


class RemoteWhisperHTTPSTT(STTProvider):
    """Optional LAN offload to dual-Xeon server HTTP Whisper endpoint."""

    def __init__(self, remote_url: str, timeout_s: float = 20.0) -> None:
        self.remote_url = remote_url
        self.timeout_s = timeout_s

    def transcribe(self, pcm16: np.ndarray, sample_rate: int = 16000) -> str:
        if pcm16.size == 0:
            return ""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm16.astype(np.int16).tobytes())
        files = {"file": ("audio.wav", buf.getvalue(), "audio/wav")}
        with httpx.Client(timeout=self.timeout_s) as client:
            resp = client.post(self.remote_url, files=files)
            resp.raise_for_status()
            data = resp.json()
        return str(data.get("text", "")).strip()


class MockSTTProvider(STTProvider):
    def __init__(self, fixed_text: str = "check disk space") -> None:
        self.fixed_text = fixed_text

    def transcribe(self, pcm16: np.ndarray, sample_rate: int = 16000) -> str:  # noqa: ARG002
        return self.fixed_text


class SileroStreamVAD:
    """Streaming 512-sample (32 ms @ 16 kHz) Silero VAD for auto-stop on trailing silence."""

    def __init__(self, threshold: float = 0.45, silence_stop_ms: int = 900) -> None:
        self.threshold = threshold
        self.silence_stop_ms = silence_stop_ms
        self._vad = None
        self._has_spoken = False
        self._silence_ms = 0.0
        self._h = np.zeros((1, 1, 128), dtype="float32")
        self._c = np.zeros((1, 1, 128), dtype="float32")
        self._ctx = np.zeros((1, 64), dtype="float32")
        try:
            import faster_whisper.vad as fw_vad
            self._vad = fw_vad.get_vad_model()
        except Exception:
            self._vad = None

    def reset(self) -> None:
        self._has_spoken = False
        self._silence_ms = 0.0
        self._h.fill(0)
        self._c.fill(0)
        self._ctx.fill(0)

    def process_chunk(self, pcm16: np.ndarray, sample_rate: int = 16000) -> tuple[float, list[float], bool]:
        """Return (rms_dbfs, 12_bars_normalized, should_auto_stop)."""
        if pcm16.size == 0:
            return -96.0, [0.0] * 12, False

        f = pcm16.astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(f * f)))
        rms_db = round(20.0 * math.log10(max(rms, 1e-5)), 2)

        # Build 12 reactive waveform bars for the Notch UI
        splits = np.array_split(np.abs(f), 12)
        bars = [round(min(1.0, float(np.mean(s)) * 6.0), 3) for s in splits]

        chunk_ms = (len(pcm16) / float(sample_rate)) * 1000.0
        speech_prob = 0.0
        if self._vad is not None and len(f) >= 512:
            frame = f[:512].reshape(1, 512)
            inp = np.concatenate([self._ctx, frame], axis=1)
            self._ctx = frame[:, -64:]
            try:
                out, self._h, self._c = self._vad.session.run(
                    None, {"input": inp, "h": self._h, "c": self._c}
                )
                speech_prob = float(out[0][0])
            except Exception:
                speech_prob = 1.0 if rms > 0.02 else 0.0
        else:
            speech_prob = 1.0 if rms > 0.02 else 0.0

        if speech_prob >= self.threshold:
            self._has_spoken = True
            self._silence_ms = 0.0
        elif self._has_spoken:
            self._silence_ms += chunk_ms

        should_stop = self._has_spoken and self._silence_ms >= self.silence_stop_ms
        return rms_db, bars, should_stop


def create_stt_provider(
    backend: str,
    model_path: str,
    remote_url: str = "",
    device: str = "cpu",
    compute_type: str = "int8",
    language: str = "en",
) -> STTProvider:
    if backend == "mock":
        return MockSTTProvider()
    if backend == "remote_http":
        return RemoteWhisperHTTPSTT(remote_url=remote_url)
    return FasterWhisperSTT(
        model_path=model_path,
        device=device,
        compute_type=compute_type,
        language=language,
    )
