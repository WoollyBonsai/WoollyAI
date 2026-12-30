# Woolly Local AI — System Architecture

## 1. Design Philosophy & Dual-Segment Separation

**Woolly Local AI** is structured as a strict two-segment monorepo with zero runtime coupling between segments:

- **Segment 1 (`segment1-voice-studio/`)**: Offline personal voice dataset recorder, Silero VAD + FFmpeg dual-rate exporter (`16 kHz` Whisper + `24 kHz` `-20 LUFS` TTS), and Kaggle 2× T4 `openai/whisper-large-v3-turbo` PEFT LoRA training pipeline producing a CTranslate2 FP16 checkpoint.
- **Segment 2 (`segment2-notch-agent/`)**: Offline-first local agent daemon ("Hand"), AST-based Safety Gate, SQLite+FTS5 tiered memory, built-in/external MCP + A2A Brain–Hand bridges, and an animated Wayland Notch UI.

**Contract between segments:** Segment 1 outputs a fine-tuned CTranslate2 directory (e.g. `models/stt/woolly-whisper-ct2`). Segment 2 consumes only a path string in `config.toml` (`[stt].model_path`). Neither segment imports code from the other.

```text
+-------------------------------------------------------------------+
| Segment 1: Voice Studio (Standalone Local App + Kaggle Trainer)   |
|  Native Audio Backend -> 48k WAV -> Silero VAD -> 16k + 24k WAVs  |
|  -> SQLite + CSV Manifests -> Kaggle Zip -> CTranslate2 Checkpoint|
+-------------------------------------------------------------------+
                                  |
                        (file path in config.toml)
                                  v
+-------------------------------------------------------------------+
| Segment 2: Notch Agent Suite                                      |
|  +-----------------------+    WebSocket     +------------------+  |
|  |  woolly-notch-ui      | <=============>  |  woolly-daemon   |  |
|  |  (Qt6 Quick / QML)    |  ws://127.0.0.1  |  (Python Core)   |  |
|  |  + WindowAdapter      |     :8766        |  + State Machine |  |
|  +-----------------------+                  |  + AST SafetyGate|  |
|             |                               |  + FTS5 Memory   |  |
|     KDE LayerShellQt                        |  + MCP / A2A     |  |
|     (Wayland Adapter)                       +--------+---------+  |
+------------------------------------------------------|------------+
                                                       | HTTP 127.0.0.1:8080
                                                       v
                                              +------------------+
                                              |   llama-server   |
                                              | Qwen3.5-9B GGUF  |
                                              +------------------+
```

---

## 2. Language, Framework & Dependency Choices

| Component | Language / Stack | Justification |
| :--- | :--- | :--- |
| **Segment 1 & 2 Core Logic** | **Python 3.12+** (tested on 3.14) | Unmatched ecosystem for audio/ML (`faster-whisper`, `onnxruntime` Silero VAD, `numpy`), fast SQLite+FTS5 & asyncio WebSocket/HTTP servers, clean dataclass/Pydantic schemas. |
| **Segment 1 Teleprompter UI** | **FastAPI + WebSocket + Vanilla HTML/CSS/Canvas** | Zero-CDN local web UI (`127.0.0.1:8765`). All audio capture/playback runs **natively in Python** via OS audio backends (never browser WebRTC), giving portable high-DPI waveform rendering and instant one-key ergonomics. |
| **Segment 2 Local LLM Runtime** | **`llama.cpp` (`llama-server`)** | First-class CUDA acceleration on NVIDIA RTX 5060 (8 GB VRAM), native **GBNF grammar / JSON Schema** constrained decoding, `--reasoning off` (`enable_thinking: false`), and seamless fallback to a remote Xeon LAN server via `config.toml`. |
| **Segment 2 Notch Desktop UI** | **C++20 + Qt 6 Quick / QML (`Qt6::Quick`, `Qt6::Widgets`, `Qt6::Network`, `Qt6::DBus`)** | System Qt 6.11.2 links natively to KDE Plasma 6's `org.kde.layershell` (`layer-shell-qt`) without PyPI Qt ABI mismatch. QML delivers 60+ FPS spring animations and obsidian glass rendering; C++ handles `QSystemTrayIcon`, D-Bus, and RFC 6455 WebSocket natively with minimal memory footprint. |
| **Safety AST Parser** | **Custom Recursive-Descent Shell Lexer/Parser (Python)** | Zero external binary deps; handles POSIX pipelines, chains (`&&`, `||`, `;`), subshells `(...)`, brace groups `{...}`, command substitutions `$(...)` and backticks, process substitutions `<(...)`, redirections, and wrappers (`sh -c`, `env`, `xargs`, `sudo`, `pkexec`). |

