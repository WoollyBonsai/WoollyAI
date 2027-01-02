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


def _load_env_with_token() -> tuple[bool, dict[str, str]]:
    env = dict(os.environ)
    token_file = REPO_ROOT / ".token"
    if not env.get("KAGGLE_API_TOKEN") and token_file.is_file():
        tok = token_file.read_text(encoding="utf-8", errors="ignore").strip()
        if tok:
            env["KAGGLE_API_TOKEN"] = tok
    if env.get("KAGGLE_API_TOKEN") or (env.get("KAGGLE_USERNAME") and env.get("KAGGLE_KEY")):
        return True, env
    candidates = [
        Path.home() / ".kaggle" / "access_token",
        Path.home() / ".kaggle" / "kaggle.json",
        Path.home() / ".config" / "kaggle" / "kaggle.json",
    ]
    return any(p.is_file() for p in candidates), env


def main() -> int:
    subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "refresh_system_profile.py")], check=True)
    kaggle_bin = shutil.which("kaggle") or str(Path.home() / ".local" / "bin" / "kaggle")
    if not Path(kaggle_bin).exists():
        print("Kaggle CLI not found. Install it or upload data/agent_memory/woolly_kaggle_qwen_bundle.zip in Kaggle UI.")
        return 1

    has_creds, env = _load_env_with_token()
    if not has_creds:
        print("Kaggle CLI is not authenticated yet.")
        print("Run once:  kaggle auth login (or place KGAT token in repo-root .token)")
        print(f"Then re-run: python3 {Path(__file__).relative_to(REPO_ROOT)}")
        print(f"Or upload {REPO_ROOT / 'data/agent_memory/woolly_kaggle_qwen_bundle.zip'} directly in Kaggle UI -> Add Input.")
        return 2

    status = subprocess.run(
        [kaggle_bin, "datasets", "status", "shubhanshpatel/woolly-qwen-sft"],
        capture_output=True,
        text=True,
        env=env,
    )
    if status.returncode == 0:
        proc = subprocess.run(
            [kaggle_bin, "datasets", "version", "-p", str(SFT_DIR), "-m", "updated woolly qwen3-4b sft dataset"],
            check=False,
            env=env,
        )
    else:
        proc = subprocess.run([kaggle_bin, "datasets", "create", "-p", str(SFT_DIR)], check=False, env=env)
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
