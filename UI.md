# Woolly Local AI — Notch UI Specification (`UI.md`)

This document specifies everything the **Segment 2 Animated Notch UI** must implement so you can rework, redesign, or rewrite it cleanly in any language/framework while remaining 100% compatible with the existing backend daemon (`segment2-notch-agent/daemon.py`), demo simulator (`demo_notch_states.py`), CLI (`woolly_ctl.py`), and KDE Plasma 6 integration.

---

## 1. Recommended Language & Stack Choice

Because the primary target is **Fedora Linux + KDE Plasma 6 (Wayland)** with future ports to **GNOME, Hyprland, Sway, X11, Windows, and macOS**, here is our explicit recommendation:

- **Primary Recommendation: C++20 + Qt 6 Quick / QML** (current stack in `segment2-notch-agent/notch-ui/`):
  - **Why:** Links directly against system Qt 6 + KDE's native `org.kde.layershell` (`layer-shell-qt`), gives hardware-accelerated 60+ FPS `SpringAnimation`s, built-in `QSystemTrayIcon`, native `QDBusAbstractAdaptor`, SVG rendering, and clean separation of `WaylandLayerShellAdapter.qml` vs `FallbackWindowAdapter.qml`.
- **Strong Alternatives (if you prefer another language):**
  1. **Rust + Slint** (or **Rust + GTK4 + `gtk4-layer-shell`**): Great single-binary ergonomics and memory safety; requires `gtk4-layer-shell` (or `smithay-client-toolkit` for raw Wayland `zwlr_layer_shell_v1`) plus a tray crate (`ksni` for KDE StatusNotifierItem) and `zbus` for D-Bus.
  2. **Python + PySide6/QML** *(caveat)*: Easy to iterate, **only** if using system-packaged `python3-pyside6` matching system Qt—PyPI PySide6 bundles a different Qt version that clashes with system KDE `libLayerShellQtQml.so`.
  3. **Web/Tauri/Electron** *(not recommended for Wayland notch)*: Heavy RAM footprint and poor `zwlr_layer_shell_v1` / partial input-region transparency support on KDE Plasma 6.

Whichever language you choose, follow the strict boundaries below.

---

## 2. Core Architectural Rules

1. **Zero AI or Shell Logic in the UI:**
   - The UI process must NEVER talk to `llama-server`, never run Whisper, never touch SQLite, and never execute shell commands.
   - All state, audio levels, safety prompts, and responses come strictly from the local WebSocket server (`ws://127.0.0.1:8766`).
2. **Strict Windowing Adapter Boundary:**
   - Isolate OS-specific overlay positioning, layer-shell anchoring, and input-region pass-through behind a small **Window Adapter** (`NotchWindowAdapter`) so the visual components remain OS-agnostic.
3. **Configurable Branding & Paths:**
   - Load the user's custom logo from `assets/logo.svg` or `.png` (overridable via `config.toml` `[general].logo_path` or `--logo <path>`).
   - Support CLI flags `--ws-url`, `--logo`, and `--hide-idle` (plus reading defaults from `config.toml`).

---

## 3. Wayland & Desktop Windowing Requirements (KDE Plasma 6)

To behave like a real system notch on **KDE Plasma 6 (Wayland)** without glitches:

1. **Root Window & Layer Shell:**
   - The top-level application surface MUST be a real `Window` anchored via **`zwlr_layer_shell_v1`**:
     - **Anchor:** `AnchorTop` (centered horizontally at the top edge of the active screen).
     - **Layer:** `LayerOverlay` (renders above normal windows and panels).
     - **Exclusion Zone:** `-1` (floats over the top edge without pushing desktop panels or maximized windows down).
     - **Active Screen:** `wantsToBeOnActiveScreen = true`.
     - **Scope:** `"woolly-notch"`.
