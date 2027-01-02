"""SQLite + FTS5 + lightweight lexical vector RAG store keeping active LLM VRAM compact."""

from __future__ import annotations

import math
import re
import sqlite3
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

VALID_MEMORY_KINDS = ("note", "recipe", "workspace", "doc", "web_cache")
_TOKEN_RE = re.compile(r"[a-z0-9_.\-/]{2,}")


@dataclass(slots=True)
class MemoryItem:
    item_id: str
    kind: str  # "note" | "recipe" | "workspace" | "doc" | "web_cache"
    title: str
    content: str
    tags: str
    created_at: str


@dataclass(slots=True)
class TodoItem:
    todo_id: str
    title: str
    notes: str
    priority: str  # "low" | "normal" | "high"
    due: str
    done: bool
    created_at: str
    updated_at: str


def _ngrams(text: str) -> Counter[str]:
    low = text.lower()
    counts: Counter[str] = Counter()
    words = _TOKEN_RE.findall(low)
    for w in words:
        counts[f"w:{w}"] += 2
        if len(w) >= 4:
            for i in range(len(w) - 2):
                counts[f"c:{w[i:i+3]}"] += 1
    return counts


def _cosine_similarity(q_vec: Counter[str], doc_text: str) -> float:
    if not q_vec:
        return 0.0
    d_vec = _ngrams(doc_text)
    if not d_vec:
        return 0.0
    dot = sum(q_vec[k] * d_vec.get(k, 0) for k in q_vec)
    if dot <= 0:
        return 0.0
    q_norm = math.sqrt(sum(v * v for v in q_vec.values()))
    d_norm = math.sqrt(sum(v * v for v in d_vec.values()))
    return dot / (q_norm * d_norm) if q_norm and d_norm else 0.0


