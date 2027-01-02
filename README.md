# Woolly Local AI

**Woolly Local AI** is a dual-segment, offline-first personal voice studio and guarded desktop agent suite built with a strict **Core vs. Platform Adapter** architecture—implemented first for **Fedora Linux + KDE Plasma 6 (Wayland)** and designed for clean porting to other Linux desktops (GNOME, Hyprland, Sway, X11), Windows, and macOS.

- **Segment 1 (`segment1-voice-studio/`)**: Standalone Karaoke Voice Dataset Recorder & Kaggle 2× T4 Whisper LoRA Training Pipeline. Records native **48 kHz, 16-bit mono PCM WAVs** (never browser WebRTC), trims silence via **Silero VAD** with **250 ms padding**, exports **16 kHz** Whisper + **24 kHz (`-20 dB LUFS`)** TTS datasets, and packages a ready-to-train Kaggle bundle.
- **Segment 2 (`segment2-notch-agent/`)**: Offline Local Agent Daemon ("Hand") on `127.0.0.1` + AST-based Safety Gate (`Tier 0 / Tier 1 / Tier 2`) + SQLite FTS5 tiered memory + MCP & A2A Brain–Hand bridges + native **Qt6 / KDE LayerShell** animated Notch UI.

See [ARCHITECTURE.md](ARCHITECTURE.md) for protocol schemas, dependency choices, and cross-OS adapter boundaries.

---

## 1. Quick Start on Fedora KDE Plasma 6 (Wayland)

### A. Install Dependencies, Build `llama-server` & Compile the Notch UI
```bash
./scripts/setup_fedora_kde.sh
```
*(Pass `--cpu-only` when building `llama-server` on the dual-Xeon LAN server, or `--skip-llama` if you already have `llama-server` built.)*

### B. Download Offline Model Weights
```bash
python3 scripts/download_models.py
```
This downloads into `models/` (gitignored):
- **Local Hand LLM:** `models/llm/Qwen3-4B-Instruct-2507-UD-Q4_K_XL.gguf` (~2.37 GB, fits easily in 8 GB RTX 5060 VRAM with 8K+ context and `--reasoning off`)
- **Baseline STT:** `models/stt/faster-whisper-large-v3-turbo` (or `whisper.cpp` on AMD Radeon 780M iGPU Vulkan)
- **Youthful Local TTS:** `models/tts/kokoro/kokoro-v1.0.onnx` + `voices-v1.0.npz` (default `af_sky` on CPU ONNX, 0 MB GPU VRAM)

To verify downloaded weights at any time:
```bash
python3 scripts/download_models.py --verify-only
```

---

## 2. Customizing Your Logo (`assets/logo.svg`)

Woolly ships with a placeholder logo at `assets/logo.svg`. Replace it with your own `.svg` or `.png`:
1. Overwrite `assets/logo.svg`, **or** point `[general].logo_path` in `config.toml` to your custom file.
2. You can also pass `--logo /path/to/your_logo.png` directly to `woolly-notch-ui`.
Both Segment 1 (Voice Studio header) and Segment 2 (Notch UI pill, pulsing/spinning badges, and System Tray icon) load this path automatically.

---

## 3. Segment 1 — Recording Your Voice Dataset & Training on Kaggle 2× T4

### Launch the Voice Studio
```bash
python3 segment1-voice-studio/app.py
```
Open `http://127.0.0.1:8765` in your browser. All audio capture and playback run **natively in Python via PipeWire (`pw-record` / `paplay`)**—not browser WebRTC.

### Recording Workflow
1. Click **5s Mic Check** to measure your room noise floor, peak dBFS, clipping, and echo risk.
2. Choose one of the 4 starter packs in `segment1-voice-studio/scripts_library/` (220 curated lines across daily queries, real Linux commands, coding/AI terminology, and expressive prosody) or import a custom `.txt` file.
3. Use one-key ergonomics (never auto-cuts off slow speech):
   - `Space`: Record / Stop
   - `P`: Play trimmed take (auto-trimmed via Silero VAD + 250 ms padding)
   - `R`: Retake
   - `Enter`: Accept & Save (`utt_00001.wav` → `master_48k/`, `whisper_16k/`, `tts_24k/` at `-20 LUFS`, `studio.db`, `whisper_manifest.csv`, `tts_metadata.csv`)
   - `S`: Skip line
   - `F`: Flag bad take (excluded from training manifests)
4. Edit `whisper_text` (canonical intended text/commands) and optional `tts_text` (spoken/phonetic override) in the Post-Take Review panel.