2. **Non-Destructive Input Pass-Through:**
   - Maintain a fixed transparent canvas footprint (e.g., `560 × 420 px`, `color: transparent`) and animate the visible dark pill inside it at 60+ FPS—resizing the Wayland layer-surface itself every animation frame causes compositor jitter.
   - Update `wl_surface.set_input_region` (e.g., via `QWindow::setMask(QRegion(...))`) dynamically to match ONLY the visible pill rectangle (`pill.x, pill.y, pill.width, pill.height`), or a `1×1` / empty region when completely hidden (`hide_when_idle = true`).
   - **Critical rule:** Never toggle `Qt::WindowTransparentForInput` via `setFlag()` on a live Wayland window—doing so destroys and recreates the `wl_surface`. Use input-region masking + `KeyboardInteractivityNone` instead.
3. **Keyboard Interactivity by State:**
   - `idle`, `listening`, `thinking`, `tool_running` → `KeyboardInteractivityNone` (zero focus stealing).
   - `confirm_required`, `responding` → `KeyboardInteractivityOnDemand` + `requestActivate()` so `Esc`, `Tab`, `Enter`, and typing work immediately.

---

## 4. Visual Aesthetic & Motion Design

- **Theme:** Obsidian glass (`#0D0F14` base, subtle translucent depth, crisp `1 px` luminous border).
- **Shape:** Flush against the top screen edge (`topLeftRadius: 0`, `topRightRadius: 0`), smooth rounded bottom corners (`~6 px` radius when docked `idle`, `~20–24 px` radius when expanded).
- **Accents:**
  - Local / Idle / Listening: Cyan (`#5CE1E6`) & Indigo/Purple (`#7B61FF`).
  - Brain Escalated badge: Violet (`#A855F7`).
  - Safety Tier 1 (Workspace Write / Brain Escalation): Amber (`#F59E0B`).
  - Safety Tier 2 (SUDO / Potential Harm): Crimson (`#EF4444`).
- **Animations:** Spring physics (`60+ FPS`, e.g., critically/slightly under-damped spring on width, height, and opacity) so every state transition feels fluid and physical rather than abrupt.

---

## 5. Required Visual States (All 5 States)

### State 1: Idle / Docked (`idle`)
- **Footprint:** Ultra-slim pill (`~128 × 6–8 px`) flush at top-center edge.
- **Behavior:** Click-through everywhere outside the pill, zero focus stealing.
- **Optional Hidden Mode (`hide_when_idle`):** `0 px` completely hidden until triggered by shortcut, D-Bus, or tray.
- **Hover Peek:** Hovering the docked pill briefly expands it smoothly (`~176 × 34 px`) to reveal the custom logo and connection status (`Woolly Ready` / `Offline UI`). Clicking it or pressing the global shortcut triggers listening.

### State 2: Listening (`listening`)
- **Footprint:** Morphs smoothly to `~348 × 66 px`.
- **Contents:**
  - **Left:** Pulsing custom logo (`assets/logo.svg` / `.png`) inside a soft luminous ring.
  - **Center:** Live **12-bar reactive audio waveform** driven by `audio_level.bars` (real-time mic amplitude streamed from the daemon) + live `partial_transcript` preview line below/beside it.
  - **Right:** Clear **Stop** button (sends `stop_listening`).

### State 3: Thinking / Tool Running (`thinking` / `tool_running`)
- **Footprint:** Morphs smoothly to `~424 × 84 px`.
- **Contents:**
  - **Left:** Custom logo surrounded by a **continuous animated luminous spinner/orbital ring**.
  - **Top Badge:** Clear mode indicator showing **Offline Local** (cyan) vs. **Brain Escalated (`antigravity` / `claude_code`)** (violet).
  - **Main Readout:** Single-line live `status_text` (e.g., `Running df -h...`, `Planning step 2/6...`).

### State 4: Safety Confirmation Gate (`confirm_required` — Highest Priority)
- **Footprint:** Expands to `~524 × 226+ px` and **acquires keyboard focus immediately**.
- **Contents:**
  - **Color-Coded Risk Badge:** Amber (`#F59E0B`) for Tier 1 (`workspace write` / `brain_escalation`), Crimson (`#EF4444`) for Tier 2 (`SUDO / PRIVILEGE ESCALATION` / `potential harm`).
  - **Reason Summary:** Concise parsed AST reason (e.g., `Privilege escalation via 'sudo' wrapping 'dnf check-update'`).
  - **Literal Command Box:** High-contrast monospace block (`#07090D`) displaying the **exact literal command** (`$ ...`) and **working directory** (`cwd: ...`).
  - **Plain-English Explanation:** 1-sentence summary (`explanation`).
  - **Action Buttons:** **`Approve Once`** and **`Deny / Cancel (Esc)`**.