---

## 3. Core vs. Platform Adapter Architecture (Cross-OS Portability)

All business logic lives in OS-agnostic `core/` modules. OS-specific interactions are strictly isolated behind Abstract Base Classes (Python) and QML/C++ adapter interfaces (UI):

### A. Audio Capture & Playback Adapter (`AudioBackend`)
- **Interface (`shared/` / per-segment `audio/base.py`):** `list_devices()`, `start_capture(sample_rate=48000, channels=1)`, `read_chunk()`, `stop_capture()`, `play_wav(path)`.
- **Fedora Day-1 Implementation:**
  - `PipeWireNativeBackend`: spawns `pw-record --format s16 --rate 48000 --channels 1 -` (or `arecord` fallback) and `paplay` for zero-dependency raw 48 kHz PCM streaming over PipeWire.
  - `SoundDeviceBackend`: cross-platform PortAudio backend (auto-selected on Windows/macOS or when `sounddevice` is installed).
- **Future Ports:** Windows WASAPI (`sounddevice`), macOS CoreAudio (`sounddevice`).

### B. Privilege Elevation Adapter (`PrivilegeElevationAdapter`)
- **Interface (`segment2-notch-agent/woolly_agent/adapters/privilege.py`):** `elevate_and_run(argv, cwd, env_allowlist) -> ExecutionResult`.
- **Fedora KDE Day-1 Implementation (`LinuxPolkitAdapter`):** Wraps approved Tier 2 commands with `/usr/bin/pkexec` so native KDE Polkit prompts the user directly. **No sudo password is ever stored or passed through the LLM.**
- **Future Ports:**
  - `MacOSAuthorizationAdapter`: `osascript -e 'do shell script "..." with administrator privileges'` or Security Framework helper.
  - `WindowsUACAdapter`: `ShellExecuteExW` (`runas` verb) via constrained wrapper.

### C. Desktop Notch Windowing Adapter (`NotchWindowAdapter`)
- **Interface (`segment2-notch-agent/notch-ui/qml/adapters/` + `src/window_adapter.*`):**
  Exposes `anchorTopCenter(width, height)`, `setClickThrough(bool)`, `setAcceptKeyboardFocus(bool)`, and `setOverlayLayer(bool)`.
- **Fedora KDE Plasma 6 Wayland Implementation (`WaylandLayerShellAdapter`):**
  Uses `org.kde.layershell` (`LayerShellQt.Window` attached object):
  - `anchors: LayerShellQt.Window.AnchorTop`
  - `layer: LayerShellQt.Window.LayerOverlay`
  - `exclusionZone: -1` (overlay without pushing desktop panels)
  - `keyboardInteractivity`: `KeyboardInteractivityNone` in `idle`, `KeyboardInteractivityOnDemand` / `KeyboardInteractivityExclusive` in `confirm_required` & `responding`.
  - Click-through mask (`QRegion` / `Qt::WindowTransparentForInput`) toggled cleanly from C++ when `idle`.
- **Future Ports:**
  - `X11FramelessAdapter`: `Qt::FramelessWindowHint | Qt::WindowStaysOnTopHint | Qt::Tool` + `_NET_WM_WINDOW_TYPE_DOCK`.
  - `MacOSNotchAdapter`: `NSWindow` at `NSStatusWindowLevel` with `canJoinAllSpaces` positioned over the MacBook camera notch.
  - `WindowsTopmostAdapter`: `HWND_TOPMOST` + `WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TRANSPARENT` (when idle).

