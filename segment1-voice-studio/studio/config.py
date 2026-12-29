"""Configuration loader for Segment 1 Voice Studio."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class VoiceStudioConfig:
    repo_root: Path
    host: str = "127.0.0.1"
    port: int = 8765
    sample_rate: int = 48000
    channels: int = 1
    audio_backend: str = "auto"
    vad_padding_ms: int = 250
    tts_target_lufs: float = -20.0
    validation_ratio: float = 0.10
    dataset_dir: Path = Path("data/voice_dataset")
    scripts_dir: Path = Path("segment1-voice-studio/scripts_library")
    logo_path: Path = Path("assets/logo.svg")


def find_repo_root(start: Path | None = None) -> Path:
    cur = (start or Path(__file__)).resolve()
    for parent in [cur, *cur.parents]:
        if (parent / "config.toml").is_file():
            return parent
    return Path.cwd().resolve()


def load_config(config_path: Path | None = None) -> VoiceStudioConfig:
    repo_root = find_repo_root(config_path)
    cfg_file = config_path or (repo_root / "config.toml")
    raw: dict = {}
    if cfg_file.is_file():
        with cfg_file.open("rb") as fh:
            raw = tomllib.load(fh)

    vs = raw.get("voice_studio", {})
    gen = raw.get("general", {})

    def _resolve(rel_or_abs: str) -> Path:
        p = Path(rel_or_abs)
        return p if p.is_absolute() else (repo_root / p).resolve()

    return VoiceStudioConfig(
        repo_root=repo_root,
        host=str(vs.get("host", "127.0.0.1")),
        port=int(vs.get("port", 8765)),
        sample_rate=int(vs.get("sample_rate", 48000)),
        channels=int(vs.get("channels", 1)),
        audio_backend=str(vs.get("audio_backend", "auto")),
        vad_padding_ms=int(vs.get("vad_padding_ms", 250)),
        tts_target_lufs=float(vs.get("tts_target_lufs", -20.0)),
        validation_ratio=float(vs.get("validation_ratio", 0.10)),
        dataset_dir=_resolve(str(vs.get("dataset_dir", "data/voice_dataset"))),
        scripts_dir=_resolve(str(vs.get("scripts_dir", "segment1-voice-studio/scripts_library"))),
        logo_path=_resolve(str(gen.get("logo_path", "assets/logo.svg"))),
    )
