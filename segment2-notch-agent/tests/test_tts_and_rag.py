"""Tests for Kokoro TTS normalizer/voice packing, hybrid SQLite RAG, CLI help inspector, and offline web lock."""

from __future__ import annotations

import asyncio
import sqlite3
import sys
from pathlib import Path

import httpx
import numpy as np

SEG2_DIR = Path(__file__).resolve().parents[1]
if str(SEG2_DIR) not in sys.path:
    sys.path.insert(0, str(SEG2_DIR))

from woolly_agent.adapters.privilege import MockElevationAdapter
from woolly_agent.agent.tools import ToolRegistry
from woolly_agent.config import load_config
from woolly_agent.memory.store import TieredMemoryStore
from woolly_agent.rag.lookup import parse_ddg_html, search_web_duckduckgo
from woolly_agent.safety_gate import SafetyGate
from woolly_agent.voice_io.tts import (
    MockTTSProvider,
    clean_text_for_speech,
    create_tts_provider,
)


def test_clean_text_for_speech_preserves_punctuation_and_strips_markdown() -> None:
    md = (
        "### Disk Status\n"
        "- Root partition `/` has **142 GB** free! Ready?\n"
        "See [docs](https://example.com/path) and check `df -h`.\n"
        "```bash\ndf -h /home/woolly/Work/WoollyAI/file.txt\n```"
    )
    spoken = clean_text_for_speech(md)
    assert "```" not in spoken
    assert "**" not in spoken
    assert "https://" not in spoken
    assert "Root partition / has 142 GB free! Ready?" in spoken
    assert "Code block shown on screen." in spoken
    greet = clean_text_for_speech("Hi !! <;-;> I am Woolly , Your local , on Device personal assistant.")
    assert "<;-;>" not in greet
    assert "I am Woolly" in greet


def test_mock_tts_and_config_defaults() -> None:
    cfg = load_config()
    assert cfg.tts_provider == "kokoro"
    assert cfg.tts_voice == "af_sky"

    tts = create_tts_provider("mock")
    assert isinstance(tts, MockTTSProvider)
    assert tts.enabled is True
    asyncio.run(tts.synthesize_and_play("Hello! All **systems** look clean."))
    assert tts.spoken_texts == ["Hello! All systems look clean."]


def test_memory_schema_migration_and_hybrid_rag(tmp_path: Path) -> None:
    db = tmp_path / "legacy_memory.db"
    # Create an older database missing 'doc' and 'web_cache' in CHECK constraint
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE memory_items (
            item_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL CHECK(kind IN ('note', 'recipe', 'workspace')),
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        INSERT INTO memory_items VALUES ('mem_old1', 'note', 'Old note', 'legacy content stays', 'tag1', '2026-01-01T00:00:00Z');
        """
    )
    conn.close()

    store = TieredMemoryStore(db)
    store.upsert("doc", "cli:systemctl", "Use systemctl --user status to check user units", tags="systemd")
    store.upsert("web_cache", "web:fedora dnf", "dnf5 uses upgrade --refresh on Fedora", tags="web_search")

    legacy = store.search("legacy content")
    assert any(item.item_id == "mem_old1" for item in legacy)

    doc_hits = store.search("systemctl user units", kind="doc")
    assert len(doc_hits) == 1
    assert doc_hits[0].title == "cli:systemctl"
    store.close()


def test_inspect_cli_help_and_offline_web_lock(tmp_path: Path) -> None:
    store = TieredMemoryStore(tmp_path / "rag.db")
    sg = SafetyGate(allowed_workspaces=[tmp_path])
    offline_flag = True
    reg = ToolRegistry(
        allowed_workspaces=[tmp_path],
        safety_gate=sg,
        elevation_adapter=MockElevationAdapter(),
        memory_store=store,
        offline_lock_getter=lambda: offline_flag,
    )

    # 1) Live CLI help inspector on python3
    args_help = reg.validate_args("inspect_cli_help", {"command": "python3", "topic": "version"})
    dec_help = reg.assess_safety("inspect_cli_help", args_help)
    res_help = asyncio.run(reg.execute("inspect_cli_help", args_help, dec_help))
    assert res_help.ok is True
    assert len(res_help.stdout) > 0
    # Cached into RAG store automatically
    cached = store.search("python3", kind="doc")
    assert len(cached) >= 1

    # 2) Web search must be blocked when offline_only_lock is True
    args_web = reg.validate_args("web_search", {"query": "fedora 42 pipewire flags"})
    dec_web = reg.assess_safety("web_search", args_web)
    res_web = asyncio.run(reg.execute("web_search", args_web, dec_web))
    assert res_web.ok is False
    assert "offline_only_lock=true" in res_web.stderr

    # 3) Mocked web search parses DDG HTML and caches into SQLite RAG when online
    fake_html = (
        '<a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.fedoraproject.org%2F">Fedora Docs</a>'
        '<a class="result__snippet" href="#">Official Fedora DNF5 reference manual.</a>'
    )
    parsed = parse_ddg_html(fake_html)
    assert parsed[0]["url"] == "https://docs.fedoraproject.org/"

    async def _mock_transport_run():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, text=fake_html))
        return await search_web_duckduckgo("dnf5 fedora", memory_store=store, transport=transport)

    hits = asyncio.run(_mock_transport_run())
    assert len(hits) == 1
    assert len(store.search("DNF5 reference", kind="web_cache")) == 1
    store.close()
