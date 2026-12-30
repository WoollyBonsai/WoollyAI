#!/usr/bin/env python3
"""Test 1 — Continuous Streaming Voice Check (PipeWire Mic + Silero Long-Pause VAD + Radeon 780M Vulkan STT).

Streams live partial transcripts while you speak into the Notch UI and only breaks
when you take a long pause (~2.6s silence) or press Stop.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import websockets
from websockets.asyncio.server import ServerConnection

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from woolly_agent.adapters.audio_input import create_audio_input_adapter
from woolly_agent.config import load_config
from woolly_agent.voice_io.stt import (
    ContinuousStreamingTranscriber,
    SileroStreamVAD,
    create_stt_provider,
)


class LiveVoiceTestServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8766) -> None:
        self.cfg = load_config()
        self.host = host
        self.port = port
        self.audio = create_audio_input_adapter("auto")
        self.vad = SileroStreamVAD(
            threshold=self.cfg.stt_vad_threshold,
            silence_stop_ms=self.cfg.stt_vad_silence_ms,
        )
        self.stt = create_stt_provider(
            backend=self.cfg.stt_backend,
            model_path=self.cfg.stt_model_path,
            remote_url=self.cfg.stt_remote_url,
            whisper_server_url=self.cfg.stt_whisper_server_url,
            device=self.cfg.stt_device,
            compute_type=self.cfg.stt_compute_type,
            language=self.cfg.stt_language,
        )
        self.streamer = ContinuousStreamingTranscriber(
            stt=self.stt,
            sample_rate=16000,
            interval_ms=self.cfg.stt_streaming_interval_ms,
        )
        self.ws_clients: set[ServerConnection] = set()
        self.is_listening = False
        self.loop: asyncio.AbstractEventLoop | None = None
        self._latest_rms_db = -96.0
        self._latest_bars = [0.08] * 12

    async def broadcast(self, payload: dict[str, Any]) -> None:
        if not self.ws_clients:
            return
        raw = json.dumps(payload)
        dead: list[ServerConnection] = []
        for ws in list(self.ws_clients):
            try:
                await ws.send(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.ws_clients.discard(ws)

    async def start_listening(self) -> None:
        if self.is_listening:
            return
        self.is_listening = True
        self.vad.reset()
        assert self.loop is not None

        async def _on_partial(text: str) -> None:
            print(f"[Stream Partial] {text}")
            await self.broadcast({
                "type": "audio_level",
                "rms_dbfs": self._latest_rms_db,
                "bars": self._latest_bars,
                "partial_transcript": text,
            })

        self.streamer.start(self.loop, on_partial=_on_partial)
        print(f"[VoiceTest] Streaming continuously (long pause break = {self.cfg.stt_vad_silence_ms} ms)...")
        await self.broadcast({
            "type": "state_changed",
            "state": "listening",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "",
            "offline_only_lock": True,
        })

        def _on_chunk(chunk: np.ndarray) -> None:
            rms_db, bars, should_stop = self.vad.process_chunk(chunk, sample_rate=16000)
            self._latest_rms_db = rms_db
            self._latest_bars = bars
            self.streamer.feed(chunk)
            if self.loop is not None:
                asyncio.run_coroutine_threadsafe(
                    self.broadcast({
                        "type": "audio_level",
                        "rms_dbfs": rms_db,
                        "bars": bars,
                        "partial_transcript": self.streamer.current_text(),
                    }),
                    self.loop,
                )
                if should_stop and self.is_listening:
                    asyncio.run_coroutine_threadsafe(self.stop_and_transcribe(), self.loop)

        self.audio.start_stream(sample_rate=16000, on_chunk=_on_chunk)

    async def stop_and_transcribe(self) -> None:
        if not self.is_listening:
            return
        self.is_listening = False
        pcm = self.audio.stop_stream()
        dur_s = len(pcm) / 16000.0
        await self.broadcast({
            "type": "state_changed",
            "state": "thinking",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "",
            "offline_only_lock": True,
        })

        t0 = time.monotonic()
        loop = asyncio.get_running_loop()
        text = await self.streamer.finish(loop, final_pcm=pcm)
        tail_latency = time.monotonic() - t0
        print(f"[VoiceTest FINAL] ({dur_s:.2f}s audio, tail {tail_latency:.2f}s) Heard: {text!r}")

        if not text:
            await self.broadcast({
                "type": "state_changed",
                "state": "error",
                "mode": "offline_local",
                "brain_provider": "none",
                "status_text": "No speech detected",
                "offline_only_lock": True,
            })
            return

        md = (
            f"**Heard:** {text}\n\n"
            f"*Clip: {dur_s:.1f}s · Finalize latency: {tail_latency:.2f}s (`{self.cfg.stt_backend}`)*"
        )
        await self.broadcast({
            "type": "response_done",
            "request_id": f"stt_{int(time.time())}",
            "markdown": md,
            "tools_used": [],
            "error": None,
        })

    async def handle_ws(self, ws: ServerConnection) -> None:
        self.ws_clients.add(ws)
        print("Notch UI connected to Continuous Streaming Voice Test!")
        try:
            await ws.send(json.dumps({
                "type": "state_changed",
                "state": "idle",
                "mode": "offline_local",
                "brain_provider": "none",
                "status_text": "Ready",
                "offline_only_lock": True,
            }))
            async for raw in ws:
                msg = json.loads(str(raw))
                mtype = msg.get("type")
                if mtype == "start_listening":
                    await self.start_listening()
                elif mtype == "stop_listening":
                    await self.stop_and_transcribe()
                elif mtype == "cancel_turn":
                    if self.is_listening:
                        self.is_listening = False
                        self.audio.stop_stream()
                        await self.streamer.finish(asyncio.get_running_loop())
                    await self.broadcast({
                        "type": "state_changed",
                        "state": "idle",
                        "mode": "offline_local",
                        "brain_provider": "none",
                        "status_text": "Ready",
                        "offline_only_lock": True,
                    })
                elif mtype == "submit_text":
                    await self.start_listening()
                elif mtype == "ping":
                    await ws.send(json.dumps({"type": "pong"}))
        except websockets.ConnectionClosed:
            pass
        finally:
            self.ws_clients.discard(ws)

    async def serve(self) -> None:
        self.loop = asyncio.get_running_loop()
        async with websockets.serve(self.handle_ws, self.host, self.port):
            print(f"Continuous Voice Test server ready on ws://{self.host}:{self.port} (backend={self.cfg.stt_backend})")
            await asyncio.Future()


def main() -> None:
    parser = argparse.ArgumentParser(description="Woolly Test 1 — Continuous Streaming Voice Check")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    srv = LiveVoiceTestServer(host=args.host, port=args.port)
    asyncio.run(srv.serve())


if __name__ == "__main__":
    main()
