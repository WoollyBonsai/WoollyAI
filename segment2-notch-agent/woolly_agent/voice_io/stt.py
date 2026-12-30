"""STT providers (whisper.cpp Vulkan iGPU, faster-whisper CPU int8, Xeon LAN HTTP, Mock)
+ Silero VAD streaming auto-stop + continuous sliding-window transcription."""

from __future__ import annotations

import asyncio
import io
import math
import threading
import wave
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Awaitable, Callable

import httpx
import numpy as np


class STTProvider(ABC):
    @abstractmethod
    def transcribe(self, pcm16: np.ndarray, sample_rate: int = 16000) -> str:
        raise NotImplementedError


def _pcm16_to_wav_bytes(pcm16: np.ndarray, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.astype(np.int16).tobytes())
    return buf.getvalue()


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
            target = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
        self._model = WhisperModel(target, device=self.device, compute_type=self.compute_type, cpu_threads=6)

    def transcribe(self, pcm16: np.ndarray, sample_rate: int = 16000) -> str:
        if pcm16.size == 0:
            return ""
        self._ensure_loaded()
        assert self._model is not None
        audio_f = pcm16.astype(np.float32) / 32768.0
        segments, _info = self._model.transcribe(
            audio_f,
            language=self.language,
            vad_filter=False,
            beam_size=1,
        )
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()


class WhisperCppServerSTT(STTProvider):
    """Near real-time STT offloaded to local `whisper-server` (Vulkan AMD Radeon 780M iGPU).

    Falls back automatically to `FasterWhisperSTT` if `whisper-server` is not reachable.
    """

    def __init__(
        self,
        server_url: str = "http://127.0.0.1:8091/inference",
        language: str = "en",
        fallback: FasterWhisperSTT | None = None,
        timeout_s: float = 20.0,
    ) -> None:
        self.server_url = server_url
        self.language = language
        self.fallback = fallback
        self.timeout_s = timeout_s
        self._client = httpx.Client(timeout=self.timeout_s)

    def is_server_alive(self) -> bool:
        base = self.server_url.rsplit("/", 1)[0]
        try:
            r = self._client.get(f"{base}/health", timeout=1.0)
            return r.status_code == 200
        except Exception:
            return False

    def transcribe(self, pcm16: np.ndarray, sample_rate: int = 16000) -> str:
        if pcm16.size < int(sample_rate * 0.25):
            return ""
        wav_bytes = _pcm16_to_wav_bytes(pcm16, sample_rate=sample_rate)
        try:
            resp = self._client.post(
                self.server_url,
                files={"file": ("audio.wav", wav_bytes, "audio/wav")},
                data={
                    "response_format": "json",
                    "language": self.language,
                    "temperature": "0.0",
                },
            )
            resp.raise_for_status()
            data = resp.json()
            text = str(data.get("text", "")).strip()
            # Filter whisper.cpp blank/silence hallucinations
            cleaned = text.strip().lower().rstrip(".!?")
            if cleaned in ("", "[blank_audio]", "(silence)", "[silence]", "thank you", "thanks for watching", "you"):
                return ""
            return text
        except Exception:
            if self.fallback is not None:
                return self.fallback.transcribe(pcm16, sample_rate=sample_rate)
            raise


class RemoteWhisperHTTPSTT(STTProvider):
    """Optional LAN offload to dual-Xeon server HTTP Whisper endpoint."""

    def __init__(self, remote_url: str, timeout_s: float = 20.0) -> None:
        self.remote_url = remote_url
        self.timeout_s = timeout_s

    def transcribe(self, pcm16: np.ndarray, sample_rate: int = 16000) -> str:
        if pcm16.size == 0:
            return ""
        wav_bytes = _pcm16_to_wav_bytes(pcm16, sample_rate=sample_rate)
        files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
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
    """Streaming 512-sample (32 ms @ 16 kHz) Silero VAD for long-pause utterance boundary detection."""

    def __init__(self, threshold: float = 0.45, silence_stop_ms: int = 2600) -> None:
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

        splits = np.array_split(np.abs(f), 12)
        bars = [round(min(1.0, float(np.mean(s)) * 6.0), 3) for s in splits]

        chunk_ms = (len(pcm16) / float(sample_rate)) * 1000.0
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


