"""SQLite + FTS5 tiered memory keeping active LLM VRAM context compact."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(slots=True)
class MemoryItem:
    item_id: str
    kind: str  # "note" | "recipe" | "workspace"
    title: str
    content: str
    tags: str
    created_at: str


class TieredMemoryStore:
    """Stores persistent notes, verified command recipes, and workspace context in SQLite+FTS5."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._hot_cache: dict[str, list[MemoryItem]] = {}
        self._init_schema()

    def close(self) -> None:
        self._conn.close()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS memory_items (
                    item_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL CHECK(kind IN ('note', 'recipe', 'workspace')),
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                    item_id UNINDEXED,
                    kind,
                    title,
                    content,
                    tags,
                    content='memory_items',
                    content_rowid='rowid'
                );
                CREATE TRIGGER IF NOT EXISTS memory_ai AFTER INSERT ON memory_items BEGIN
                    INSERT INTO memory_fts(rowid, item_id, kind, title, content, tags)
                    VALUES (new.rowid, new.item_id, new.kind, new.title, new.content, new.tags);
                END;
                CREATE TRIGGER IF NOT EXISTS memory_ad AFTER DELETE ON memory_items BEGIN
                    INSERT INTO memory_fts(memory_fts, rowid, item_id, kind, title, content, tags)
                    VALUES ('delete', old.rowid, old.item_id, old.kind, old.title, old.content, old.tags);
                END;
                """
            )

    def save(self, kind: str, title: str, content: str, tags: str = "") -> MemoryItem:
        if kind not in ("note", "recipe", "workspace"):
            raise ValueError(f"Unsupported memory kind: {kind}")
        item = MemoryItem(
            item_id=f"mem_{uuid.uuid4().hex[:10]}",
            kind=kind,
            title=title.strip(),
            content=content.strip(),
            tags=tags.strip(),
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        with self._conn:
            self._conn.execute(
                "INSERT INTO memory_items (item_id, kind, title, content, tags, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (item.item_id, item.kind, item.title, item.content, item.tags, item.created_at),
            )
        self._hot_cache.clear()
        return item

    def search(self, query: str, limit: int = 5) -> list[MemoryItem]:
        clean = " ".join(tok for tok in query.replace('"', " ").split() if len(tok) >= 2)
        if not clean:
            return self.recent(limit=limit)
        cache_key = f"{clean}::{limit}"
        if cache_key in self._hot_cache:
            return self._hot_cache[cache_key]

        # Build safe FTS5 OR query across tokens
        fts_expr = " OR ".join(f'"{t}"*' for t in clean.split()[:8])
        rows = self._conn.execute(
            """
            SELECT m.*
            FROM memory_fts f
            JOIN memory_items m ON m.item_id = f.item_id
            WHERE memory_fts MATCH ?
            ORDER BY bm25(memory_fts)
            LIMIT ?
            """,
            (fts_expr, limit),
        ).fetchall()
        items = [
            MemoryItem(
                item_id=r["item_id"],
                kind=r["kind"],
                title=r["title"],
                content=r["content"],
                tags=r["tags"],
                created_at=r["created_at"],
            )
            for r in rows
        ]
        self._hot_cache[cache_key] = items
        return items

    def recent(self, limit: int = 5) -> list[MemoryItem]:
        rows = self._conn.execute(
            "SELECT * FROM memory_items ORDER BY rowid DESC LIMIT ?", (limit,)
        ).fetchall()
        return [
            MemoryItem(
                item_id=r["item_id"],
                kind=r["kind"],
                title=r["title"],
                content=r["content"],
                tags=r["tags"],
                created_at=r["created_at"],
            )
            for r in rows
        ]
