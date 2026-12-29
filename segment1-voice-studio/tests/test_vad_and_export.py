"""Integration tests for Silero VAD trimming + FFmpeg 16k/24k export."""

from __future__ import annotations

import sys
import wave
from pathlib import Path

SEG1_DIR = Path(__file__).resolve().parents[1]
if str(SEG1_DIR) not in sys.path:
    sys.path.insert(0, str(SEG1_DIR))

from studio.audio.mock_backend import synthesize_speech_like_pcm
from studio.processing.exporter import export_utterance_audio
from studio.processing.vad_trimmer import trim_with_silero_vad


def test_silero_vad_trim_preserves_padding_and_exports_wavs(tmp_path: Path) -> None:
    # 1.2s leading silence, ~1.2s speech, 1.2s trailing silence -> 3.6s total
    pcm = synthesize_speech_like_pcm(
        duration_s=3.6,
        sample_rate=48000,
        leading_silence_s=1.2,
        trailing_silence_s=1.2,
        amplitude=0.35,
    )
    trim_res = trim_with_silero_vad(pcm, sample_rate=48000, padding_ms=250)
    assert trim_res.speech_detected is True
    # Trimmed should be shorter than raw 3.6s, yet >= 1.2s + 0.5s padding
    assert 1.3 <= trim_res.trimmed_duration_s < 3.4
    assert len(trim_res.waveform_peaks) == 160

    exported = export_utterance_audio(
        utt_id="utt_00001",
        trimmed_pcm16=trim_res.trimmed_pcm,
        dataset_dir=tmp_path,
        source_sample_rate=48000,
        tts_target_lufs=-20.0,
    )
    assert exported.master_48k_path.is_file()
    assert exported.whisper_16k_path.is_file()
    assert exported.tts_24k_path.is_file()

    with wave.open(str(exported.master_48k_path), "rb") as wf:
        assert (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) == (48000, 1, 2)
    with wave.open(str(exported.whisper_16k_path), "rb") as wf:
        assert (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) == (16000, 1, 2)
    with wave.open(str(exported.tts_24k_path), "rb") as wf:
        assert (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) == (24000, 1, 2)
