"""Text-to-Speech (TTS) providers for Woolly Local AI.

Supports:
- `disabled`: No spoken output
- `kokoro`: Local Kokoro-82M via `kokoro-onnx` (CPU ONNX -> 0 MB GPU VRAM, natural punctuation prosody,
  supports `af_sky` youthful female voice and weighted voice blends)
- `mock`: Headless recorder for automated tests
"""

from __future__ import annotations

import asyncio
import io
import re
import shutil
import tempfile
import uuid
import wave
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

import numpy as np


_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_URL_RE = re.compile(r"https?://\S+")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+\.)\s+", re.MULTILINE)
_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_|~~)")
_UNIX_PATH_RE = re.compile(r"(?:^|\s)(?:/[\w.\-]+){3,}")
_KAOMOJI_RE = re.compile(r"(?:<[\-_;:~^*oO0xX.]{1,6}>|\([^a-zA-Z0-9\s)]{2,6}\))")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,!?;:.]+)")
_MULTI_NEWLINE_RE = re.compile(r"\n+")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def clean_text_for_speech(markdown_text: str, max_chars: int = 750) -> str:
    """Convert Markdown UI output into crisp, punctuation-preserving spoken prose."""
    text = markdown_text.strip()
    if not text:
        return ""

    # Replace long fenced code blocks so TTS does not read raw syntax aloud
    text = _CODE_FENCE_RE.sub(" Code block shown on screen. ", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _URL_RE.sub("", text)
    text = _KAOMOJI_RE.sub(" ", text)
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = _HEADING_RE.sub("", text)
    text = _BULLET_RE.sub("", text)
    text = _EMPHASIS_RE.sub("", text)
    text = _UNIX_PATH_RE.sub(" the file path", text)
    text = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", text)

    # Turn line breaks into natural sentence pauses if line doesn't already end with punctuation
    lines = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line[-1] not in ".!?,;:—":
            line += "."
        lines.append(line)

    joined = " ".join(lines)
    joined = _MULTI_SPACE_RE.sub(" ", joined).strip()

    if len(joined) > max_chars:
        cut = joined[:max_chars]
        last_punct = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
        if last_punct > 80:
            joined = cut[: last_punct + 1]
        else:
            joined = cut.rstrip() + "..."
    return joined


def pack_pt_voices_to_npz(pt_dir: Path, out_npz: Path) -> Path:
    """Pack Kokoro `.pt` style tensors (e.g. SpeechNote cache) into a single `.npz` archive."""
    import torch

    out_npz.parent.mkdir(parents=True, exist_ok=True)
    voices: dict[str, np.ndarray] = {}
    for pt_file in sorted(pt_dir.glob("*.pt")):
        tensor = torch.load(pt_file, map_location="cpu", weights_only=True)
        voices[pt_file.stem] = tensor.detach().cpu().numpy().astype(np.float32)
    if not voices:
        raise FileNotFoundError(f"No .pt voice files found in {pt_dir}")
    with out_npz.open("wb") as fh:
        np.savez(fh, **voices)
    return out_npz


def _write_pcm16_wav(samples: np.ndarray, sample_rate: int, path: Path) -> None:
    arr = np.asarray(samples, dtype=np.float32)
    arr = np.clip(arr, -1.0, 1.0)
    pcm16 = (arr * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())


class TTSProvider(ABC):
    name: str = "abstract"

    @property
    @abstractmethod
    def enabled(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def synthesize_and_play(self, text: str) -> Path | None:
        """Synthesize spoken output and play via OS audio backend."""
        raise NotImplementedError

    async def stop(self) -> None:
        """Interrupt active playback (barge-in)."""
        return None


class DisabledTTSProvider(TTSProvider):
    name = "disabled"

    @property
    def enabled(self) -> bool:
        return False

    async def synthesize_and_play(self, text: str) -> Path | None:  # noqa: ARG002
        return None


class MockTTSProvider(TTSProvider):
    name = "mock"

    def __init__(self, output_dir: Path | None = None) -> None:
        self.spoken_texts: list[str] = []
        self.stop_calls: int = 0
        self._output_dir = output_dir

    @property
    def enabled(self) -> bool:
        return True

    async def synthesize_and_play(self, text: str) -> Path | None:
        cleaned = clean_text_for_speech(text)
        if not cleaned:
            return None
        self.spoken_texts.append(cleaned)
        if self._output_dir is not None:
            self._output_dir.mkdir(parents=True, exist_ok=True)
            out = self._output_dir / f"mock_tts_{uuid.uuid4().hex[:8]}.wav"
            _write_pcm16_wav(np.zeros(2400, dtype=np.float32), 24000, out)
            return out
        return None

    async def stop(self) -> None:
        self.stop_calls += 1


class KokoroTTSProvider(TTSProvider):
    """Offline Kokoro-82M TTS via kokoro-onnx (CPU ONNX, 0 MB NVIDIA VRAM)."""

    name = "kokoro"

    def __init__(
        self,
        model_path: Path,
        voices_path: Path,
        voice: str = "af_sky",
        speed: float = 1.05,
        lang: str = "en-us",
        play_fn: Callable[[Path], asyncio.subprocess.Process] | None = None,
    ) -> None:
        self.model_path = model_path
        self.voices_path = voices_path
        self.voice = voice or "af_sky"
        self.speed = float(speed)
        self.lang = lang or "en-us"
        self._kokoro = None
        self._active_proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._play_fn = play_fn

    @property
    def enabled(self) -> bool:
        return self.model_path.is_file() and (self.voices_path.is_file() or self.voices_path.is_dir())

    def _resolve_voices_archive(self) -> Path:
        if self.voices_path.is_file():
            return self.voices_path
        if self.voices_path.is_dir():
            cached_npz = self.model_path.parent / "voices-packed.npz"
            if not cached_npz.is_file():
                pack_pt_voices_to_npz(self.voices_path, cached_npz)
            return cached_npz
        raise FileNotFoundError(f"Kokoro voices path missing: {self.voices_path}")

    def _ensure_loaded(self):
        if self._kokoro is None:
            from kokoro_onnx import Kokoro

            if not self.model_path.is_file():
                raise FileNotFoundError(f"Kokoro ONNX model missing: {self.model_path}")
            vpath = self._resolve_voices_archive()
            self._kokoro = Kokoro(str(self.model_path), str(vpath))
        return self._kokoro

    def _resolve_voice_style(self, kokoro_obj):
        """Resolve single voice name ('af_sky') or weighted blend ('af_sky:0.75+af_heart:0.25')."""
        spec = self.voice.strip()
        if "+" not in spec:
            return spec
        blended = None
        total_w = 0.0
        for part in spec.split("+"):
            part = part.strip()
            if not part:
                continue
            if ":" in part:
                vname, w_str = part.split(":", 1)
                w = float(w_str)
            else:
                vname, w = part, 1.0
            vec = kokoro_obj.get_voice_style(vname.strip())
            blended = vec * w if blended is None else (blended + vec * w)
            total_w += w
        if blended is None or total_w <= 0.0:
            return "af_sky"
        return (blended / total_w).astype(np.float32)

    def synthesize_sync(self, spoken_text: str, out_wav: Path) -> Path:
        kokoro = self._ensure_loaded()
        voice_arg = self._resolve_voice_style(kokoro)
        samples, sample_rate = kokoro.create(
            spoken_text,
            voice=voice_arg,
            speed=self.speed,
            lang=self.lang,
            sentence_pause=0.18,
            clause_pause=0.07,
        )
        _write_pcm16_wav(samples, int(sample_rate), out_wav)
        return out_wav

    @staticmethod
    def _find_player_cmd(wav_path: Path) -> list[str]:
        for cmd in ("pw-play", "paplay", "aplay"):
            exe = shutil.which(cmd)
            if exe:
                return [exe, str(wav_path)]
        raise RuntimeError("No audio player found (expected pw-play, paplay, or aplay)")

    async def stop(self) -> None:
        proc = self._active_proc
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            finally:
                self._active_proc = None

    async def synthesize_and_play(self, text: str) -> Path | None:
        spoken = clean_text_for_speech(text)
        if not spoken:
            return None

        await self.stop()
        async with self._lock:
            loop = asyncio.get_running_loop()
            tmp_dir = Path(tempfile.gettempdir()) / "woolly_tts"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            out_wav = tmp_dir / f"woolly_{uuid.uuid4().hex[:8]}.wav"

            await loop.run_in_executor(None, self.synthesize_sync, spoken, out_wav)

            cmd = self._find_player_cmd(out_wav)
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._active_proc = proc
            try:
                await proc.wait()
            finally:
                if self._active_proc is proc:
                    self._active_proc = None
                try:
                    out_wav.unlink(missing_ok=True)
                except Exception:
                    pass
            return out_wav


def create_tts_provider(
    provider: str,
    model_path: str | Path = "",
    voices_path: str | Path = "",
    voice: str = "af_sky",
    speed: float = 1.05,
    lang: str = "en-us",
) -> TTSProvider:
    key = (provider or "disabled").strip().lower()
    if key == "mock":
        return MockTTSProvider()
    if key == "kokoro":
        mpath = Path(model_path) if model_path else Path("models/tts/kokoro/kokoro-v1.0.onnx")
        vpath = Path(voices_path) if voices_path else Path("models/tts/kokoro/voices-v1.0.bin")
        tts = KokoroTTSProvider(
            model_path=mpath,
            voices_path=vpath,
            voice=voice,
            speed=speed,
            lang=lang,
        )
        return tts
    return DisabledTTSProvider()