### Export & Train on Kaggle (2× NVIDIA T4)
1. Click **Export Kaggle Zip** in the UI, or run:
   ```bash
   python3 segment1-voice-studio/training/export_kaggle_bundle.py
   ```
2. Upload `data/voice_dataset/woolly_kaggle_whisper_bundle.zip` as a Kaggle Dataset.
3. Import `segment1-voice-studio/training/kaggle_train_whisper_lora.ipynb` into Kaggle with **Accelerator: GPU T4 x2** and run all cells.
   - Evaluates baseline stock `openai/whisper-large-v3-turbo` WER on your held-out `val` split.
   - Fine-tunes with PEFT LoRA across both T4 GPUs.
   - Logs validation WER improvement.
   - Merges LoRA adapters in **`float32`** and converts to **CTranslate2 FP16** (`woolly-whisper-ct2/`).
4. Download `woolly-whisper-ct2.zip`, extract it to `models/stt/woolly-whisper-ct2`, and update `config.toml`:
   ```toml
   [stt]
   model_path = "models/stt/woolly-whisper-ct2"
   ```

---

## 4. Segment 2 — Running the Notch Agent & Previewing All 5 States

### Preview the Animated Notch UI (No LLM Required)
In terminal 1:
```bash
python3 segment2-notch-agent/demo_notch_states.py
```
In terminal 2:
```bash
QT_QPA_PLATFORM=wayland ./segment2-notch-agent/notch-ui/build/woolly-notch-ui
```
This cycles through all 5 spring-animated states (`idle`, `listening` with 12-bar waveform, `thinking` / `tool_running` with Offline vs. Brain badges, `confirm_required` with **Deny / Cancel** default keyboard focus, and `responding` with Markdown & silent quick-chat).

### Run Live Local Stack via `systemd --user`
After running `./scripts/setup_fedora_kde.sh` and `scripts/download_models.py`:
```bash
systemctl --user enable --now woolly-llama.service woolly-daemon.service woolly-notch-ui.service
```
Or run manually in separate terminals:
```bash
./models/llama.cpp/build/bin/llama-server -m models/llm/Qwen3.5-9B-UD-Q4_K_XL.gguf --host 127.0.0.1 --port 8080 -c 8192 -ngl 99 --reasoning-budget 0
python3 segment2-notch-agent/daemon.py
QT_QPA_PLATFORM=wayland ./segment2-notch-agent/notch-ui/build/woolly-notch-ui
```

### KDE Plasma 6 Global Shortcut (`Meta+Space`) & CLI Control
Run `./scripts/setup_kde_shortcut.sh` and bind `Meta+Space` in **System Settings → Keyboard → Shortcuts** to:
```bash
python3 /home/woolly/Work/WoollyAI/segment2-notch-agent/woolly_ctl.py toggle
```
Useful CLI subcommands:
```bash
python3 segment2-notch-agent/woolly_ctl.py toggle
python3 segment2-notch-agent/woolly_ctl.py dictate   # voice-type directly into active window via ydotool
python3 segment2-notch-agent/woolly_ctl.py ask "check disk space and git status"
python3 segment2-notch-agent/woolly_ctl.py offline-lock on
```

---

### Voice Feedback (Kokoro-82M TTS), Virtual Secretary & RAG
- **Voice (`[tts]`):** Configured to use **Kokoro-82M** (`af_sky` by default) on CPU ONNX (`0 MB` GPU VRAM) with Markdown-to-speech cleaning and automatic stop-on-listen barge-in.
- **Grounded Lookup & Desktop Perception Tools:**
  - `inspect_cli_help`: Reads live `--help` / `man` output from installed system binaries and caches into local SQLite RAG.
  - `rag_search`: Searches notes, recipes, repo docs, and cached CLI docs offline via SQLite FTS5 + lexical cosine ranking.
  - `web_search`: Opt-in web lookup (strictly blocked whenever `offline_only_lock = true`), caching snippets into local RAG.
  - `desktop_observe` & `gui_action`: Layered AT-SPI2 + RapidOCR (`0 MB` VRAM) desktop observation and SafetyGate-guarded Wayland `ydotool` input (click, type, hotkey, scroll).
- **Virtual Secretary / Intern Tools (SafetyGate-Guarded):**
  - `screenshot_capture`: Captures a KWin/Spectacle Wayland screenshot and copies PNG straight to clipboard (`wl-copy`).
  - `open_item`: Fuzzy-launches desktop apps (`gtk-launch`) or opens files/URLs (`xdg-open`).
  - `read_document`: Extracts text from `.pdf` (`pdftotext`), `.docx`, `.txt`, `.md`, and logs.
  - `print_manage` & `power_manage`: Inspects/submits/cancels CUPS print jobs (`lpstat`, `lp`, `cancel`) and switches Fedora power profiles (`power-saver`, `balanced`, `performance`) or locks the session.

