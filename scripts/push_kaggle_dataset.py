#!/usr/bin/env python3
"""Rebuild the SFT dataset and create/update the private Kaggle dataset `shubhanshpatel/woolly-qwen-sft`."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SFT_DIR = REPO_ROOT / "data" / "agent_memory" / "sft_dataset"


def _has_kaggle_creds() -> bool:
    if os.environ.get("KAGGLE_API_TOKEN") or (os.environ.get("KAGGLE_USERNAME") and os.environ.get("KAGGLE_KEY")):
        return True
    candidates = [
        Path.home() / ".kaggle" / "access_token",
        Path.home() / ".kaggle" / "kaggle.json",
        Path.home() / ".config" / "kaggle" / "kaggle.json",
    ]
    return any(p.is_file() for p in candidates)


def main() -> int:
    subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "refresh_system_profile.py")], check=True)
    kaggle_bin = shutil.which("kaggle") or str(Path.home() / ".local" / "bin" / "kaggle")
    if not Path(kaggle_bin).exists():
        print("Kaggle CLI not found. Install it or upload data/agent_memory/woolly_kaggle_qwen_bundle.zip in Kaggle UI.")
        return 1

    if not _has_kaggle_creds():
        print("Kaggle CLI is not authenticated yet.")
        print("Run once:  kaggle auth login")
        print(f"Then re-run: python3 {Path(__file__).relative_to(REPO_ROOT)}")
        print(f"Or upload {REPO_ROOT / 'data/agent_memory/woolly_kaggle_qwen_bundle.zip'} directly in Kaggle UI -> Add Input.")
        return 2

    status = subprocess.run([kaggle_bin, "datasets", "status", "shubhanshpatel/woolly-qwen-sft"], capture_output=True, text=True)
    if status.returncode == 0:
        proc = subprocess.run(
            [kaggle_bin, "datasets", "version", "-p", str(SFT_DIR), "-m", "updated woolly qwen3-4b sft dataset"],
            check=False,
        )
    else:
        proc = subprocess.run([kaggle_bin, "datasets", "create", "-p", str(SFT_DIR)], check=False)
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
