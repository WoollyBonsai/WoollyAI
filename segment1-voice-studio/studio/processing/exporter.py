"""FFmpeg dual dataset exporter (master 48k, Whisper 16k, TTS 24k @ -20 dB LUFS)."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..audio.base import write_pcm16_wav


@dataclass(slots=True)
class ExportedUtterancePaths:
    utt_id: str
    master_48k_path: Path
    whisper_16k_path: Path
    tts_24k_path: Path
    duration_s: float


def _run_ffmpeg(args: list[str]) -> None:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg binary not found in PATH")
    proc = subprocess.run(
        [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {proc.stderr.strip()}")


def export_utterance_audio(
    utt_id: str,
    trimmed_pcm16: np.ndarray,
    dataset_dir: Path,
    source_sample_rate: int = 48000,
    tts_target_lufs: float = -20.0,
) -> ExportedUtterancePaths:
    """Write master 48k WAV and generate Whisper 16k + loudness-normalized TTS 24k WAVs."""
    master_dir = dataset_dir / "master_48k"
    whisper_dir = dataset_dir / "whisper_16k"
    tts_dir = dataset_dir / "tts_24k"
    master_dir.mkdir(parents=True, exist_ok=True)
    whisper_dir.mkdir(parents=True, exist_ok=True)
    tts_dir.mkdir(parents=True, exist_ok=True)

    master_path = master_dir / f"{utt_id}.wav"
    whisper_path = whisper_dir / f"{utt_id}.wav"
    tts_path = tts_dir / f"{utt_id}.wav"

    write_pcm16_wav(master_path, trimmed_pcm16, sample_rate=source_sample_rate, channels=1)

    # 16 kHz mono 16-bit PCM for Whisper
    _run_ffmpeg([
        "-i", str(master_path),
        "-ac", "1",
        "-ar", "16000",
        "-c:a", "pcm_s16le",
        str(whisper_path),
    ])

    # 24 kHz mono 16-bit PCM loudness-normalized to -20 dB LUFS for future TTS
    _run_ffmpeg([
        "-i", str(master_path),
        "-af", f"loudnorm=I={tts_target_lufs:.1f}:TP=-1.5:LRA=11",
        "-ac", "1",
        "-ar", "24000",
        "-c:a", "pcm_s16le",
        str(tts_path),
    ])

    duration_s = round(len(trimmed_pcm16) / float(source_sample_rate), 3)
    return ExportedUtterancePaths(
        utt_id=utt_id,
        master_48k_path=master_path,
        whisper_16k_path=whisper_path,
        tts_24k_path=tts_path,
        duration_s=duration_s,
    )
