"""Tests for audio calibration, dBFS computation, and starter packs."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

SEG1_DIR = Path(__file__).resolve().parents[1]
if str(SEG1_DIR) not in sys.path:
    sys.path.insert(0, str(SEG1_DIR))

from studio.audio.base import analyze_calibration, pcm16_to_dbfs
from studio.audio.mock_backend import synthesize_speech_like_pcm
from studio.packs.loader import import_custom_pack, list_packs


def test_calibration_good_and_clipping() -> None:
    clean = synthesize_speech_like_pcm(duration_s=3.0, amplitude=0.25)
    rep_clean = analyze_calibration(clean, sample_rate=48000)
    assert rep_clean.status == "good"
    assert rep_clean.clipping_samples == 0
    assert -25.0 <= rep_clean.peak_dbfs <= -5.0

    clipped = np.full(48000 * 2, 32767, dtype=np.int16)
    rep_clip = analyze_calibration(clipped, sample_rate=48000)
    assert rep_clip.status == "clipping"
    assert rep_clip.clipping_samples > 10

    quiet = np.zeros(48000 * 2, dtype=np.int16)
    rep_quiet = analyze_calibration(quiet, sample_rate=48000)
    assert rep_quiet.status == "too_quiet"

    rms_db, peak_db, clip_cnt = pcm16_to_dbfs(clean)
    assert rms_db < peak_db <= 0.0
    assert clip_cnt == 0


def test_starter_packs_and_custom_import(tmp_path: Path) -> None:
    packs_dir = SEG1_DIR / "scripts_library"
    packs = list_packs(packs_dir)
    assert len(packs) == 4
    total_lines = sum(len(p.lines) for p in packs)
    assert 150 <= total_lines <= 300

    imported = import_custom_pack(tmp_path, "My Custom Pack!.txt", "# comment\nLine one.\n\nLine two.\n")
    assert imported.pack_id == "My_Custom_Pack"
    assert imported.lines == ["Line one.", "Line two."]
