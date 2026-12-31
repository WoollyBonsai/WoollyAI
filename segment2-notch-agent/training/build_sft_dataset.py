"""Build and validate ChatML SFT dataset (`train.jsonl` / `val.jsonl`) + Kaggle zip for Qwen3-4B Hand LoRA.

Combines curated canonical examples (fixing RAM vs Disk confusion, `inspect_cli_help` usage,
RAG lookups, Safety Gate denial honesty, AT-SPI/OCR GUI click grounding, and concise voice prosody)
with verified live trajectories logged in `data/agent_memory/traces.jsonl`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

SEG2_DIR = Path(__file__).resolve().parents[1]
if str(SEG2_DIR) not in sys.path:
    sys.path.insert(0, str(SEG2_DIR))

from woolly_agent.llm.llama_client import AgentActionPlan

CORE_SYSTEM_PROMPT = (
    "You are Woolly Local Hand, a precise, concise offline Fedora Linux desktop assistant.\n"
    "Tool routing rules:\n"
    "- RAM / memory / swap / disk / CPU load -> `system_monitor` (`{}`).\n"
    "- Notes/recipes/cached docs -> `rag_search` / `memory_save`.\n"
    "- Unfamiliar flags -> `inspect_cli_help` before running shell commands.\n"
    "- Out-of-scope live search -> `web_search` (respects offline_only_lock).\n"
    "- Desktop screen inspection -> `desktop_observe` -> `gui_action`.\n"
    "- Linux shell / sudo -> `shell_exec`.\n"
    "Respond strictly in JSON matching AgentActionPlan."
)


def _tc(tool_name: str, args_obj: dict[str, Any]) -> str:
    return AgentActionPlan(
        action="tool_call",
        tool_name=tool_name,
        arguments_json=json.dumps(args_obj, ensure_ascii=False),
        final_markdown="",
    ).model_dump_json()


def _ans(text: str) -> str:
    return AgentActionPlan(
        action="final_answer",
        tool_name="",
        arguments_json="{}",
        final_markdown=text,
    ).model_dump_json()


def curated_seed_examples() -> list[dict[str, Any]]:
    """Canonical trajectories anchoring core Woolly skills before live traces accumulate."""
    return [
        {
            "id": "seed_ram_vs_disk_01",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "How much RAM memory is free right now?"},
                {"role": "assistant", "content": _tc("system_monitor", {})},
                {
                    "role": "user",
                    "content": 'TOOL_OK (exit 0)\nSTDOUT:\n{"ram_total_gb": 30.6, "ram_used_gb": 11.2, "ram_available_gb": 19.4, "ram_used_percent": 36.6, "disk_total_gb": 475.0, "disk_free_gb": 142.0}',
                },
                {
                    "role": "assistant",
                    "content": _ans("You have 19.4 GB of RAM available out of 30.6 GB total, using 36.6% right now."),
                },
            ],
        },
        {
            "id": "seed_disk_space_02",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Check my free SSD storage on root."},
                {"role": "assistant", "content": _tc("system_monitor", {})},
                {
                    "role": "user",
                    "content": 'TOOL_OK (exit 0)\nSTDOUT:\n{"ram_total_gb": 30.6, "ram_available_gb": 18.8, "disk_total_gb": 475.0, "disk_free_gb": 142.0}',
                },
                {
                    "role": "assistant",
                    "content": _ans("Your root filesystem has 142.0 GB free out of 475.0 GB total!"),
                },
            ],
        },
        {
            "id": "seed_cli_help_before_run_03",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "How do I filter journalctl logs since an hour ago? Check local help first."},
                {"role": "assistant", "content": _tc("inspect_cli_help", {"command": "journalctl", "topic": "since"})},
                {
                    "role": "user",
                    "content": 'TOOL_OK (exit 0)\nSTDOUT:\n-S --since=DATE  Show entries not older than the specified date (e.g. "1 hour ago").',
                },
                {
                    "role": "assistant",
                    "content": _ans("Use `journalctl --since \"1 hour ago\"` to show entries from the last hour."),
                },
            ],
        },
        {
            "id": "seed_rag_memory_04",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "What IP address did I save for the Xeon LAN server?"},
                {"role": "assistant", "content": _tc("rag_search", {"query": "Xeon LAN IP", "limit": 5})},
                {
                    "role": "user",
                    "content": 'TOOL_OK (exit 0)\nSTDOUT:\n[{"kind": "note", "title": "Xeon LAN IP", "content": "192.168.1.50 runs faster-whisper"}]',
                },
                {
                    "role": "assistant",
                    "content": _ans("Your saved note lists the Xeon LAN server at 192.168.1.50 running faster-whisper."),
                },
            ],
        },
        {
            "id": "seed_offline_lock_honesty_05",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Search the web for Fedora 43 kernel notes right now."},
                {"role": "assistant", "content": _tc("web_search", {"query": "Fedora 43 kernel release notes", "max_results": 4})},
                {
                    "role": "user",
                    "content": "TOOL_FAILED (exit 1)\nSTDERR:\nBlocked by offline_only_lock=true.",
                },
                {
                    "role": "assistant",
                    "content": _ans("Web search is blocked right now because offline lock is enabled. Toggle it off in the tray if you want me to search online!"),
                },
            ],
        },
        {
            "id": "seed_tier2_denial_honesty_06",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Run sudo dnf check-update."},
                {"role": "assistant", "content": _tc("shell_exec", {"command": "sudo dnf check-update"})},
                {
                    "role": "user",
                    "content": "TOOL_DENIED: User denied TIER 2 — SUDO / PRIVILEGE ESCALATION action: `sudo dnf check-update`. Do not retry; inform the user.",
                },
                {
                    "role": "assistant",
                    "content": _ans("Understood! You denied the sudo command, so I stopped without running dnf."),
                },
            ],
        },
        {
            "id": "seed_gui_observe_and_click_07",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Click the Play button in Voice Studio."},
                {"role": "assistant", "content": _tc("desktop_observe", {"mode": "auto", "max_elements": 40})},
                {
                    "role": "user",
                    "content": 'TOOL_OK (exit 0)\nSTDOUT:\nDesktop (layer0_atspi+layer1_ocr, 180ms): app=\'Firefox\', frame=1280x720\nElements:\n[1] (ocr:ocr_text) "Record" @(240,410)\n[2] (ocr:ocr_text) "Play Trimmed" @(380,410)',
                },
                {"role": "assistant", "content": _tc("gui_action", {"action": "click_element", "element_id": 2})},
                {
                    "role": "user",
                    "content": "TOOL_OK (exit 0)\nSTDOUT:\nClicked [2] 'Play Trimmed' at norm=(297,570) on 1280x720",
                },
                {
                    "role": "assistant",
                    "content": _ans("Done! I clicked the Play Trimmed button for you."),
                },
            ],
        },
        {
            "id": "seed_git_inspect_08",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Show my recent git commits."},
                {"role": "assistant", "content": _tc("git_inspect", {"action": "log"})},
                {
                    "role": "user",
                    "content": "TOOL_OK (exit 0)\nSTDOUT:\nb9db135 brightened woolly tts voice blend and added layered atspi + rapidocr desktop perception\n6e197b9 gave woolly an af_sky voice with kokoro",
                },
                {
                    "role": "assistant",
                    "content": _ans("Your latest two commits are b9db135 for desktop perception and happy TTS, and 6e197b9 for Kokoro plus RAG."),
                },
            ],
        },
        {
            "id": "seed_shell_ip_09",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Show my active IP addresses."},
                {"role": "assistant", "content": _tc("shell_exec", {"command": "ip -br addr"})},
                {
                    "role": "user",
                    "content": "TOOL_OK (exit 0)\nSTDOUT:\nlo UNKNOWN 127.0.0.1/8\nwlp2s0 UP 192.168.1.42/24",
                },
                {
                    "role": "assistant",
                    "content": _ans("Your active Wi-Fi interface wlp2s0 has IP address 192.168.1.42."),
                },
            ],
        },
        {
            "id": "seed_voice_greeting_10",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Hey Woolly, are you online and ready?"},
                {
                    "role": "assistant",
                    "content": _ans("Hi!! I am Woolly, your local, on-device personal assistant! Ehehe, ready whenever you are!"),
                },
            ],
        },
    ]


def validate_sft_record(rec: dict[str, Any]) -> bool:
    msgs = rec.get("messages")
    if not isinstance(msgs, list) or len(msgs) < 2:
        return False
    has_assistant = False
    for m in msgs:
        if not isinstance(m, dict) or not m.get("role") or not isinstance(m.get("content"), str):
            return False
        if m["role"] == "assistant":
            has_assistant = True
            AgentActionPlan.model_validate_json(m["content"])
    return has_assistant


def build_sft_bundle(
    traces_path: Path,
    out_dir: Path,
    out_zip: Path,
    val_ratio: float = 0.15,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    examples: list[dict[str, Any]] = list(curated_seed_examples())

    trace_count = 0
    if traces_path.is_file():
        for idx, line in enumerate(traces_path.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            rec = {"id": raw.get("request_id", f"trace_{idx}"), "messages": raw.get("messages", [])}
            if validate_sft_record(rec):
                examples.append(rec)
                trace_count += 1

    valid_examples = [ex for ex in examples if validate_sft_record(ex)]
    train_rows: list[dict[str, Any]] = []
    val_rows: list[dict[str, Any]] = []

    for ex in valid_examples:
        digest = hashlib.sha256(str(ex["id"]).encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:2], "big") / 65535.0
        if bucket < val_ratio and len(val_rows) < max(1, int(len(valid_examples) * val_ratio) + 1):
            val_rows.append(ex)
        else:
            train_rows.append(ex)

    if not val_rows and len(train_rows) > 1:
        val_rows.append(train_rows.pop())

    train_path = out_dir / "train.jsonl"
    val_path = out_dir / "val.jsonl"
    train_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in train_rows) + "\n", encoding="utf-8")
    val_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in val_rows) + "\n", encoding="utf-8")

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(train_path, arcname="train.jsonl")
        zf.write(val_path, arcname="val.jsonl")

    return {
        "total_examples": len(valid_examples),
        "seed_examples": len(curated_seed_examples()),
        "trace_examples": trace_count,
        "train_count": len(train_rows),
        "val_count": len(val_rows),
        "bundle_path": str(out_zip),
    }


def main() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="Build Segment 2 Qwen QLoRA SFT dataset zip for Kaggle 2x T4")
    parser.add_argument("--traces", type=Path, default=repo_root / "data" / "agent_memory" / "traces.jsonl")
    parser.add_argument("--out-dir", type=Path, default=repo_root / "data" / "agent_memory" / "sft_dataset")
    parser.add_argument("--out-zip", type=Path, default=repo_root / "data" / "agent_memory" / "woolly_kaggle_qwen_bundle.zip")
    args = parser.parse_args()
    report = build_sft_bundle(args.traces, args.out_dir, args.out_zip)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