### D. Desktop Trigger & Tray Adapter (`DesktopTriggerAdapter`)
- **Fedora KDE Day-1:** Native `QDBusAbstractAdaptor` exposing `org.woolly.NotchAgent` (`/NotchAgent`) with `Toggle()`, `Listen()`, `Stop()`, `Show()` methods + `woolly-ctl` CLI + `QSystemTrayIcon` (KDE StatusNotifierItem).
- **Future Ports:** Global hotkey hooks via `RegisterHotKey` (Windows) / `CGEventTap` (macOS) / XDG GlobalShortcuts portal.

---

## 4. IPC & WebSocket Protocol (`ws://127.0.0.1:8766`)

All UI ↔ Daemon communication uses JSON messages validated against `shared/schemas/ws_protocol.schema.json`.

### Daemon → UI Events (`type`)
1. `state_changed`:
   ```json
   {
     "type": "state_changed",
     "state": "idle | listening | thinking | tool_running | confirm_required | responding",
     "mode": "offline_local | brain_escalated",
     "brain_provider": "none | antigravity | claude_code",
     "status_text": "Running df -h...",
     "offline_only_lock": true
   }
   ```
2. `audio_level` (streamed ~20–30 Hz while `listening`):
   ```json
   {
     "type": "audio_level",
     "rms_dbfs": -16.4,
     "bars": [0.12, 0.34, 0.58, 0.71, 0.65, 0.42, 0.28, 0.19, 0.44, 0.62, 0.31, 0.15],
     "partial_transcript": "check disk space on root"
   }
   ```
3. `confirm_required` (Safety Gate or Brain Escalation):
   ```json
   {
     "type": "confirm_required",
     "request_id": "req_8f2a1c",
     "kind": "shell_safety | brain_escalation",
     "tier": 2,
     "risk_label": "TIER 2 — SUDO / PRIVILEGE ESCALATION",
     "reason": "Command invokes privileged package/system command via sudo",
     "command": "sudo dnf check-update",
     "cwd": "/home/woolly/Work/WoollyAI",
     "explanation": "Checks for available Fedora package updates with administrator privileges."
   }
   ```
4. `response_chunk` / `response_done`:
   ```json
   {
     "type": "response_done",
     "request_id": "turn_104",
     "markdown": "Root filesystem `/` has **142G** free out of **475G** (70% used).",
     "tools_used": [{"name": "shell_exec", "tier": 0, "exit_code": 0}],
     "error": null
   }
   ```

### UI → Daemon Commands (`type`)
- `start_listening` (`{"type": "start_listening", "mode": "push_to_talk | toggle"}`)
- `stop_listening` (`{"type": "stop_listening"}`)
- `submit_text` (`{"type": "submit_text", "text": "..."}`)
- `confirm_decision` (`{"type": "confirm_decision", "request_id": "...", "approved": true | false}`)
- `cancel_turn` (`{"type": "cancel_turn"}`)
- `toggle_offline_lock` (`{"type": "toggle_offline_lock", "enabled": true | false}`)
- `ping` (`{"type": "ping"}`)

---

## 5. Vision, Screen-Reading & Active GUI Control (5–6 GB VRAM Budget)

To operate software that has neither an MCP server nor a CLI, Segment 2 is architected around a **unified 4B Vision-Language Model (VLM)** rather than stacking a separate OCR/vision processor + LLM:

### A. Why a Single 4B VLM Fits the 5–6 GB VRAM Ceiling Best
| Component | Disk Size | VRAM Footprint | Notes |
| :--- | :---: | :---: | :--- |
| **LLM Weights (`Qwen3-VL-4B-Instruct-UD-Q4_K_XL.gguf` or `Qwen3-4B`)** | `2.37 GB` | `~2.60 GB` | Fast non-thinking tool dispatch + general convo |
| **Vision Projector (`mmproj-F16.gguf`)** | `0.78 GB` | `~0.85 GB` | Loaded in `llama-server --mmproj` |
| **8K–12K Context KV Cache + Compute Buffers** | — | `~1.0–1.4 GB` | Enough room for convo + tool observations |
| **Whisper STT (`whisper-server` on AMD Radeon 780M `Vulkan0`)** | `0.57 GB` | **`0.00 GB` NVIDIA VRAM** | Runs on iGPU so NVIDIA VRAM is never split |
| **Total NVIDIA RTX 5060 VRAM** | — | **`~4.4–4.9 GB / 8.0 GB`** | Safely inside `5–6 GB` ceiling with `3+ GB` margin |

