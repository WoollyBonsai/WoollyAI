"""Persistent SQLite storage (`studio.db`) for multi-week voice dataset recording."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path


@dataclass(slots=True)
class UtteranceRecord:
    utt_id: str
    session_id: str
    pack_id: str
    line_index: int
    whisper_text: str
    tts_text: str
    master_path: str
    whisper_path: str
    tts_path: str
    duration_s: float
    split: str  # "train" | "val"
    flagged: bool
    created_at: str

    def to_dict(self) -> dict:
        return asdict(self)


class StudioDatabase:
    def __init__(self, db_path: Path, validation_ratio: float = 0.10) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.validation_ratio = max(0.0, min(0.5, validation_ratio))
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        self._conn.close()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    pack_id TEXT NOT NULL,
                    is_validation_session INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS utterances (
                    seq_num INTEGER PRIMARY KEY AUTOINCREMENT,
                    utt_id TEXT UNIQUE NOT NULL,
                    session_id TEXT NOT NULL,
                    pack_id TEXT NOT NULL,
                    line_index INTEGER NOT NULL,
                    whisper_text TEXT NOT NULL,
                    tts_text TEXT NOT NULL,
                    master_path TEXT NOT NULL,
                    whisper_path TEXT NOT NULL,
                    tts_path TEXT NOT NULL,
                    duration_s REAL NOT NULL,
                    split TEXT NOT NULL CHECK(split IN ('train', 'val')),
                    flagged INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pack_progress (
                    pack_id TEXT PRIMARY KEY,
                    last_line_index INTEGER NOT NULL DEFAULT 0,
                    skipped_indices TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS id_counter (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    next_seq INTEGER NOT NULL
                );
                INSERT OR IGNORE INTO id_counter (id, next_seq) VALUES (1, 1);
                """
            )

    def create_session(self, pack_id: str, is_validation_session: bool = False) -> str:
        now = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        sid = f"sess_{now}_{uuid.uuid4().hex[:6]}"
        with self._conn:
            self._conn.execute(
                "INSERT INTO sessions (session_id, pack_id, is_validation_session, created_at) VALUES (?, ?, ?, ?)",
                (sid, pack_id, int(is_validation_session), datetime.now(timezone.utc).isoformat()),
            )
        return sid

    def allocate_next_utt_id(self, dataset_dir: Path | None = None) -> str:
        """Reserve a strictly increasing, non-overwriting utterance ID (`utt_00001`)."""
        with self._conn:
            row = self._conn.execute("SELECT next_seq FROM id_counter WHERE id = 1").fetchone()
            seq = int(row["next_seq"])
            # Also skip over any existing file on disk for extra safety
            while True:
                candidate = f"utt_{seq:05d}"
                exists_db = self._conn.execute(
                    "SELECT 1 FROM utterances WHERE utt_id = ?", (candidate,)
                ).fetchone()
                exists_disk = bool(
                    dataset_dir is not None
                    and (dataset_dir / "master_48k" / f"{candidate}.wav").exists()
                )
                if not exists_db and not exists_disk:
                    break
                seq += 1
            self._conn.execute("UPDATE id_counter SET next_seq = ? WHERE id = 1", (seq + 1,))
            return f"utt_{seq:05d}"

    def determine_split(self, utt_id: str, session_id: str) -> str:
        sess = self._conn.execute(
            "SELECT is_validation_session FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if sess and int(sess["is_validation_session"]) == 1:
            return "val"
        if self.validation_ratio <= 0.0:
            return "train"
        # Deterministic modulus based on sequential utterance number
        try:
            num = int(utt_id.split("_")[-1])
        except ValueError:
            num = 1
        stride = max(2, round(1.0 / self.validation_ratio))
        return "val" if (num % stride == 0) else "train"

    def save_utterance(self, rec: UtteranceRecord) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO utterances (
                    utt_id, session_id, pack_id, line_index,
                    whisper_text, tts_text,
                    master_path, whisper_path, tts_path,
                    duration_s, split, flagged, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec.utt_id,
                    rec.session_id,
                    rec.pack_id,
                    rec.line_index,
                    rec.whisper_text,
                    rec.tts_text,
                    rec.master_path,
                    rec.whisper_path,
                    rec.tts_path,
                    rec.duration_s,
                    rec.split,
                    int(rec.flagged),
                    rec.created_at,
                ),
            )

    def set_pack_cursor(self, pack_id: str, line_index: int) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO pack_progress (pack_id, last_line_index, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(pack_id) DO UPDATE SET
                    last_line_index = excluded.last_line_index,
                    updated_at = excluded.updated_at
                """,
                (pack_id, max(0, int(line_index)), datetime.now(timezone.utc).isoformat()),
            )

    def get_pack_cursor(self, pack_id: str) -> int:
        row = self._conn.execute(
            "SELECT last_line_index FROM pack_progress WHERE pack_id = ?", (pack_id,)
        ).fetchone()
        return int(row["last_line_index"]) if row else 0

    def list_utterances(self, include_flagged: bool = False) -> list[UtteranceRecord]:
        sql = "SELECT * FROM utterances"
        if not include_flagged:
            sql += " WHERE flagged = 0"
        sql += " ORDER BY seq_num ASC"
        rows = self._conn.execute(sql).fetchall()
        return [
            UtteranceRecord(
                utt_id=r["utt_id"],
                session_id=r["session_id"],
                pack_id=r["pack_id"],
                line_index=int(r["line_index"]),
                whisper_text=r["whisper_text"],
                tts_text=r["tts_text"],
                master_path=r["master_path"],
                whisper_path=r["whisper_path"],
                tts_path=r["tts_path"],
                duration_s=float(r["duration_s"]),
                split=r["split"],
                flagged=bool(r["flagged"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def get_stats(self, pack_id: str | None = None, pack_total_lines: int = 0) -> dict:
        agg = self._conn.execute(
            """
            SELECT
                COUNT(*) AS total_clips,
                COALESCE(SUM(duration_s), 0.0) AS total_seconds,
                SUM(CASE WHEN split = 'train' THEN 1 ELSE 0 END) AS train_clips,
                SUM(CASE WHEN split = 'val' THEN 1 ELSE 0 END) AS val_clips
            FROM utterances
            WHERE flagged = 0
            """
        ).fetchone()
        flagged_row = self._conn.execute(
            "SELECT COUNT(*) AS flagged_clips FROM utterances WHERE flagged = 1"
        ).fetchone()
        pack_done = 0
        cursor = 0
        if pack_id:
            pr = self._conn.execute(
                "SELECT COUNT(DISTINCT line_index) AS done FROM utterances WHERE pack_id = ? AND flagged = 0",
                (pack_id,),
            ).fetchone()
            pack_done = int(pr["done"]) if pr else 0
            cursor = self.get_pack_cursor(pack_id)

        total_s = float(agg["total_seconds"] or 0.0)
        return {
            "total_clips": int(agg["total_clips"] or 0),
            "total_seconds": round(total_s, 2),
            "total_minutes": round(total_s / 60.0, 2),
            "total_hours": round(total_s / 3600.0, 3),
            "train_clips": int(agg["train_clips"] or 0),
            "val_clips": int(agg["val_clips"] or 0),
            "flagged_clips": int(flagged_row["flagged_clips"] or 0),
            "pack_done": pack_done,
            "pack_total": pack_total_lines,
            "pack_cursor": cursor,
        }