class TieredMemoryStore:
    """Persistent notes, verified recipes, CLI/repo docs, and cached web snippets in SQLite+FTS5."""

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
        row = self._conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='memory_items'"
        ).fetchone()
        needs_migration = bool(row and row["sql"] and "'web_cache'" not in row["sql"])

        with self._conn:
            if needs_migration:
                self._conn.executescript(
                    """
                    DROP TRIGGER IF EXISTS memory_ai;
                    DROP TRIGGER IF EXISTS memory_ad;
                    DROP TABLE IF EXISTS memory_fts;
                    CREATE TABLE memory_items_new (
                        item_id TEXT PRIMARY KEY,
                        kind TEXT NOT NULL CHECK(kind IN ('note', 'recipe', 'workspace', 'doc', 'web_cache')),
                        title TEXT NOT NULL,
                        content TEXT NOT NULL,
                        tags TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    INSERT INTO memory_items_new (item_id, kind, title, content, tags, created_at)
                    SELECT item_id, kind, title, content, tags, created_at FROM memory_items;
                    DROP TABLE memory_items;
                    ALTER TABLE memory_items_new RENAME TO memory_items;
                    """
                )

            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS memory_items (
                    item_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL CHECK(kind IN ('note', 'recipe', 'workspace', 'doc', 'web_cache')),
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
                CREATE TABLE IF NOT EXISTS todo_items (
                    todo_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    priority TEXT NOT NULL DEFAULT 'normal' CHECK(priority IN ('low', 'normal', 'high')),
                    due TEXT NOT NULL DEFAULT '',
                    done INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            if needs_migration:
                self._conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('rebuild')")

    def save(self, kind: str, title: str, content: str, tags: str = "") -> MemoryItem:
        if kind not in VALID_MEMORY_KINDS:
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

    def upsert(self, kind: str, title: str, content: str, tags: str = "") -> MemoryItem:
        """Insert or replace an entry matching `(kind, title)` so doc re-indexing stays deduplicated."""
        if kind not in VALID_MEMORY_KINDS:
            raise ValueError(f"Unsupported memory kind: {kind}")
        clean_title = title.strip()
        with self._conn:
            self._conn.execute(
                "DELETE FROM memory_items WHERE kind = ? AND title = ?",
                (kind, clean_title),
            )
        return self.save(kind, clean_title, content, tags)

    def index_directory(
        self,
        root_dir: Path,
        extensions: tuple[str, ...] = (".md", ".txt", ".toml"),
        max_file_bytes: int = 16384,
        max_files: int = 80,
    ) -> int:
        """Index lightweight local documentation files into SQLite FTS5 (`kind='doc'`)."""
        if not root_dir.is_dir():
            return 0
        count = 0
        for path in sorted(root_dir.rglob("*")):
            if count >= max_files:
                break
            if not path.is_file() or path.suffix.lower() not in extensions:
                continue
            if any(part.startswith(".") or part in ("node_modules", "build", "__pycache__", "models", "data") for part in path.parts):
                continue
            raw = path.read_text(encoding="utf-8", errors="ignore")[:max_file_bytes].strip()
            if not raw:
                continue
            rel = str(path.relative_to(root_dir)) if path.is_relative_to(root_dir) else path.name
            self.upsert("doc", f"repo:{rel}", raw, tags="repo_doc")
            count += 1
        return count

    def search(self, query: str, limit: int = 5, kind: str | None = None) -> list[MemoryItem]:
        stop = {"what", "which", "where", "when", "who", "how", "runs", "this", "that", "these", "the", "for", "with", "and", "from", "into", "your", "my", "is", "are", "on", "in", "to", "of", "vs", "right", "now"}
        raw_tokens = re.findall(r"[a-zA-Z0-9_]{2,}", query)
        filtered = [t for t in raw_tokens if t.lower() not in stop] or raw_tokens
        clean = " ".join(filtered)
        if not clean:
            return self.recent(limit=limit, kind=kind)
        cache_key = f"{clean}::{limit}::{kind or '*'}"
        if cache_key in self._hot_cache:
            return self._hot_cache[cache_key]

        fts_expr = " OR ".join(f'"{t}"*' for t in filtered[:10])
        candidate_limit = max(limit * 4, 20)
        if kind:
            rows = self._conn.execute(
                """
                SELECT m.*, bm25(memory_fts) AS bm25_score
                FROM memory_fts f
                JOIN memory_items m ON m.item_id = f.item_id
                WHERE memory_fts MATCH ? AND m.kind = ?
                ORDER BY bm25(memory_fts)
                LIMIT ?
                """,
                (fts_expr, kind, candidate_limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT m.*, bm25(memory_fts) AS bm25_score
                FROM memory_fts f
                JOIN memory_items m ON m.item_id = f.item_id
                WHERE memory_fts MATCH ?
                ORDER BY bm25(memory_fts)
                LIMIT ?
                """,
                (fts_expr, candidate_limit),
            ).fetchall()

        q_vec = _ngrams(clean)
        scored: list[tuple[float, MemoryItem]] = []
        for idx, r in enumerate(rows):
            item = MemoryItem(
                item_id=r["item_id"],
                kind=r["kind"],
                title=r["title"],
                content=r["content"],
                tags=r["tags"],
                created_at=r["created_at"],
            )
            bm25_rank_bonus = 1.0 / (1.0 + idx)
            lex_sim = _cosine_similarity(q_vec, f"{item.title} {item.tags} {item.content[:1200]}")
            hybrid = 0.55 * bm25_rank_bonus + 0.45 * lex_sim
            scored.append((hybrid, item))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        items = [pair[1] for pair in scored[:limit]]
        self._hot_cache[cache_key] = items
        return items

    def recent(self, limit: int = 5, kind: str | None = None) -> list[MemoryItem]:
        if kind:
            rows = self._conn.execute(
                "SELECT * FROM memory_items WHERE kind = ? ORDER BY rowid DESC LIMIT ?",
                (kind, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM memory_items ORDER BY rowid DESC LIMIT ?",
                (limit,),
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

    # --- Structured Personal To-Do & Task List ---

    def add_todo(
        self,
        title: str,
        notes: str = "",
        priority: str = "normal",
        due: str = "",
    ) -> TodoItem:
        prio = priority if priority in ("low", "normal", "high") else "normal"
        now = datetime.now(timezone.utc).isoformat()
        item = TodoItem(
            todo_id=f"todo_{uuid.uuid4().hex[:8]}",
            title=title.strip(),
            notes=notes.strip(),
            priority=prio,
            due=due.strip(),
            done=False,
            created_at=now,
            updated_at=now,
        )
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO todo_items (todo_id, title, notes, priority, due, done, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (item.todo_id, item.title, item.notes, item.priority, item.due, item.created_at, item.updated_at),
            )
        return item

    def list_todos(self, include_done: bool = False, limit: int = 30) -> list[TodoItem]:
        if include_done:
            rows = self._conn.execute(
                "SELECT * FROM todo_items ORDER BY done ASC, rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM todo_items WHERE done = 0 ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            TodoItem(
                todo_id=r["todo_id"],
                title=r["title"],
                notes=r["notes"],
                priority=r["priority"],
                due=r["due"],
                done=bool(r["done"]),
                created_at=r["created_at"],
                updated_at=r["updated_at"],
            )
            for r in rows
        ]

    def complete_todo(self, todo_id_or_query: str) -> TodoItem | None:
        key = todo_id_or_query.strip()
        row = self._conn.execute(
            "SELECT * FROM todo_items WHERE todo_id = ? LIMIT 1", (key,)
        ).fetchone()
        if row is None and key:
            row = self._conn.execute(
                "SELECT * FROM todo_items WHERE done = 0 AND LOWER(title) LIKE ? ORDER BY rowid DESC LIMIT 1",
                (f"%{key.lower()}%",),
            ).fetchone()
        if row is None:
            return None
        now = datetime.now(timezone.utc).isoformat()
        with self._conn:
            self._conn.execute(
                "UPDATE todo_items SET done = 1, updated_at = ? WHERE todo_id = ?",
                (now, row["todo_id"]),
            )
        return TodoItem(
            todo_id=row["todo_id"],
            title=row["title"],
            notes=row["notes"],
            priority=row["priority"],
            due=row["due"],
            done=True,
            created_at=row["created_at"],
            updated_at=now,
        )

    def delete_todo(self, todo_id: str) -> bool:
        with self._conn:
            cur = self._conn.execute("DELETE FROM todo_items WHERE todo_id = ?", (todo_id.strip(),))
            return cur.rowcount > 0
