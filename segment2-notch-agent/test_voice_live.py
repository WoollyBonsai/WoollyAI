#!/usr/bin/env python3
"""Test 1 — Live Voice Understanding Check (PipeWire Mic + Silero VAD + faster-whisper-large-v3-turbo).

Runs a lightweight WebSocket server on ws://127.0.0.1:8766 compatible with woolly-notch-ui
without needing llama-server loaded. Displays exactly what stock Whisper heard in the
Notch Answer card so you can evaluate baseline transcription accuracy on your voice.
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
from woolly_agent.voice_io.stt import FasterWhisperSTT, SileroStreamVAD


class LiveVoiceTestServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8766) -> None:
        self.cfg = load_config()
        self.host = host
        self.port = port
        self.audio = create_audio_input_adapter("auto")
        self.vad = SileroStreamVAD(
            threshold=self.cfg.stt_vad_threshold,
            silence_stop_ms=1100,
        )
        print(f"Loading STT model from {self.cfg.stt_model_path} ({self.cfg.stt_device}/{self.cfg.stt_compute_type})...")
        t0 = time.monotonic()
        self.stt = FasterWhisperSTT(
            model_path=self.cfg.stt_model_path,
            device=self.cfg.stt_device,
            compute_type=self.cfg.stt_compute_type,
            language=self.cfg.stt_language,
        )
        # Pre-warm model so first spoken turn transcribes immediately
        self.stt._ensure_loaded()
        print(f"STT model loaded in {time.monotonic() - t0:.2f}s.")

        self.ws_clients: set[ServerConnection] = set()
        self.is_listening = False
        self.loop: asyncio.AbstractEventLoop | None = None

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
        print("[VoiceTest] Listening... speak into your mic.")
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
            if self.loop is not None:
                asyncio.run_coroutine_threadsafe(
                    self.broadcast({
                        "type": "audio_level",
                        "rms_dbfs": rms_db,
                        "bars": bars,
                        "partial_transcript": "",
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
        text = await loop.run_in_executor(None, self.stt.transcribe, pcm, 16000)
        elapsed_s = time.monotonic() - t0
        print(f"[VoiceTest] ({dur_s:.2f}s audio -> {elapsed_s:.2f}s stt) Heard: {text!r}")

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
            f"*Clip: {dur_s:.1f}s · Transcribed in {elapsed_s:.2f}s (`faster-whisper-large-v3-turbo` CPU)*"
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
        print("Notch UI connected to Live Voice Test server!")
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
            print(f"Live Voice Test server ready on ws://{self.host}:{self.port}")
            await asyncio.Future()


def main() -> None:
    parser = argparse.ArgumentParser(description="Woolly Test 1 — Live Voice STT Check")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    srv = LiveVoiceTestServer(host=args.host, port=args.port)
    asyncio.run(srv.serve())


if __name__ == "__main__":
    main()
