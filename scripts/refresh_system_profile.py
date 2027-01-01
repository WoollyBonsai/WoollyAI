#!/usr/bin/env python3
"""Refresh live hardware/OS/paths snapshot + user_profile.md and rebuild SFT training bundle."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

SEG2_DIR = Path(__file__).resolve().parents[1] / "segment2-notch-agent"
if str(SEG2_DIR) not in sys.path:
    sys.path.insert(0, str(SEG2_DIR))

from woolly_agent.config import load_config
from woolly_agent.memory.profiler import write_and_index_profile
from woolly_agent.memory.store import TieredMemoryStore


def main() -> None:
    cfg = load_config()
    mem = TieredMemoryStore(cfg.memory_db_path)
    profile = write_and_index_profile(cfg.repo_root, mem)
    mem.index_directory(cfg.repo_root, extensions=(".md", ".toml"), max_files=30)
    mem.close()

    # Rebuild Kaggle Qwen SFT dataset incorporating updated real system profile & live traces
    spec = importlib.util.spec_from_file_location(
        "seg2_build_sft_dataset", SEG2_DIR / "training" / "build_sft_dataset.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    report = mod.build_sft_bundle(
        traces_path=cfg.audit_log_path.parent / "traces.jsonl",
        out_dir=cfg.audit_log_path.parent / "sft_dataset",
        out_zip=cfg.audit_log_path.parent / "woolly_kaggle_qwen_bundle.zip",
        profile_json=cfg.audit_log_path.parent / "system_profile.json",
    )
    print(json.dumps({"profile_host": profile["hostname"], "os": profile["os"], "sft": report}, indent=2))


if __name__ == "__main__":
    main()