### Fine-Tuning the Local Assistant (`Qwen3-4B-Instruct-2507` QLoRA on Kaggle 2× T4)
1. Verified agent trajectories log automatically to `data/agent_memory/traces.jsonl`.
2. Export the validated ChatML dataset (`train.jsonl`, `val.jsonl`, `woolly_kaggle_qwen_bundle.zip`):
   ```bash
   python3 segment2-notch-agent/training/build_sft_dataset.py
   ```
3. Open `segment2-notch-agent/training/WoolAI.ipynb` (synced to Kaggle `WoolAI` notebook for `GPU T4 x2`), upload the dataset bundle, and run cells manually to fine-tune Qwen3-4B (`Q4_K_M` GGUF) and/or Whisper Turbo (`CTranslate2 FP16`).

---

## 5. Connecting Antigravity / Claude Code (Opt-In Brain Escalation)

By default, `offline_only_lock = true` in `config.toml`, keeping 100% of execution on `127.0.0.1`.
To enable opt-in Brain escalation:
1. Toggle **Offline-Only Lock** off in the System Tray menu (or `config.toml`).
2. **Google Antigravity (A2A):**
   - Woolly serves its A2A Agent Card at `http://127.0.0.1:8767/.well-known/agent-card.json` and task endpoint at `POST http://127.0.0.1:8767/a2a/tasks`.
   - Set `[brain_escalation].antigravity_a2a_url` in `config.toml` to escalate after 2 consecutive local failures—only after you explicitly approve the Notch confirmation prompt.
3. **Claude Code & External MCP Servers:**
   - Enable `"claude-code"` (or add custom local MCP servers) in `segment2-notch-agent/mcp_servers.json`.
   - To expose Woolly's guarded local tools as an MCP server to Antigravity or Claude Code, point them at:
     ```bash
     python3 segment2-notch-agent/woolly_agent/mcp_bridge/server.py
     ```
   - Every MCP tool call still routes strictly through `SafetyGate` and blocks unapproved Tier 1 / Tier 2 actions.

---

## 6. Offloading to the Dual-Xeon LAN Server (Optional)

- **Whisper Offload:** Run an HTTP transcription server on the Xeon machine and set `[stt].backend = "remote_http"` and `remote_url = "http://<xeon-ip>:8090/transcribe"` in `config.toml`.
- **LLM Offload:** Build `llama-server` on the Xeon with `--cpu-only`, run it on the LAN interface, and update `[llm].base_url` in `config.toml`.

---

## 7. Porting Platform Adapters to Windows, macOS, or Other Linux DEs

Core business logic has zero OS-specific code. To add a new OS or desktop target, implement only these adapter interfaces:

1. **Audio Capture (`segment1-voice-studio/studio/audio/base.py`, `segment2-notch-agent/woolly_agent/adapters/audio_input.py`):**
   - Use `SoundDeviceBackend` (WASAPI on Windows, CoreAudio on macOS, Pulse/PipeWire on other Linux distros) or implement `AudioBackend` / `AudioInputAdapter`.
2. **Privilege Elevation (`segment2-notch-agent/woolly_agent/adapters/privilege.py`):**
   - Implement `PrivilegeElevationAdapter`: fill in `MacOSAuthorizationAdapter` (`osascript` / Security Framework) or `WindowsUACAdapter` (`ShellExecuteExW` `runas`).
3. **Notch Overlay Window (`segment2-notch-agent/notch-ui/src/qml/adapters/` & `src/window_adapter.cpp`):**
   - **GNOME / X11:** `FallbackWindowAdapter.qml` already provides a frameless top-center `Qt::WindowStaysOnTopHint` adapter.
   - **Hyprland / Sway:** Already speak `zwlr_layer_shell_v1`—`WaylandLayerShellAdapter.qml` works directly!
   - **macOS:** Add a `MacOSNotchAdapter` setting `NSStatusWindowLevel` + `canJoinAllSpaces` over the camera notch.
   - **Windows:** Add `WindowsTopmostAdapter` using `HWND_TOPMOST` + `WS_EX_TOOLWINDOW`.

---

## 8. Running Tests

```bash
python3 -m pytest segment1-voice-studio/tests -v
python3 -m pytest segment2-notch-agent/tests -v
```
