"""FastAPI backend driving native OS audio capture, Silero VAD, FFmpeg export, and Karaoke UI."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, HTTPException, UploadFile, File, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..audio import create_audio_backend
from ..audio.base import AudioBackend, analyze_calibration, pcm16_to_dbfs, write_pcm16_wav
from ..config import VoiceStudioConfig, load_config
from ..packs.loader import import_custom_pack, list_packs, load_pack_file
from ..processing.exporter import export_utterance_audio
from ..processing.vad_trimmer import TrimResult, trim_with_silero_vad
from ..storage.db import StudioDatabase, UtteranceRecord
from ..storage.manifests import regenerate_manifests


class StartSessionReq(BaseModel):
    pack_id: str
    is_validation_session: bool = False


class StartRecordReq(BaseModel):
    device_id: str | None = None


class AcceptTakeReq(BaseModel):
    session_id: str
    pack_id: str
    line_index: int
    whisper_text: str
    tts_text: str = ""
    flagged: bool = False


class CursorReq(BaseModel):
    pack_id: str
    line_index: int


class CalibrateReq(BaseModel):
    device_id: str | None = None
    seconds: float = 5.0


class StudioRuntime:
    """Holds active audio backend, DB, pending take buffer, and WebSocket subscribers."""

    def __init__(self, cfg: VoiceStudioConfig, audio_backend: AudioBackend | None = None) -> None:
        self.cfg = cfg
        self.cfg.dataset_dir.mkdir(parents=True, exist_ok=True)
        self.audio = audio_backend or create_audio_backend(cfg.audio_backend)
        self.db = StudioDatabase(cfg.dataset_dir / "studio.db", validation_ratio=cfg.validation_ratio)
        self.temp_dir = cfg.dataset_dir / "_tmp"
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        self.is_recording = False
        self.record_started_at = 0.0
        self.pending_trim: TrimResult | None = None
        self.pending_preview_wav = self.temp_dir / "pending_preview.wav"
        self.ws_clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def broadcast_sync(self, payload: dict[str, Any]) -> None:
        if self.loop is None or not self.ws_clients:
            return
        msg = json.dumps(payload)

        async def _send_all() -> None:
            dead: list[WebSocket] = []
            for ws in list(self.ws_clients):
                try:
                    await ws.send_text(msg)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self.ws_clients.discard(ws)

        asyncio.run_coroutine_threadsafe(_send_all(), self.loop)


def create_app(config: VoiceStudioConfig | None = None, audio_backend: AudioBackend | None = None) -> FastAPI:
    cfg = config or load_config()
    rt = StudioRuntime(cfg, audio_backend=audio_backend)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        rt.loop = asyncio.get_running_loop()
        try:
            yield
        finally:
            if rt.is_recording:
                try:
                    rt.audio.stop_capture()
                except Exception:
                    pass
            rt.db.close()

    app = FastAPI(title="Woolly Voice Studio", version="0.1.0", lifespan=lifespan)
    static_dir = Path(__file__).parent / "static"

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.get("/assets/logo.svg")
    def logo() -> FileResponse:
        if cfg.logo_path.is_file():
            return FileResponse(cfg.logo_path)
        raise HTTPException(status_code=404, detail="Logo not found")

    @app.get("/api/devices")
    def get_devices() -> dict:
        devs = rt.audio.list_devices()
        return {
            "backend": rt.audio.name,
            "devices": [
                {"id": d.id, "name": d.name, "is_default": d.is_default}
                for d in devs
            ],
        }

    @app.get("/api/packs")
    def get_packs() -> dict:
        packs = list_packs(cfg.scripts_dir)
        out = []
        for p in packs:
            cursor = rt.db.get_pack_cursor(p.pack_id)
            out.append({
                "pack_id": p.pack_id,
                "title": p.title,
                "line_count": len(p.lines),
                "cursor": min(cursor, max(0, len(p.lines) - 1)),
                "lines": p.lines,
            })
        return {"packs": out}

    @app.post("/api/packs/import")
    async def import_pack(file: UploadFile = File(...)) -> dict:
        raw = await file.read()
        text = raw.decode("utf-8", errors="replace")
        try:
            pack = import_custom_pack(cfg.scripts_dir, file.filename or "custom.txt", text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "pack_id": pack.pack_id,
            "title": pack.title,
            "line_count": len(pack.lines),
            "cursor": 0,
            "lines": pack.lines,
        }

    @app.post("/api/session/start")
    def start_session(req: StartSessionReq) -> dict:
        packs = {p.pack_id: p for p in list_packs(cfg.scripts_dir)}
        pack = packs.get(req.pack_id)
        if not pack:
            raise HTTPException(status_code=404, detail=f"Pack '{req.pack_id}' not found")
        sid = rt.db.create_session(req.pack_id, is_validation_session=req.is_validation_session)
        stats = rt.db.get_stats(pack_id=req.pack_id, pack_total_lines=len(pack.lines))
        return {"session_id": sid, "stats": stats}

    @app.get("/api/stats")
    def get_stats(pack_id: str | None = None) -> dict:
        total_lines = 0
        if pack_id:
            packs = {p.pack_id: p for p in list_packs(cfg.scripts_dir)}
            if pack_id in packs:
                total_lines = len(packs[pack_id].lines)
        return rt.db.get_stats(pack_id=pack_id, pack_total_lines=total_lines)

    @app.post("/api/cursor")
    def update_cursor(req: CursorReq) -> dict:
        rt.db.set_pack_cursor(req.pack_id, req.line_index)
        return {"ok": True}

    @app.post("/api/calibrate")
    def run_calibration(req: CalibrateReq) -> dict:
        if rt.is_recording:
            raise HTTPException(status_code=409, detail="Stop active recording before calibrating.")
        seconds = max(1.0, min(8.0, req.seconds))
        samples = rt.audio.record_fixed(
            seconds=seconds,
            sample_rate=cfg.sample_rate,
            channels=cfg.channels,
            device_id=req.device_id,
        )
        report = analyze_calibration(samples, sample_rate=cfg.sample_rate)
        return report.to_dict()

    @app.post("/api/record/start")
    def record_start(req: StartRecordReq) -> dict:
        if rt.is_recording:
            raise HTTPException(status_code=409, detail="Recording already active")
        rt.pending_trim = None
        rt.is_recording = True
        rt.record_started_at = time.monotonic()

        def _on_chunk(chunk: np.ndarray) -> None:
            rms_db, peak_db, clipping = pcm16_to_dbfs(chunk)
            elapsed = time.monotonic() - rt.record_started_at
            rt.broadcast_sync({
                "type": "meter",
                "rms_dbfs": rms_db,
                "peak_dbfs": peak_db,
                "clipping": clipping > 0 or peak_db > -1.0,
                "elapsed_s": round(elapsed, 2),
            })

        rt.audio.start_capture(
            sample_rate=cfg.sample_rate,
            channels=cfg.channels,
            device_id=req.device_id,
            on_chunk=_on_chunk,
        )
        return {"ok": True, "sample_rate": cfg.sample_rate}

    @app.post("/api/record/stop")
    def record_stop() -> dict:
        if not rt.is_recording:
            raise HTTPException(status_code=409, detail="No active recording")
        raw_pcm = rt.audio.stop_capture()
        rt.is_recording = False

        trim_res = trim_with_silero_vad(
            raw_pcm,
            sample_rate=cfg.sample_rate,
            padding_ms=cfg.vad_padding_ms,
        )
        rt.pending_trim = trim_res
        write_pcm16_wav(rt.pending_preview_wav, trim_res.trimmed_pcm, sample_rate=cfg.sample_rate)

        return {
            "raw_duration_s": trim_res.raw_duration_s,
            "trimmed_duration_s": trim_res.trimmed_duration_s,
            "trim_start_s": trim_res.trim_start_s,
            "trim_end_s": trim_res.trim_end_s,
            "trim_start_ratio": trim_res.trim_start_ratio,
            "trim_end_ratio": trim_res.trim_end_ratio,
            "speech_detected": trim_res.speech_detected,
            "waveform_peaks": trim_res.waveform_peaks,
            "vad_engine": trim_res.vad_engine,
        }

    @app.post("/api/record/playback")
    def record_playback() -> dict:
        if not rt.pending_preview_wav.is_file():
            raise HTTPException(status_code=404, detail="No trimmed take ready for playback")
        rt.audio.play_wav(rt.pending_preview_wav)
        return {"ok": True}

    @app.post("/api/record/accept")
    def record_accept(req: AcceptTakeReq) -> dict:
        if rt.pending_trim is None:
            raise HTTPException(status_code=409, detail="No recorded take to save")
        trim_res = rt.pending_trim
        utt_id = rt.db.allocate_next_utt_id(cfg.dataset_dir)
        split = rt.db.determine_split(utt_id, req.session_id)

        exported = export_utterance_audio(
            utt_id=utt_id,
            trimmed_pcm16=trim_res.trimmed_pcm,
            dataset_dir=cfg.dataset_dir,
            source_sample_rate=cfg.sample_rate,
            tts_target_lufs=cfg.tts_target_lufs,
        )

        rec = UtteranceRecord(
            utt_id=utt_id,
            session_id=req.session_id,
            pack_id=req.pack_id,
            line_index=req.line_index,
            whisper_text=req.whisper_text.strip(),
            tts_text=(req.tts_text.strip() or req.whisper_text.strip()),
            master_path=str(exported.master_48k_path),
            whisper_path=str(exported.whisper_16k_path),
            tts_path=str(exported.tts_24k_path),
            duration_s=exported.duration_s,
            split=split,
            flagged=req.flagged,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        rt.db.save_utterance(rec)
        rt.db.set_pack_cursor(req.pack_id, req.line_index + 1)
        regenerate_manifests(rt.db, cfg.dataset_dir)
        rt.pending_trim = None

        packs = {p.pack_id: p for p in list_packs(cfg.scripts_dir)}
        total_lines = len(packs[req.pack_id].lines) if req.pack_id in packs else 0
        return {
            "saved": rec.to_dict(),
            "stats": rt.db.get_stats(pack_id=req.pack_id, pack_total_lines=total_lines),
        }

    @app.post("/api/record/discard")
    def record_discard() -> dict:
        rt.pending_trim = None
        return {"ok": True}

    @app.post("/api/kaggle/export")
    def export_kaggle() -> dict:
        import sys
        seg1_root = str(Path(__file__).resolve().parents[2])
        if seg1_root not in sys.path:
            sys.path.insert(0, seg1_root)
        from training.export_kaggle_bundle import build_kaggle_bundle

        out_zip = cfg.dataset_dir / "woolly_kaggle_whisper_bundle.zip"
        try:
            report = build_kaggle_bundle(cfg.dataset_dir, out_zip)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return report

    @app.websocket("/ws/studio")
    async def ws_studio(websocket: WebSocket) -> None:
        await websocket.accept()
        rt.ws_clients.add(websocket)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            rt.ws_clients.discard(websocket)

    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    return app