- **Mandatory Safety Focus Rule:**
  - **Default keyboard focus MUST always land on `Deny / Cancel (Esc)`**, never on `Approve Once`.
  - Pressing `Enter`/`Return` immediately on open or pressing `Esc` MUST deny (`approved: false`).

### State 5: Response & Silent Quick-Chat (`responding`)
- **Footprint:** Expands smoothly to `~468 px` wide, auto-height up to `~320–380 px` scrollable.
- **Contents:**
  - **Header:** Title + **Copy** button (copies Markdown/answer to clipboard) + **Close (`Esc`)** button.
  - **Scrollable Body:** Clean **Markdown** rendering with selectable text and clearly styled code blocks.
  - **Bottom Quick-Chat Input:** Compact text field (`Type silently to Woolly...`) so the user can follow up or ask questions silently without speaking (`Enter` sends `submit_text`).
  - **Auto-Collapse:** Automatically collapses back to `idle` on `Esc` or after ~35 seconds of inactivity (timer pauses/resets while typing or interacting).

---

## 6. WebSocket Protocol Contract (`ws://127.0.0.1:8766`)

All payloads conform to `shared/schemas/ws_protocol.schema.json`. The UI should auto-reconnect cleanly (~1.5 s backoff) if the daemon restarts.

### Daemon → UI Events
1. **`state_changed`:**
   `{ "type": "state_changed", "state": "idle|listening|thinking|tool_running|confirm_required|responding", "mode": "offline_local|brain_escalated", "brain_provider": "none|antigravity|claude_code", "status_text": "...", "offline_only_lock": true }`
2. **`audio_level`:**
   `{ "type": "audio_level", "rms_dbfs": -14.2, "bars": [0.12, ... /* 12 floats 0..1 */], "partial_transcript": "..." }`
3. **`confirm_required`:**
   `{ "type": "confirm_required", "request_id": "req_...", "kind": "shell_safety|brain_escalation", "tier": 1|2, "risk_label": "...", "reason": "...", "command": "...", "cwd": "...", "explanation": "..." }`
4. **`response_done`:**
   `{ "type": "response_done", "request_id": "turn_...", "markdown": "...", "tools_used": [...], "error": null|"..." }`

### UI → Daemon Commands
- `{"type": "start_listening", "mode": "toggle"}`
- `{"type": "stop_listening"}`
- `{"type": "submit_text", "text": "..."}`
- `{"type": "confirm_decision", "request_id": "...", "approved": true|false}`
- `{"type": "cancel_turn"}`
- `{"type": "toggle_offline_lock", "enabled": true|false}`
- `{"type": "ping"}`

---

## 7. KDE Plasma 6 System Integration

1. **System Tray Icon (`StatusNotifierItem`):**
   - Uses the custom logo (`assets/logo.svg` / `.png`).
   - Context menu items:
     - **Toggle Notch (Listen / Collapse)**
     - **Quick Chat** (opens `responding` state with input focused)
     - **Offline-Only Lock** (checkable toggle synced with daemon's `offline_only_lock`)
     - **Open Audit Log** (`data/agent_memory/audit.jsonl`)
     - **Open Voice Studio** (`http://127.0.0.1:8765`)
     - **Quit**
2. **Session D-Bus Interface (`org.woolly.NotchAgent` at `/NotchAgent`):**
   - Exposes methods: `Toggle()`, `Listen()`, `Stop()`, `Show()`.
   - Must respond to `qdbus org.woolly.NotchAgent /NotchAgent org.woolly.NotchAgent.Toggle` (used by `woolly_ctl.py` and KDE Global Shortcut `Meta+Space`).

---

## 8. Scope Note (Segment 1 UI)
- This specification governs the **Segment 2 Animated Desktop Notch UI** (`segment2-notch-agent/notch-ui/`).
- Segment 1's Karaoke Dataset Recorder UI (`segment1-voice-studio/studio/server/static/`) is an independent local web app (`127.0.0.1:8765`) and remains separate.
