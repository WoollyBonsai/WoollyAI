"""Validate Segment 1 Voice Studio dataset and export a ready-to-upload Kaggle zip bundle."""

from __future__ import annotations

import argparse
import csv
import json
import wave
import zipfile
from dataclasses import dataclass, asdict
from pathlib import Path


@dataclass(slots=True)
class BundleValidationReport:
    zip_path: str
    total_rows: int
    train_count: int
    val_count: int
    total_duration_s: float
    errors: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


def validate_wav_16k(wav_path: Path, min_dur_s: float = 0.25, max_dur_s: float = 30.0) -> float:
    if not wav_path.is_file() or wav_path.stat().st_size <= 44:
        raise ValueError(f"Missing or empty WAV file: {wav_path}")
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        n_frames = wf.getnframes()
        if sr != 16000 or ch != 1 or sw != 2:
            raise ValueError(f"Invalid format in {wav_path}: sr={sr}, ch={ch}, sw={sw} (expected 16k mono 16-bit)")
        dur = n_frames / float(sr)
    if dur < min_dur_s or dur > max_dur_s:
        raise ValueError(f"Duration {dur:.2f}s out of bounds [{min_dur_s}, {max_dur_s}] for {wav_path}")
    return dur


def build_kaggle_bundle(dataset_dir: Path, output_zip: Path) -> dict:
    """Validate whisper_manifest.csv + whisper_16k/*.wav and write portable Kaggle bundle."""
    manifest_path = dataset_dir / "whisper_manifest.csv"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    rows: list[dict[str, str]] = []
    with manifest_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        expected = {"id", "audio_path", "transcript", "duration_s", "session_id", "split"}
        if not reader.fieldnames or not expected.issubset(set(reader.fieldnames)):
            raise ValueError(f"whisper_manifest.csv missing columns: {expected}")
        for row in reader:
            rows.append(row)

    if not rows:
        raise ValueError("whisper_manifest.csv contains zero utterances.")

    errors: list[str] = []
    portable_rows: list[dict[str, str]] = []
    train_count = 0
    val_count = 0
    total_duration_s = 0.0
    wav_files_to_pack: list[tuple[Path, str]] = []

    for row in rows:
        utt_id = row["id"].strip()
        transcript = row["transcript"].strip()
        split = row["split"].strip()
        if not transcript:
            errors.append(f"{utt_id}: empty transcript")
            continue
        if split not in ("train", "val"):
            errors.append(f"{utt_id}: invalid split '{split}'")
            continue

        src_audio = Path(row["audio_path"])
        if not src_audio.is_absolute():
            src_audio = (dataset_dir / src_audio).resolve()
        if not src_audio.is_file():
            src_audio = dataset_dir / "whisper_16k" / f"{utt_id}.wav"

        try:
            dur = validate_wav_16k(src_audio)
        except ValueError as exc:
            errors.append(str(exc))
            continue

        total_duration_s += dur
        if split == "train":
            train_count += 1
        else:
            val_count += 1

        rel_arc = f"whisper_16k/{utt_id}.wav"
        wav_files_to_pack.append((src_audio, rel_arc))
        portable_rows.append({
            "id": utt_id,
            "audio_path": rel_arc,
            "transcript": transcript,
            "duration_s": f"{dur:.3f}",
            "session_id": row["session_id"].strip(),
            "split": split,
        })

    if errors:
        raise ValueError("Dataset validation failed:\n" + "\n".join(errors[:20]))

    output_zip.parent.mkdir(parents=True, exist_ok=True)
    trainer_py = Path(__file__).parent / "kaggle_train_whisper_lora.py"

    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src_wav, rel_arc in wav_files_to_pack:
            zf.write(src_wav, arcname=rel_arc)

        # Write portable manifest using relative `whisper_16k/...` paths
        import io
        csv_buf = io.StringIO()
        writer = csv.DictWriter(
            csv_buf,
            fieldnames=["id", "audio_path", "transcript", "duration_s", "session_id", "split"],
        )
        writer.writeheader()
        writer.writerows(portable_rows)
        zf.writestr("whisper_manifest.csv", csv_buf.getvalue())

        meta = {
            "total_rows": len(portable_rows),
            "train_count": train_count,
            "val_count": val_count,
            "total_duration_s": round(total_duration_s, 3),
            "base_model": "openai/whisper-large-v3-turbo",
        }
        zf.writestr("dataset_metadata.json", json.dumps(meta, indent=2))
        if trainer_py.is_file():
            zf.write(trainer_py, arcname="kaggle_train_whisper_lora.py")

    report = BundleValidationReport(
        zip_path=str(output_zip),
        total_rows=len(portable_rows),
        train_count=train_count,
        val_count=val_count,
        total_duration_s=round(total_duration_s, 3),
        errors=[],
    )
    return report.to_dict()


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate & package Voice Studio dataset for Kaggle 2x T4")
    parser.add_argument("--dataset-dir", type=Path, default=Path("data/voice_dataset"))
    parser.add_argument("--output", type=Path, default=Path("data/voice_dataset/woolly_kaggle_whisper_bundle.zip"))
    args = parser.parse_args()
    report = build_kaggle_bundle(args.dataset_dir.resolve(), args.output.resolve())
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
