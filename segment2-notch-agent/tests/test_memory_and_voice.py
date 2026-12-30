"""Tests for SQLite+FTS5 tiered memory, Silero VAD streaming, and disabled TTS."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import numpy as np

SEG2_DIR = Path(__file__).resolve().parents[1]
if str(SEG2_DIR) not in sys.path:
    sys.path.insert(0, str(SEG2_DIR))

from woolly_agent.memory.store import TieredMemoryStore
from woolly_agent.voice_io.stt import ContinuousStreamingTranscriber, MockSTTProvider, SileroStreamVAD
from woolly_agent.voice_io.tts import DisabledTTSProvider


def test_sqlite_fts5_memory_search(tmp_path: Path) -> None:
    store = TieredMemoryStore(tmp_path / "memory.db")
    store.save("recipe", "Rebuild Notch UI", "cmake --build build -j8", tags="qt6 wayland")
    store.save("note", "Xeon LAN IP", "192.168.1.50 runs faster-whisper", tags="network")

    hits = store.search("wayland cmake")
    assert len(hits) >= 1
    assert hits[0].title == "Rebuild Notch UI"
    store.close()


def test_silero_stream_vad_and_disabled_tts() -> None:
    vad = SileroStreamVAD(threshold=0.45, silence_stop_ms=320)
    t = np.arange(512, dtype=np.float64) / 16000.0
    voiced = (0.3 * np.sin(2.0 * np.pi * 180.0 * t) * 32767.0).astype(np.int16)
    silence = np.zeros(512, dtype=np.int16)

    # Feed speech frames
    for _ in range(10):
        rms_db, bars, stop = vad.process_chunk(voiced)
        assert len(bars) == 12
        assert rms_db > -30.0

    # Feed trailing silence until auto-stop triggers
    stopped = False
    for _ in range(25):
        _rms, _bars, stop = vad.process_chunk(silence)
        if stop:
            stopped = True
            break
    assert stopped is True

    tts = DisabledTTSProvider()
    assert tts.enabled is False
    assert asyncio.run(tts.synthesize_and_play("hello")) is None


def test_continuous_streaming_transcriber() -> None:
    stt = MockSTTProvider(fixed_text="check disk space")
    streamer = ContinuousStreamingTranscriber(stt=stt, sample_rate=16000, interval_ms=400)

    async def _run() -> str:
        partials: list[str] = []

        async def _on_partial(txt: str) -> None:
            partials.append(txt)

        loop = asyncio.get_running_loop()
        streamer.start(loop, on_partial=_on_partial)
        # Feed 1.0s of audio
        chunk = np.zeros(3200, dtype=np.int16)
        for _ in range(5):
            streamer.feed(chunk)
            await asyncio.sleep(0.08)
        final_text = await streamer.finish(loop)
        assert len(partials) >= 1
        return final_text

    res = asyncio.run(_run())
    assert res == "check disk space"

