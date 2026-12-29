"""CSV dataset manifest writers for Whisper (16 kHz) and TTS (24 kHz)."""

from __future__ import annotations

import csv
from pathlib import Path

from .db import StudioDatabase


def regenerate_manifests(db: StudioDatabase, dataset_dir: Path) -> tuple[Path, Path]:
    """Write `whisper_manifest.csv` and `tts_metadata.csv` atomically from non-flagged records."""
    dataset_dir.mkdir(parents=True, exist_ok=True)
    records = db.list_utterances(include_flagged=False)

    whisper_csv = dataset_dir / "whisper_manifest.csv"
    whisper_tmp = dataset_dir / "whisper_manifest.csv.tmp"
    with whisper_tmp.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "audio_path", "transcript", "duration_s", "session_id", "split"])
        for rec in records:
            writer.writerow([
                rec.utt_id,
                rec.whisper_path,
                rec.whisper_text,
                f"{rec.duration_s:.3f}",
                rec.session_id,
                rec.split,
            ])
    whisper_tmp.replace(whisper_csv)

    tts_csv = dataset_dir / "tts_metadata.csv"
    tts_tmp = dataset_dir / "tts_metadata.csv.tmp"
    with tts_tmp.open("w", encoding="utf-8") as fh:
        for rec in records:
            # Pipe-delimited metadata expected by F5-TTS / XTTS-v2 style pipelines
            tts_transcript = (rec.tts_text or rec.whisper_text).replace("|", " ").replace("\n", " ").strip()
            rel_name = f"tts_24k/{rec.utt_id}.wav"
            fh.write(f"{rel_name}|{tts_transcript}\n")
    tts_tmp.replace(tts_csv)

    return whisper_csv, tts_csv
