"""Tests for SQLite sequential ID persistence, manifests, and end-to-end API + Kaggle bundle."""

from __future__ import annotations

import csv
import sys
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

SEG1_DIR = Path(__file__).resolve().parents[1]
if str(SEG1_DIR) not in sys.path:
    sys.path.insert(0, str(SEG1_DIR))

from studio.audio.mock_backend import MockAudioBackend, synthesize_speech_like_pcm
from studio.config import VoiceStudioConfig
from studio.server.api import create_app
from training.export_kaggle_bundle import build_kaggle_bundle


def test_end_to_end_studio_api_and_kaggle_bundle(tmp_path: Path) -> None:
    dataset_dir = tmp_path / "voice_dataset"
    cfg = VoiceStudioConfig(
        repo_root=SEG1_DIR.parent,
        audio_backend="mock",
        dataset_dir=dataset_dir,
        scripts_dir=SEG1_DIR / "scripts_library",
        validation_ratio=0.5,  # 50% so we get both train and val with 2 clips
    )
    pcm = synthesize_speech_like_pcm(duration_s=2.0, leading_silence_s=0.4, trailing_silence_s=0.4)
    mock_audio = MockAudioBackend(script_samples=pcm)
    app = create_app(config=cfg, audio_backend=mock_audio)

    with TestClient(app) as client:
        packs = client.get("/api/packs").json()["packs"]
        assert len(packs) == 10
        pack_id = packs[0]["pack_id"]

        sess = client.post("/api/session/start", json={"pack_id": pack_id}).json()
        sid = sess["session_id"]

        # Record 2 utterances + 1 flagged utterance
        for idx, flagged in [(0, False), (1, False), (2, True)]:
            assert client.post("/api/record/start", json={}).status_code == 200
            stop_res = client.post("/api/record/stop").json()
            assert stop_res["trimmed_duration_s"] > 0.5
            assert client.post("/api/record/playback").status_code == 200
            acc = client.post(
                "/api/record/accept",
                json={
                    "session_id": sid,
                    "pack_id": pack_id,
                    "line_index": idx,
                    "whisper_text": f"Canonical line {idx}",
                    "tts_text": f"Spoken line {idx}" if idx == 0 else "",
                    "flagged": flagged,
                },
            )
            assert acc.status_code == 200
            assert acc.json()["saved"]["utt_id"] == f"utt_{idx + 1:05d}"

        stats = client.get("/api/stats", params={"pack_id": pack_id}).json()
        assert stats["total_clips"] == 2  # flagged excluded
        assert stats["flagged_clips"] == 1
        assert stats["train_clips"] == 1
        assert stats["val_clips"] == 1
        assert stats["pack_cursor"] == 3

        # Verify CSV manifests
        whisper_csv = dataset_dir / "whisper_manifest.csv"
        tts_csv = dataset_dir / "tts_metadata.csv"
        assert whisper_csv.is_file() and tts_csv.is_file()

        with whisper_csv.open("r", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        assert [r["id"] for r in rows] == ["utt_00001", "utt_00002"]
        assert {r["split"] for r in rows} == {"train", "val"}

        tts_lines = tts_csv.read_text(encoding="utf-8").strip().splitlines()
        assert tts_lines[0] == "tts_24k/utt_00001.wav|Spoken line 0"
        assert tts_lines[1] == "tts_24k/utt_00002.wav|Canonical line 1"

        # Export Kaggle bundle via API
        k_res = client.post("/api/kaggle/export")
        assert k_res.status_code == 200
        bundle_path = Path(k_res.json()["zip_path"])
        assert bundle_path.is_file()

    # Verify zip contents
    with zipfile.ZipFile(bundle_path, "r") as zf:
        names = set(zf.namelist())
        assert "whisper_manifest.csv" in names
        assert "dataset_metadata.json" in names
        assert "kaggle_train_whisper_lora.py" in names
        assert "whisper_16k/utt_00001.wav" in names
        assert "whisper_16k/utt_00002.wav" in names
        assert "whisper_16k/utt_00003.wav" not in names  # flagged excluded!

    # Direct build_kaggle_bundle smoke check
    rep = build_kaggle_bundle(dataset_dir, tmp_path / "direct.zip")
    assert rep["total_rows"] == 2
