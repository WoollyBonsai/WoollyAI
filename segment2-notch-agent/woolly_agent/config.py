"""Configuration loader for Segment 2 Notch Agent."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class AgentConfig:
    repo_root: Path
    # LLM
    llm_base_url: str = "http://127.0.0.1:8080"
    llm_model_path: Path = Path("models/llm/Qwen3.5-9B-UD-Q4_K_XL.gguf")
    llm_model_name: str = "Qwen3.5-9B"
    llm_context_length: int = 8192
    llm_reasoning_off: bool = True
    llm_temperature: float = 0.15
    llm_max_tokens: int = 1024
    llm_timeout_seconds: float = 60.0
    # STT
    stt_model_path: str = "models/stt/faster-whisper-large-v3-turbo"
    stt_remote_url: str = "http://192.168.1.50:8090/transcribe"
    stt_whisper_server_url: str = "http://127.0.0.1:8091/inference"
    stt_backend: str = "whisper_cpp_vulkan"
    stt_device: str = "cpu"
    stt_compute_type: str = "int8"
    stt_language: str = "en"
    stt_vad_silence_ms: int = 2600
    stt_vad_threshold: float = 0.45
    stt_streaming_interval_ms: int = 1200
    # TTS
    tts_provider: str = "kokoro"
    tts_model_path: str = "models/tts/kokoro/kokoro-v1.0.onnx"
    tts_voices_path: str = "models/tts/kokoro/voices-v1.0.npz"
    tts_voice: str = "af_heart:0.50+af_nova:0.25+af_sky:0.25"
    tts_speed: float = 1.08
    tts_lang: str = "en-us"
    tts_auto_speak: bool = True
    tts_speak_on_startup: bool = False
    tts_startup_greeting: str = "Hi!! I am Woolly, your local, on-device personal assistant! Ehehe, how can I help you today?"
    # Agent
    ws_host: str = "127.0.0.1"
    ws_port: int = 8766
    a2a_host: str = "127.0.0.1"
    a2a_port: int = 8767
    max_steps: int = 6
    max_stdout_bytes: int = 12288
    max_stderr_bytes: int = 4096
    offline_only_lock: bool = True
    allowed_workspaces: list[Path] = field(default_factory=list)
    memory_db_path: Path = Path("data/agent_memory/memory.db")
    audit_log_path: Path = Path("data/agent_memory/audit.jsonl")
    mcp_servers_config: Path = Path("segment2-notch-agent/mcp_servers.json")
    # Brain escalation
    consecutive_failures_trigger: int = 2
    antigravity_a2a_url: str = "http://127.0.0.1:8790"
    agy_mode: str = "plan"
    claude_code_command: str = "claude"
    claude_code_args: list[str] = field(default_factory=lambda: ["mcp", "serve"])
    # Future Vision & Active GUI Control (5-6 GB VRAM budget)
    vision_enabled: bool = False
    vision_backend: str = "kwin_dbus"
    vision_max_width: int = 1280
    vision_max_images_in_context: int = 2
    vram_budget_gb: float = 5.5
    gui_control_enabled: bool = True
    gui_control_backend: str = "ydotool"
    gui_control_require_confirm: bool = True


def find_repo_root(start: Path | None = None) -> Path:
    cur = (start or Path(__file__)).resolve()
    for parent in [cur, *cur.parents]:
        if (parent / "config.toml").is_file():
            return parent
    return Path.cwd().resolve()


def load_config(config_path: Path | None = None) -> AgentConfig:
    repo_root = find_repo_root(config_path)
    cfg_file = config_path or (repo_root / "config.toml")
    raw: dict = {}
    if cfg_file.is_file():
        with cfg_file.open("rb") as fh:
            raw = tomllib.load(fh)

    llm = raw.get("llm", {})
    stt = raw.get("stt", {})
    tts = raw.get("tts", {})
    ag = raw.get("agent", {})
    br = raw.get("brain_escalation", {})
    vis = raw.get("vision", {})
    gui = raw.get("gui_control", {})

    def _resolve(val: str) -> Path:
        p = Path(val)
        return p if p.is_absolute() else (repo_root / p).resolve()

    raw_ws = ag.get("allowed_workspaces", [str(repo_root)])
    allowed_ws = [_resolve(str(x)) for x in raw_ws]

    stt_path_raw = str(stt.get("model_path", "models/stt/faster-whisper-large-v3-turbo"))
    stt_path_obj = Path(stt_path_raw)
    if not stt_path_obj.is_absolute() and (repo_root / stt_path_obj).exists():
        stt_path_raw = str((repo_root / stt_path_obj).resolve())

    def _resolve_optional_str(val: str) -> str:
        if not val:
            return ""
        p = Path(val)
        return str(p if p.is_absolute() else (repo_root / p).resolve())

    return AgentConfig(
        repo_root=repo_root,
        llm_base_url=str(llm.get("base_url", "http://127.0.0.1:8080")),
        llm_model_path=_resolve(str(llm.get("model_path", "models/llm/Qwen3.5-9B-UD-Q4_K_XL.gguf"))),
        llm_model_name=str(llm.get("model_name", "Qwen3.5-9B")),
        llm_context_length=int(llm.get("context_length", 8192)),
        llm_reasoning_off=bool(llm.get("reasoning_off", True)),
        llm_temperature=float(llm.get("temperature", 0.15)),
        llm_max_tokens=int(llm.get("max_tokens", 1024)),
        llm_timeout_seconds=float(llm.get("timeout_seconds", 60.0)),
        stt_model_path=stt_path_raw,
        stt_remote_url=str(stt.get("remote_url", "http://192.168.1.50:8090/transcribe")),
        stt_whisper_server_url=str(stt.get("whisper_server_url", "http://127.0.0.1:8091/inference")),
        stt_backend=str(stt.get("backend", "whisper_cpp_vulkan")),
        stt_device=str(stt.get("device", "cpu")),
        stt_compute_type=str(stt.get("compute_type", "int8")),
        stt_language=str(stt.get("language", "en")),
        stt_vad_silence_ms=int(stt.get("vad_silence_ms", 2600)),
        stt_vad_threshold=float(stt.get("vad_threshold", 0.45)),
        stt_streaming_interval_ms=int(stt.get("streaming_interval_ms", 1200)),
        tts_provider=str(tts.get("provider", "kokoro")),
        tts_model_path=_resolve_optional_str(str(tts.get("model_path", "models/tts/kokoro/kokoro-v1.0.onnx"))),
        tts_voices_path=_resolve_optional_str(str(tts.get("voices_path", "models/tts/kokoro/voices-v1.0.npz"))),
        tts_voice=str(tts.get("voice", "af_heart:0.50+af_nova:0.25+af_sky:0.25")),
        tts_speed=float(tts.get("speed", 1.08)),
        tts_lang=str(tts.get("lang", "en-us")),
        tts_auto_speak=bool(tts.get("auto_speak", True)),
        tts_speak_on_startup=bool(tts.get("speak_on_startup", False)),
        tts_startup_greeting=str(tts.get("startup_greeting", "Hi!! I am Woolly, your local, on-device personal assistant! Ehehe, how can I help you today?")),
        ws_host=str(ag.get("ws_host", "127.0.0.1")),
        ws_port=int(ag.get("ws_port", 8766)),
        a2a_host=str(ag.get("a2a_host", "127.0.0.1")),
        a2a_port=int(ag.get("a2a_port", 8767)),
        max_steps=int(ag.get("max_steps", 6)),
        max_stdout_bytes=int(ag.get("max_stdout_bytes", 12288)),
        max_stderr_bytes=int(ag.get("max_stderr_bytes", 4096)),
        offline_only_lock=bool(ag.get("offline_only_lock", True)),
        allowed_workspaces=allowed_ws,
        memory_db_path=_resolve(str(ag.get("memory_db_path", "data/agent_memory/memory.db"))),
        audit_log_path=_resolve(str(ag.get("audit_log_path", "data/agent_memory/audit.jsonl"))),
        mcp_servers_config=_resolve(str(ag.get("mcp_servers_config", "segment2-notch-agent/mcp_servers.json"))),
        consecutive_failures_trigger=int(br.get("consecutive_failures_trigger", 2)),
        antigravity_a2a_url=str(br.get("antigravity_a2a_url", "http://127.0.0.1:8790")),
        agy_mode=str(br.get("agy_mode", "plan")),
        claude_code_command=str(br.get("claude_code_command", "claude")),
        claude_code_args=[str(x) for x in br.get("claude_code_args", ["mcp", "serve"])],
        vision_enabled=bool(vis.get("enabled", False)),
        vision_backend=str(vis.get("backend", "kwin_dbus")),
        vision_max_width=int(vis.get("max_width", 1280)),
        vision_max_images_in_context=int(vis.get("max_images_in_context", 2)),
        vram_budget_gb=float(vis.get("vram_budget_gb", 5.5)),
        gui_control_enabled=bool(gui.get("enabled", True)),
        gui_control_backend=str(gui.get("backend", "ydotool")),
        gui_control_require_confirm=bool(gui.get("require_confirm_for_input", True)),
    )
