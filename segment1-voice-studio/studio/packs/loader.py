"""Load built-in and user-imported `.txt` script packs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class ScriptPack:
    pack_id: str
    title: str
    path: Path
    lines: list[str]


def _humanize_title(stem: str) -> str:
    clean = re.sub(r"^\d+_", "", stem)
    return clean.replace("_", " ").strip().title()


def load_pack_file(path: Path) -> ScriptPack:
    raw_lines = path.read_text(encoding="utf-8").splitlines()
    lines = [
        line.strip()
        for line in raw_lines
        if line.strip() and not line.strip().startswith("#")
    ]
    return ScriptPack(
        pack_id=path.stem,
        title=_humanize_title(path.stem),
        path=path,
        lines=lines,
    )


def list_packs(scripts_dir: Path) -> list[ScriptPack]:
    scripts_dir.mkdir(parents=True, exist_ok=True)
    packs: list[ScriptPack] = []
    for p in sorted(scripts_dir.glob("*.txt")):
        pack = load_pack_file(p)
        if pack.lines:
            packs.append(pack)
    return packs


def import_custom_pack(scripts_dir: Path, filename: str, content: str) -> ScriptPack:
    scripts_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", Path(filename).stem).strip("_") or "custom_pack"
    target = scripts_dir / f"{safe_stem}.txt"
    cleaned_lines = [ln.strip() for ln in content.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not cleaned_lines:
        raise ValueError("Imported script pack contains no non-empty lines.")
    target.write_text("\n".join(cleaned_lines) + "\n", encoding="utf-8")
    return load_pack_file(target)