Running a separate image processor alongside a 4B LLM would consume two model graphs, add serialization hops, and tighten VRAM headroom. A single unified 4B VLM (`Qwen3-VL-4B-Instruct` or `Qwen3.5-4B` + `mmproj`) handles pure text conversations with zero vision overhead when no image is attached, and natively grounds GUI coordinates (`0..1000` normalized space) when a screenshot is attached.

### B. Anti-Hallucination Screen-Reading Strategy (On-Demand, Not 30 FPS)
Feeding continuous live screen frames into an LLM overflows an 8K–16K context window in seconds and triggers severe hallucinations. Instead, Woolly uses **bounded, event-driven visual observation**:
1. **Downscaled Capture:** Screenshots are captured on demand (`ScreenCaptureAdapter`) and resized to **`max_width = 1280 px`** (~600–900 vision tokens per frame).
2. **Sliding Visual Context:** Only the **most recent 1–2 screenshots** are retained in active LLM messages (`max_images_in_context = 2`); older frames are dropped from the turn history while keeping text observations.
3. **Active GUI Loop (`CAPTURE -> GROUND -> SAFETY_GATE -> ACT -> VERIFY`):** Every virtual mouse/keyboard action is followed by a fresh capture to verify the UI actually changed before taking the next step.

### C. Screen & Virtual Input Platform Adapters
- **Screen Capture (`woolly_agent/adapters/screen.py` -> `ScreenCaptureAdapter`):**
  - **Fedora KDE Wayland:** `SpectacleWaylandAdapter` (`spectacle -b -n -o`) + FFmpeg resize (or future PipeWire `xdg-desktop-portal` ScreenCast stream).
  - **Future Ports:** `grim` (Hyprland/Sway), DXGI / `mss` (Windows), ScreenCaptureKit / `screencapture` (macOS).
- **Virtual Keyboard & Mouse (`woolly_agent/adapters/gui_input.py` -> `GUIInputAdapter`):**
  - Accepts normalized `0..1000` coordinates from the VLM and maps them deterministically to screen pixels.
  - **Fedora Wayland:** `YdotoolWaylandInputAdapter` (`ydotool` / `/dev/uinput`) or future KDE `libei` RemoteDesktop portal.
  - **Safety Gate:** GUI actions (`gui_click`, `gui_type`, `gui_hotkey`) are disabled by default (`[gui_control].enabled = false`), require Tier 1/Tier 2 confirmation in the Notch UI when enabled, and abort immediately on `Esc`.

### D. Two-Way Brain–Hand Role Split (Ready for Antigravity)
- **Local Hand (`4B` VLM on `127.0.0.1`):** Everyday conversation, system/file/git inspection, local SQLite FTS5 memory, and local GUI visual control.
- **External Brain (Antigravity / Coding Agents over A2A + MCP):** Multi-file software engineering, deep debugging, and complex planning—to be orchestrated two-way later.

---

## 6. Security & Offline Boundaries

1. **Network Hard Lock:** By default `offline_only_lock = true` and every daemon socket binds to `127.0.0.1` only.
2. **Non-Bypassable Safety Gate:** All shell execution—whether initiated by the local Qwen3.5-9B Hand, an internal MCP call, or an escalated Antigravity/Claude Code A2A/MCP call—must pass through `SafetyGate.evaluate(command, cwd)` before any subprocess runs.
3. **Default Deny Focus:** UI confirmation dialogs always initialize keyboard focus on **Deny / Cancel (Esc)**, never on Approve.
4. **Immutable Audit Trail:** Every prompt, parsed AST command, safety tier, approval decision, exit code, and Brain escalation event is appended to `data/agent_memory/audit.jsonl`.
