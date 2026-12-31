#!/usr/bin/env python3
"""Offline model provisioning script for Woolly Local AI.

Downloads:
1. Local "Hand" LLM: Qwen3.5-9B GGUF (UD-Q4_K_XL or Q4_K_M) into models/llm/
2. Baseline STT: faster-whisper-large-v3-turbo (CTranslate2) into models/stt/

Requires `huggingface_hub` (installed automatically or via pip) and internet access
only during initial provisioning. Once downloaded, Woolly runs 100% offline.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

LLM_CANDIDATES = {
    "qwen3-4b": ("unsloth/Qwen3-4B-Instruct-2507-GGUF", "Qwen3-4B-Instruct-2507-UD-Q4_K_XL.gguf"),
    "qwen3-4b-q4km": ("unsloth/Qwen3-4B-Instruct-2507-GGUF", "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"),
    "qwen3-vl-4b": ("unsloth/Qwen3-VL-4B-Instruct-GGUF", "Qwen3-VL-4B-Instruct-UD-Q4_K_XL.gguf"),
    "qwen3.5-4b": ("unsloth/Qwen3.5-4B-GGUF", "Qwen3.5-4B-UD-Q4_K_XL.gguf"),
    "qwen3.5-9b": ("unsloth/Qwen3.5-9B-GGUF", "Qwen3.5-9B-UD-Q4_K_XL.gguf"),
    "qwen3.5-9b-q4km": ("unsloth/Qwen3.5-9B-GGUF", "Qwen3.5-9B-Q4_K_M.gguf"),
}
MMPROJ_CANDIDATES = {
    "qwen3-vl-4b": ("unsloth/Qwen3-VL-4B-Instruct-GGUF", "mmproj-F16.gguf", "mmproj-Qwen3-VL-4B-F16.gguf"),
    "qwen3.5-4b": ("unsloth/Qwen3.5-4B-GGUF", "mmproj-F16.gguf", "mmproj-Qwen3.5-4B-F16.gguf"),
}
STT_REPO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
KOKORO_REPO = "onnx-community/Kokoro-82M-v1.0-ONNX"


def main() -> None:
    parser = argparse.ArgumentParser(description="Download offline Woolly Local AI models")
    parser.add_argument("--quant", choices=list(LLM_CANDIDATES), default="qwen3-4b")
    parser.add_argument("--skip-llm", action="store_true")
    parser.add_argument("--skip-stt", action="store_true")
    parser.add_argument("--skip-tts", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()

    llm_dir = REPO_ROOT / "models" / "llm"
    stt_dir = REPO_ROOT / "models" / "stt" / "faster-whisper-large-v3-turbo"
    tts_dir = REPO_ROOT / "models" / "tts" / "kokoro"
    llm_dir.mkdir(parents=True, exist_ok=True)
    stt_dir.mkdir(parents=True, exist_ok=True)
    tts_dir.mkdir(parents=True, exist_ok=True)

    repo_id, filename = LLM_CANDIDATES[args.quant]
    llm_target = llm_dir / filename

    if args.verify_only:
        print(f"LLM ({llm_target}): {'FOUND' if llm_target.is_file() else 'MISSING'}")
        print(f"STT ({stt_dir / 'model.bin'}): {'FOUND' if (stt_dir / 'model.bin').is_file() else 'MISSING'}")
        print(f"TTS ({tts_dir / 'kokoro-v1.0.onnx'}): {'FOUND' if (tts_dir / 'kokoro-v1.0.onnx').is_file() else 'MISSING'}")
        return

    try:
        from huggingface_hub import hf_hub_download, snapshot_download
    except ImportError:
        print("ERROR: huggingface_hub is not installed. Run: python3 -m pip install --user huggingface_hub", file=sys.stderr)
        sys.exit(1)

    if not args.skip_llm:
        print(f"Downloading {repo_id}/{filename} -> {llm_target} ...")
        hf_hub_download(
            repo_id=repo_id,
            filename=filename,
            local_dir=str(llm_dir),
        )
        print(f"LLM ready: {llm_target}")
        if args.quant in MMPROJ_CANDIDATES:
            m_repo, m_remote, m_local = MMPROJ_CANDIDATES[args.quant]
            print(f"Downloading vision projector {m_repo}/{m_remote} -> {llm_dir / m_local} ...")
            downloaded = Path(hf_hub_download(repo_id=m_repo, filename=m_remote, local_dir=str(llm_dir)))
            if downloaded.name != m_local:
                downloaded.replace(llm_dir / m_local)
            print(f"Vision mmproj ready: {llm_dir / m_local}")

    if not args.skip_stt:
        print(f"Downloading {STT_REPO} -> {stt_dir} ...")
        snapshot_download(
            repo_id=STT_REPO,
            local_dir=str(stt_dir),
        )
        print(f"STT ready: {stt_dir}")

    if not args.skip_tts:
        target_onnx = tts_dir / "kokoro-v1.0.onnx"
        if not target_onnx.is_file():
            print(f"Downloading {KOKORO_REPO}/onnx/model.onnx -> {target_onnx} ...")
            dl = Path(hf_hub_download(repo_id=KOKORO_REPO, filename="onnx/model.onnx", local_dir=str(tts_dir)))
            dl.replace(target_onnx)
        print(f"TTS ONNX ready: {target_onnx}")

    print("Offline provisioning complete. Update config.toml if you chose Q4_K_M or a custom fine-tuned STT path.")


if __name__ == "__main__":
    main()