class ContinuousStreamingTranscriber:
    """Continuously decodes active speech in rolling windows while speaking, and
    commits already-decoded prefix text so finalization on a long pause feels instant.
    """

    def __init__(
        self,
        stt: STTProvider,
        sample_rate: int = 16000,
        interval_ms: int = 1200,
        max_window_seconds: float = 12.0,
    ) -> None:
        self.stt = stt
        self.sample_rate = sample_rate
        self.interval_samples = int((interval_ms / 1000.0) * sample_rate)
        self.max_window_samples = int(max_window_seconds * sample_rate)

        self._lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._total_samples = 0
        self._last_decoded_samples = 0
        self._committed_prefix: list[str] = []
        self._committed_sample_offset = 0
        self._latest_partial = ""
        self._decoding = False
        self._active = False
        self._task: asyncio.Task | None = None

    def start(self, loop: asyncio.AbstractEventLoop, on_partial: Callable[[str], Awaitable[None]]) -> None:
        with self._lock:
            self._chunks = []
            self._total_samples = 0
            self._last_decoded_samples = 0
            self._committed_prefix = []
            self._committed_sample_offset = 0
            self._latest_partial = ""
            self._decoding = False
            self._active = True
        self._task = loop.create_task(self._worker(loop, on_partial))

    def feed(self, chunk: np.ndarray) -> None:
        with self._lock:
            if not self._active:
                return
            self._chunks.append(chunk.copy())
            self._total_samples += len(chunk)

    def current_text(self) -> str:
        with self._lock:
            parts = [*self._committed_prefix, self._latest_partial]
            return " ".join(p for p in parts if p).strip()

    async def _worker(self, loop: asyncio.AbstractEventLoop, on_partial: Callable[[str], Awaitable[None]]) -> None:
        while True:
            await asyncio.sleep(0.25)
            with self._lock:
                if not self._active:
                    break
                if self._decoding:
                    continue
                new_samples = self._total_samples - self._last_decoded_samples
                if new_samples < self.interval_samples:
                    continue
                full_pcm = np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.int16)
                window = full_pcm[self._committed_sample_offset :]
                target_end = len(full_pcm)
                self._decoding = True

            try:
                text = await loop.run_in_executor(None, self.stt.transcribe, window, self.sample_rate)
            except Exception:
                text = ""

            with self._lock:
                self._decoding = False
                self._last_decoded_samples = target_end
                if text:
                    self._latest_partial = text
                    # If rolling window grows beyond max_window_samples, commit prefix so decoding stays O(1)
                    if len(window) >= self.max_window_samples:
                        self._committed_prefix.append(text)
                        self._committed_sample_offset = target_end
                        self._latest_partial = ""
                combined = " ".join(p for p in [*self._committed_prefix, self._latest_partial] if p).strip()

            if combined:
                try:
                    await on_partial(combined)
                except Exception:
                    pass

    async def finish(self, loop: asyncio.AbstractEventLoop, final_pcm: np.ndarray | None = None) -> str:
        with self._lock:
            self._active = False
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=4.0)
            except asyncio.TimeoutError:
                self._task.cancel()
            self._task = None

        with self._lock:
            pcm = final_pcm if (final_pcm is not None and final_pcm.size > 0) else (
                np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.int16)
            )
            tail = pcm[self._committed_sample_offset :]
            unseen = len(pcm) - self._last_decoded_samples
            cached = " ".join(p for p in [*self._committed_prefix, self._latest_partial] if p).strip()

        # If < 0.35s of new audio arrived since the last streaming pass, reuse cached decode immediately!
        if cached and unseen < int(self.sample_rate * 0.35):
            return cached

        if tail.size >= int(self.sample_rate * 0.25):
            tail_txt = await loop.run_in_executor(None, self.stt.transcribe, tail, self.sample_rate)
            with self._lock:
                parts = [*self._committed_prefix, tail_txt or self._latest_partial]
            return " ".join(p for p in parts if p).strip()
        return cached


def create_stt_provider(
    backend: str,
    model_path: str,
    remote_url: str = "",
    whisper_server_url: str = "http://127.0.0.1:8091/inference",
    device: str = "cpu",
    compute_type: str = "int8",
    language: str = "en",
) -> STTProvider:
    if backend == "mock":
        return MockSTTProvider()
    if backend == "remote_http":
        return RemoteWhisperHTTPSTT(remote_url=remote_url)
    fallback = FasterWhisperSTT(
        model_path=model_path,
        device=device,
        compute_type=compute_type,
        language=language,
    )
    if backend == "whisper_cpp_vulkan":
        return WhisperCppServerSTT(
            server_url=whisper_server_url,
            language=language,
            fallback=fallback,
        )
    return fallback
