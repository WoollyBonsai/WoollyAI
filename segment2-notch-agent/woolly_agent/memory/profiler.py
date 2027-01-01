"""System & User Profile collector indexing machine hardware, apps, paths, stack & workstyle into RAG."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .store import TieredMemoryStore

USER_SECTION_MARKER = "## Personal Notes & Work Style (User-Editable)"

DEFAULT_USER_WORKSTYLE = """## Personal Notes & Work Style (User-Editable)
- Preferred assistant persona: Woolly Local AI — cute kawaii voice (`Kokoro` blend `af_heart:0.50+af_nova:0.25+af_sky:0.25`), warm/excited intro giggle, crisp spoken answers without reading raw symbols aloud.
- Communication & git style: Direct, casual, honest college-student vibe; informal commit messages without `feat:`/`chore:` prefixes; NEVER auto-push unless explicitly told.
- Privacy & network stance: Strictly offline-first on `127.0.0.1` (`offline_only_lock = true` default). Never leak passwords/secrets into LLM prompts or logs; use KDE Polkit / ephemeral confirm for privileged commands.
- Multi-GPU / compute layout: `Qwen3-4B` LLM runs on NVIDIA RTX 5060 (`GGML_VK_VISIBLE_DEVICES=1`); `whisper-server` STT runs on AMD Radeon 780M iGPU (`GGML_VK_VISIBLE_DEVICES=0`) with `2.6s` pause tolerance; Kokoro TTS + RapidOCR + AT-SPI run on CPU/RAM (`0 MB` NVIDIA VRAM).
- Desktop & virtualization habits: Runs Fedora KDE Plasma 6 (Wayland) with `KWin.ScreenShot2` + `AT-SPI2` + `ydotool` (`/tmp/.ydotool_socket`); sometimes uses KVM / VFIO GPU passthrough (`virt-manager` / `qemu`).
- Coding & agent orchestration: Uses Antigravity (`agy` CLI) and VS Code / Android SDK for heavy engineering via two-way MCP + Brain escalation (`ask_brain`).
- Hardware on LAN: Optional 24-core 128 GB RAM Intel Xeon server (`config.toml` -> `[stt].remote_url` / `[llm].base_url`) for future offload.
- Update anything in this section anytime, then run `python3 scripts/refresh_system_profile.py` to refresh Woolly's permanent RAG & SFT bundle!
"""


def _safe_cmd_output(argv: list[str], timeout_s: float = 2.5) -> str:
    try:
        out = subprocess.check_output(argv, timeout=timeout_s, stderr=subprocess.DEVNULL)
        return out.decode("utf-8", errors="ignore").strip()
    except Exception:
        return ""


def _read_os_pretty_name() -> str:
    os_rel = Path("/etc/os-release")
    if os_rel.is_file():
        for ln in os_rel.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.startswith("PRETTY_NAME="):
                return ln.split("=", 1)[1].strip().strip('"')
    return f"{platform.system()} {platform.release()}"


def _read_cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for ln in cpuinfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.lower().startswith("model name"):
                return ln.split(":", 1)[1].strip()
    return platform.processor() or "Unknown CPU"


def _read_ram_total_gb() -> float:
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for ln in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.startswith("MemTotal:"):
                kb = int(ln.split(":", 1)[1].strip().split()[0])
                return round(kb / (1024.0 * 1024.0), 1)
    return 0.0


def _scan_desktop_apps(home: Path) -> list[str]:
    keywords = (
        "firefox", "chrome", "vscode", "code", "konsole", "dolphin", "kate",
        "systemsettings", "vlc", "discord", "virt-manager", "qemu", "speechnote",
        "dsnote", "woolly", "obs", "gimp", "android",
    )
    found: set[str] = set()
    for folder in (Path("/usr/share/applications"), home / ".local" / "share" / "applications"):
        if not folder.is_dir():
            continue
        for f in folder.glob("*.desktop"):
            stem = f.stem.lower()
            if any(k in stem for k in keywords):
                found.add(f.stem)
    return sorted(found)[:35]


def collect_system_profile(repo_root: Path) -> dict[str, Any]:
    """Read-only collector gathering accurate hardware, installed apps/tools, systemd units, and locations."""
    home = Path.home()
    key_bins = [
        "agy", "claude", "python3", "git", "cmake", "ninja", "ffmpeg",
        "pw-record", "pw-play", "spectacle", "ydotool", "wl-copy", "wl-paste",
        "espeak-ng", "tesseract", "podman", "docker", "dnf", "systemctl", "adb", "virsh",
    ]
    installed_bins: dict[str, str] = {}
    for b in key_bins:
        p = shutil.which(b)
        if not p and b == "agy" and (home / ".local" / "bin" / "agy").is_file():
            p = str(home / ".local" / "bin" / "agy")
        if not p and b == "adb" and (home / "Development" / "android-sdk" / "platform-tools" / "adb").is_file():
            p = str(home / "Development" / "android-sdk" / "platform-tools" / "adb")
        if p:
            installed_bins[b] = p

    nvidia_gpu = _safe_cmd_output(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"])
    local_bins = {
        "llama-server": str(repo_root / "models" / "llama.cpp" / "build" / "bin" / "llama-server"),
        "whisper-server": str(repo_root / "models" / "whisper.cpp" / "build" / "bin" / "whisper-server"),
        "notch-ui": str(repo_root / "segment2-notch-agent" / "notch-ui" / "build" / "woolly-notch-ui"),
    }
    built_binaries = {k: v for k, v in local_bins.items() if Path(v).is_file()}

    candidate_dirs = {
        "repo_root": repo_root,
        "work_dir": home / "Work",
        "downloads": home / "Downloads",
        "documents": home / "Documents",
        "android_sdk": home / "Development" / "android-sdk",
        "speechnote_models": home / ".var" / "app" / "net.mkiol.SpeechNote" / "cache" / "net.mkiol" / "dsnote" / "speech-models",
    }
    existing_dirs = {k: str(v) for k, v in candidate_dirs.items() if v.exists()}

    work_projects: list[str] = []
    if (home / "Work").is_dir():
        work_projects = sorted(p.name for p in (home / "Work").iterdir() if p.is_dir() and not p.name.startswith("."))[:30]

    systemd_dir = home / ".config" / "systemd" / "user"
    systemd_units = sorted(p.name for p in systemd_dir.glob("woolly-*.service")) if systemd_dir.is_dir() else []

    models_present: list[str] = []
    models_root = repo_root / "models"
    if models_root.is_dir():
        for sub in ("llm", "stt", "tts"):
            sd = models_root / sub
            if sd.is_dir():
                for item in sorted(sd.iterdir()):
                    if not item.name.startswith("."):
                        models_present.append(f"{sub}/{item.name}")

    disk = shutil.disk_usage(repo_root)
    return {
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "username": os.environ.get("USER") or home.name,
        "hostname": platform.node(),
        "os": _read_os_pretty_name(),
        "kernel": platform.release(),
        "desktop": os.environ.get("XDG_CURRENT_DESKTOP", "KDE"),
        "session_type": os.environ.get("XDG_SESSION_TYPE", "wayland"),
        "cpu": _read_cpu_model(),
        "cpu_threads": os.cpu_count(),
        "ram_total_gb": _read_ram_total_gb(),
        "disk_total_gb": round(disk.total / (1024**3), 1),
        "disk_free_gb": round(disk.free / (1024**3), 1),
        "nvidia_gpu": nvidia_gpu or "unknown",
        "installed_bins": installed_bins,
        "installed_apps": _scan_desktop_apps(home),
        "built_binaries": built_binaries,
        "systemd_units": systemd_units,
        "models_present": models_present,
        "known_locations": existing_dirs,
        "work_projects": work_projects,
        "service_endpoints": {
            "llm": "http://127.0.0.1:8080",
            "whisper_stt": "http://127.0.0.1:8091/inference",
            "voice_studio": "http://127.0.0.1:8765",
            "daemon_ws": "ws://127.0.0.1:8766",
            "a2a_http": "http://127.0.0.1:8767",
        },
    }


def write_and_index_profile(
    repo_root: Path,
    memory: TieredMemoryStore,
    profile_md_path: Path | None = None,
    profile_json_path: Path | None = None,
) -> dict[str, Any]:
    """Generate/refresh `user_profile.md` (preserving user edits) + index into SQLite RAG."""
    profile = collect_system_profile(repo_root)
    mem_dir = repo_root / "data" / "agent_memory"
    md_path = profile_md_path or (mem_dir / "user_profile.md")
    json_path = profile_json_path or (mem_dir / "system_profile.json")
    md_path.parent.mkdir(parents=True, exist_ok=True)

    user_tail = DEFAULT_USER_WORKSTYLE
    if md_path.is_file():
        existing = md_path.read_text(encoding="utf-8", errors="ignore")
        idx = existing.find(USER_SECTION_MARKER)
        if idx != -1:
            user_tail = existing[idx:].strip() + "\n"

    sys_header = (
        "# Woolly Local AI — Live System & User Profile\n\n"
        "## Hardware & OS Environment\n"
        f"- User: `{profile['username']}` on host `{profile['hostname']}`\n"
        f"- OS / Desktop: {profile['os']} | {profile['desktop']} ({profile['session_type']}) | Kernel `{profile['kernel']}`\n"
        f"- CPU & RAM: {profile['cpu']} ({profile['cpu_threads']} threads), {profile['ram_total_gb']} GB RAM\n"
        f"- GPU: {profile['nvidia_gpu']} (plus integrated Radeon/CPU Vulkan STT)\n"
        f"- Storage (`/`): {profile['disk_free_gb']} GB free / {profile['disk_total_gb']} GB total\n\n"
        "## Important File Locations & Projects\n"
        + "\n".join(f"- `{k}`: `{v}`" for k, v in profile["known_locations"].items())
        + f"\n- Work folders ({len(profile['work_projects'])}): {', '.join(profile['work_projects']) or 'WoollyAI'}\n\n"
        "## Installed Tools, Apps, Models & Systemd Stack\n"
        f"- CLI binaries: {', '.join(sorted(profile['installed_bins']))}\n"
        f"- Desktop apps: {', '.join(profile['installed_apps'])}\n"
        f"- Local Woolly builds: {', '.join(sorted(profile['built_binaries']))}\n"
        f"- Models staged: {', '.join(profile['models_present'])}\n"
        f"- User systemd services: {', '.join(profile['systemd_units'])}\n"
        "- Local ports: LLM `127.0.0.1:8080`, Whisper `127.0.0.1:8091`, Voice Studio `127.0.0.1:8765`, Daemon WS `127.0.0.1:8766`, A2A `127.0.0.1:8767`\n\n"
    )
    full_md = sys_header + user_tail
    md_path.write_text(full_md, encoding="utf-8")
    json_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")

    # Index cleanly into SQLite RAG (deduplicated via upsert)
    memory.upsert("workspace", "profile:hardware_os", sys_header, tags="hardware os gpu ram disk paths")
    memory.upsert("workspace", "profile:user_workstyle", user_tail, tags="user preferences workstyle persona")
    memory.upsert("workspace", "profile:installed_apps", ", ".join(profile["installed_apps"]), tags="apps desktop gui software")
    memory.upsert("workspace", "profile:woolly_stack", json.dumps({
        "builds": profile["built_binaries"],
        "models": profile["models_present"],
        "systemd": profile["systemd_units"],
        "endpoints": profile["service_endpoints"],
    }), tags="woolly systemd models endpoints ports")
    memory.upsert("workspace", "profile:locations_tools", json.dumps({
        "locations": profile["known_locations"],
        "bins": sorted(profile["installed_bins"]),
        "projects": profile["work_projects"],
    }), tags="paths binaries projects work")
    return profile
