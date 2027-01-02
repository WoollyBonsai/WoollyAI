"""Woolly Local AI — Segment 2 Local Agent Daemon.

Runs 100% locally on 127.0.0.1 by default:
- WebSocket UI server (`ws://127.0.0.1:8766`)
- A2A Agent Card & task server (`http://127.0.0.1:8767`)
- Voice I/O (PipeWire + Silero VAD auto-stop + faster-whisper CPU int8)
- Deterministic State Machine + AST Safety Gate + SQLite FTS5 Memory + Audit Log
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import uvicorn
import websockets
from websockets.asyncio.server import ServerConnection

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from woolly_agent.a2a.brain_router import BrainRouter
from woolly_agent.a2a.server import A2ABrainClient, create_a2a_app
from woolly_agent.adapters.atspi_tree import AtspiWaylandTreeAdapter
from woolly_agent.adapters.audio_input import AudioInputAdapter, create_audio_input_adapter
from woolly_agent.adapters.gui_input import YdotoolWaylandInputAdapter
from woolly_agent.adapters.privilege import LinuxPolkitAdapter
from woolly_agent.adapters.screen import SpectacleWaylandAdapter, create_screen_adapter
from woolly_agent.adapters.system_actions import FedoraKDEActionsAdapter
from woolly_agent.agent.state_machine import AgentOrchestrator
from woolly_agent.agent.tools import ToolRegistry
from woolly_agent.config import AgentConfig, load_config
from woolly_agent.llm.llama_client import LlamaServerClient, LLMClient
from woolly_agent.mcp_bridge.client import load_mcp_registry
from woolly_agent.memory.audit import AuditLogger
from woolly_agent.memory.profiler import write_and_index_profile
from woolly_agent.memory.store import TieredMemoryStore
from woolly_agent.memory.traces import TraceRecorder
from woolly_agent.safety_gate import SafetyGate
from woolly_agent.vision import CascadedDesktopPerception
from woolly_agent.voice_io.stt import (
    ContinuousStreamingTranscriber,
    STTProvider,
    SileroStreamVAD,
    create_stt_provider,
)
from woolly_agent.voice_io.tts import TTSProvider, create_tts_provider


class WoollyDaemon:
    def __init__(
        self,
        cfg: AgentConfig,
        llm: LLMClient | None = None,
        stt: STTProvider | None = None,
        tts: TTSProvider | None = None,
        audio_input: AudioInputAdapter | None = None,
    ) -> None:
        self.cfg = cfg
        self.memory = TieredMemoryStore(cfg.memory_db_path)
        self.memory.index_directory(cfg.repo_root, extensions=(".md", ".toml"), max_files=25)
        write_and_index_profile(cfg.repo_root, self.memory)
        self.audit = AuditLogger(cfg.audit_log_path)
        self.trace_recorder = TraceRecorder(cfg.audit_log_path.parent / "traces.jsonl")
        self.safety_gate = SafetyGate(allowed_workspaces=cfg.allowed_workspaces)
        self.elevation = LinuxPolkitAdapter()
        self._offline_lock = cfg.offline_only_lock
        screen_adapter = create_screen_adapter(cfg.vision_backend)
        self.perception = CascadedDesktopPerception(
            atspi_adapter=AtspiWaylandTreeAdapter(),
            screen_adapter=screen_adapter,
            max_width=cfg.vision_max_width,
        )
        self.gui_input = YdotoolWaylandInputAdapter()
        self.mcp_servers = load_mcp_registry(cfg.mcp_servers_config, repo_root=cfg.repo_root)
        self.brain_router = BrainRouter(
            workspace=cfg.repo_root,
            a2a_endpoint_url=cfg.antigravity_a2a_url,
            claude_command=cfg.claude_code_command,
            offline_lock_getter=lambda: self.orchestrator.offline_only_lock,
            agy_mode=cfg.agy_mode,
        )
        self.brain_client = self.brain_router.a2a_client
        self.tools = ToolRegistry(
            allowed_workspaces=cfg.allowed_workspaces,
            safety_gate=self.safety_gate,
            elevation_adapter=self.elevation,
            memory_store=self.memory,
            max_stdout_bytes=cfg.max_stdout_bytes,
            max_stderr_bytes=cfg.max_stderr_bytes,
            offline_lock_getter=lambda: self.orchestrator.offline_only_lock,
            perception=self.perception,
            gui_input=self.gui_input,
            gui_control_enabled_getter=lambda: self.cfg.gui_control_enabled,
            external_mcp_servers=self.mcp_servers,
            brain_router=self.brain_router,
            system_actions=FedoraKDEActionsAdapter(screen_adapter=screen_adapter),
        )
        self.llm = llm or LlamaServerClient(
            base_url=cfg.llm_base_url,
            model_name=cfg.llm_model_name,
            reasoning_off=cfg.llm_reasoning_off,
            temperature=cfg.llm_temperature,
            max_tokens=cfg.llm_max_tokens,
            timeout_seconds=cfg.llm_timeout_seconds,
        )
        self.stt = stt or create_stt_provider(
            backend=cfg.stt_backend,
            model_path=cfg.stt_model_path,
            remote_url=cfg.stt_remote_url,
            whisper_server_url=cfg.stt_whisper_server_url,
            device=cfg.stt_device,
            compute_type=cfg.stt_compute_type,
            language=cfg.stt_language,
        )
        self.tts: TTSProvider = tts or create_tts_provider(
            provider=cfg.tts_provider,
            model_path=cfg.tts_model_path,
            voices_path=cfg.tts_voices_path,
            voice=cfg.tts_voice,
            speed=cfg.tts_speed,
            lang=cfg.tts_lang,
        )
        self._tts_task: asyncio.Task | None = None
        self.audio_input = audio_input or create_audio_input_adapter()
        self.vad = SileroStreamVAD(
            threshold=cfg.stt_vad_threshold,
            silence_stop_ms=cfg.stt_vad_silence_ms,
        )
        self.streamer = ContinuousStreamingTranscriber(
            stt=self.stt,
            sample_rate=16000,
            interval_ms=cfg.stt_streaming_interval_ms,
        )
        self._latest_bars: list[float] = [0.08] * 12
        self._latest_rms_db: float = -96.0

        self.ws_clients: set[ServerConnection] = set()
        self.pending_confirms: dict[str, asyncio.Future[tuple[bool, str | None]]] = {}
        self.is_listening = False
        self.is_dictation = False
        self.active_turn_task: asyncio.Task | None = None
        self.loop: asyncio.AbstractEventLoop | None = None

        self.orchestrator = AgentOrchestrator(
            llm=self.llm,
            tools=self.tools,
            memory=self.memory,
            audit=self.audit,
            max_steps=cfg.max_steps,
            offline_only_lock=cfg.offline_only_lock,
            consecutive_failures_trigger=cfg.consecutive_failures_trigger,
            on_event=self.broadcast,
            on_confirm=self.request_ui_confirm,
            on_brain_escalate=self._escalate_to_brain,
            trace_recorder=self.trace_recorder,
        )

    async def _escalate_to_brain(self, prompt: str, failure_summary: str) -> str:
        used_prov, reply = await self.brain_router.ask(prompt, context=failure_summary, provider="auto")
        return f"[{used_prov}]\n{reply}"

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

    async def request_ui_confirm(self, payload: dict[str, Any]) -> tuple[bool, str | None]:
        if not self.ws_clients:
            # Fail closed when no interactive UI is connected
            return False, None
        req_id = payload["request_id"]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[tuple[bool, str | None]] = loop.create_future()
        self.pending_confirms[req_id] = fut
        await self.broadcast(payload)
        try:
            return await asyncio.wait_for(fut, timeout=120.0)
        except asyncio.TimeoutError:
            return False, None
        finally:
            self.pending_confirms.pop(req_id, None)

    async def start_listening(self, dictation: bool = False) -> None:
        if self.is_listening:
            return
        await self.tts.stop()
        self.is_listening = True
        self.is_dictation = dictation
        self.vad.reset()
        assert self.loop is not None

        async def _on_partial(text: str) -> None:
            await self.broadcast({
                "type": "audio_level",
                "rms_dbfs": self._latest_rms_db,
                "bars": self._latest_bars,
                "partial_transcript": text,
            })

        self.streamer.start(self.loop, on_partial=_on_partial)

        await self.broadcast({
            "type": "state_changed",
            "state": "listening",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "",
            "offline_only_lock": self.orchestrator.offline_only_lock,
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
                    asyncio.run_coroutine_threadsafe(self.stop_listening_and_run(), self.loop)

        self.audio_input.start_stream(sample_rate=16000, on_chunk=_on_chunk)

    async def _run_turn_and_speak(self, text: str, transcribed_from_voice: bool) -> None:
        result = await self.orchestrator.run_turn(text, transcribed_from_voice=transcribed_from_voice)
        if result.markdown and self.tts.enabled and self.cfg.tts_auto_speak:
            if self._tts_task is not None and not self._tts_task.done():
                await self.tts.stop()
            self._tts_task = asyncio.create_task(self.tts.synthesize_and_play(result.markdown))

    async def stop_listening_and_run(self) -> None:
        if not self.is_listening:
            return
        self.is_listening = False
        dictation_mode = self.is_dictation
        self.is_dictation = False
        pcm = self.audio_input.stop_stream()
        await self.broadcast({
            "type": "state_changed",
            "state": "thinking",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "Typing dictation..." if dictation_mode else "",
            "offline_only_lock": self.orchestrator.offline_only_lock,
        })
        loop = asyncio.get_running_loop()
        transcript = await self.streamer.finish(loop, final_pcm=pcm)
        if not transcript:
            await self.broadcast({
                "type": "state_changed",
                "state": "idle",
                "mode": "offline_local",
                "brain_provider": "none",
                "status_text": "Ready",
                "offline_only_lock": self.orchestrator.offline_only_lock,
            })
            return
        if dictation_mode:
            if self.cfg.gui_control_enabled:
                try:
                    await asyncio.to_thread(self.gui_input.type_text, transcript)
                    reply = f"Typed into active window: {transcript}"
                except Exception as exc:
                    reply = f"Dictation typing failed: {exc}\n\nTranscript: {transcript}"
            else:
                reply = f"Voice-type disabled (`[gui_control].enabled = false`). Transcript:\n{transcript}"
            await self.broadcast({"type": "response_done", "markdown": reply, "tools_used": ["gui_action"]})
            await self.broadcast({
                "type": "state_changed",
                "state": "idle",
                "mode": "offline_local",
                "brain_provider": "none",
                "status_text": "Ready",
                "offline_only_lock": self.orchestrator.offline_only_lock,
            })
            return
        self.active_turn_task = asyncio.create_task(self._run_turn_and_speak(transcript, transcribed_from_voice=True))

    async def handle_ws_message(self, raw: str) -> None:
        msg = json.loads(raw)
        mtype = msg.get("type")
        if mtype == "ping":
            await self.broadcast({"type": "pong"})
        elif mtype == "play_greeting":
            if self.tts.enabled and self.cfg.tts_startup_greeting:
                self._tts_task = asyncio.create_task(self.tts.synthesize_and_play(self.cfg.tts_startup_greeting))
        elif mtype == "start_listening":
            await self.start_listening(dictation=bool(msg.get("dictate", False)))
        elif mtype == "start_dictation":
            await self.start_listening(dictation=True)
        elif mtype == "stop_listening":
            await self.stop_listening_and_run()
        elif mtype == "submit_text":
            text = str(msg.get("text", "")).strip()
            if text:
                await self.tts.stop()
                self.active_turn_task = asyncio.create_task(self._run_turn_and_speak(text, transcribed_from_voice=False))
        elif mtype == "confirm_decision":
            req_id = str(msg.get("request_id", ""))
            approved = bool(msg.get("approved", False))
            password = msg.get("password")
            pw_str = str(password) if (approved and password) else None
            fut = self.pending_confirms.get(req_id)
            if fut is not None and not fut.done():
                fut.set_result((approved, pw_str))
            del password, pw_str
        elif mtype == "toggle_offline_lock":
            enabled = bool(msg.get("enabled", True))
            self.orchestrator.offline_only_lock = enabled
            self.brain_client.offline_only_lock = enabled
            self.audit.record("offline_lock_changed", {"offline_only_lock": enabled})
            await self.broadcast({
                "type": "state_changed",
                "state": "idle",
                "mode": "offline_local",
                "brain_provider": "none",
                "status_text": f"Offline lock {'ON' if enabled else 'OFF'}",
                "offline_only_lock": enabled,
            })
        elif mtype == "cancel_turn":
            await self.tts.stop()
            for req_id, fut in list(self.pending_confirms.items()):
                if not fut.done():
                    fut.set_result((False, None))
            if self.is_listening:
                self.is_listening = False
                self.audio_input.stop_stream()
            await self.broadcast({
                "type": "state_changed",
                "state": "idle",
                "mode": "offline_local",
                "brain_provider": "none",
                "status_text": "Cancelled",
                "offline_only_lock": self.orchestrator.offline_only_lock,
            })

    async def ws_handler(self, websocket: ServerConnection) -> None:
        self.ws_clients.add(websocket)
        try:
            await websocket.send(json.dumps({
                "type": "state_changed",
                "state": "idle",
                "mode": self.orchestrator.mode,
                "brain_provider": self.orchestrator.brain_provider,
                "status_text": "Ready",
                "offline_only_lock": self.orchestrator.offline_only_lock,
            }))
            async for raw in websocket:
                await self.handle_ws_message(str(raw))
        except websockets.ConnectionClosed:
            pass
        finally:
            self.ws_clients.discard(websocket)

    async def serve(self) -> None:
        self.loop = asyncio.get_running_loop()
        a2a_app = create_a2a_app(self.cfg, self.orchestrator)
        uvi_cfg = uvicorn.Config(
            a2a_app,
            host=self.cfg.a2a_host,
            port=self.cfg.a2a_port,
            log_level="warning",
        )
        uvi_srv = uvicorn.Server(uvi_cfg)
        ws_srv = await websockets.serve(self.ws_handler, self.cfg.ws_host, self.cfg.ws_port)
        if self.tts.enabled and self.cfg.tts_speak_on_startup and self.cfg.tts_startup_greeting:
            self._tts_task = asyncio.create_task(self.tts.synthesize_and_play(self.cfg.tts_startup_greeting))
        print(
            f"Woolly Agent Daemon listening:\n"
            f"  WebSocket UI: ws://{self.cfg.ws_host}:{self.cfg.ws_port}\n"
            f"  A2A Endpoint: http://{self.cfg.a2a_host}:{self.cfg.a2a_port}/.well-known/agent-card.json\n"
            f"  Offline Lock: {self.orchestrator.offline_only_lock}"
        )
        try:
            await uvi_srv.serve()
        finally:
            ws_srv.close()
            await ws_srv.wait_closed()
            self.memory.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Woolly Local AI Agent Daemon (Segment 2)")
    parser.add_argument("--config", type=Path, default=None)
    args = parser.parse_args()
    cfg = load_config(args.config)
    daemon = WoollyDaemon(cfg)
    asyncio.run(daemon.serve())


if __name__ == "__main__":
    main()
