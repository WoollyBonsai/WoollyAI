"""System & User Profile collector indexing machine hardware, paths, installed apps & workstyle into RAG."""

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
- Preferred name / assistant persona: Woolly Local AI (cute kawaii voice via Kokoro blend, concise spoken replies, zero fluff).
- Workflow style: Offline-first on 127.0.0.1 (`offline_only_lock = true` by default); escalate heavy multi-file coding cleanly to Antigravity (`agy` CLI) or Claude Code only when unlocked and confirmed.
- Git preference: Keep commit messages informal, honest, and concise without corporate boilerplate; NEVER push automatically unless asked.
- Desktop setup: Fedora Linux KDE Plasma 6 (Wayland), custom Liquid Glass top notch with animated Siri state orbs, `ydotool` + `KWin.ScreenShot2` for fast desktop control.
- Future LAN offload node: Dual-CPU 24-core Intel Xeon server (128 GB RAM) available on LAN (`config.toml` -> `[stt].remote_url` / `[llm].base_url`).
- Update anything below this section anytime and run `python3 scripts/refresh_system_profile.py` to refresh Woolly's permanent memory!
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


def collect_system_profile(repo_root: Path) -> dict[str, Any]:
    """Read-only collector gathering accurate hardware, installed tools, and key locations."""
    home = Path.home()
    key_bins = [
        "agy", "claude", "python3", "git", "cmake", "ninja", "ffmpeg",
        "pw-record", "pw-play", "spectacle", "ydotool", "wl-copy", "wl-paste",
        "espeak-ng", "tesseract", "podman", "docker", "dnf", "systemctl",
    ]
    installed_bins: dict[str, str] = {}
    for b in key_bins:
        p = shutil.which(b)
        if not p and b == "agy" and (home / ".local" / "bin" / "agy").is_file():
            p = str(home / ".local" / "bin" / "agy")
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
        work_projects = sorted(p.name for p in (home / "Work").iterdir() if p.is_dir() and not p.name.startswith("."))[:20]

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
        "built_binaries": built_binaries,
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
        + f"\n- Work folders: {', '.join(profile['work_projects']) or 'WoollyAI'}\n\n"
        "## Installed Tools & Built Binaries\n"
        f"- System binaries: {', '.join(sorted(profile['installed_bins']))}\n"
        f"- Local Woolly builds: {', '.join(sorted(profile['built_binaries']))}\n"
        "- Local ports: LLM `127.0.0.1:8080`, Whisper `127.0.0.1:8091`, Voice Studio `127.0.0.1:8765`, Daemon WS `127.0.0.1:8766`, A2A `127.0.0.1:8767`\n\n"
    )
    full_md = sys_header + user_tail
    md_path.write_text(full_md, encoding="utf-8")
    json_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")

    # Index cleanly into SQLite RAG (deduplicated via upsert)
    memory.upsert("workspace", "profile:hardware_os", sys_header, tags="hardware os gpu ram disk paths")
    memory.upsert("workspace", "profile:user_workstyle", user_tail, tags="user preferences workstyle persona")
    memory.upsert("workspace", "profile:locations_tools", json.dumps({
        "locations": profile["known_locations"],
        "bins": sorted(profile["installed_bins"]),
        "endpoints": profile["service_endpoints"],
    }), tags="paths binaries endpoints projects")
    return profile
