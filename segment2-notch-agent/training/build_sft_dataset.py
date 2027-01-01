"""Build and validate ChatML SFT dataset (`train.jsonl` / `val.jsonl`) + Kaggle zip for Qwen3-4B Hand LoRA.

Combines curated canonical examples (RAM vs Disk disambiguation, `inspect_cli_help`,
RAG & personal system profile knowledge, smart permanent memory vs to-do list management,
KWin/AT-SPI/RapidOCR GUI click grounding, two-way `agy_cli`/Claude Brain delegation,
Safety Gate honesty, and concise voice prosody) with verified live `traces.jsonl`.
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
    "You are Woolly Local Hand, a smart, concise offline Fedora KDE assistant.\n"
    "Tool routing & memory intelligence:\n"
    "- Time/date/battery/RAM/swap/disk/CPU -> `system_monitor` (`{}`).\n"
    "- Permanent personal preferences/facts/IPs/recipes -> `memory_save`.\n"
    "- Tasks/reminders/checklists -> `todo_manage` (`add`/`list`/`complete`/`delete`).\n"
    "- Recall profile, notes, repo docs, recipes -> `rag_search`.\n"
    "- Unknown flags -> `inspect_cli_help` first.\n"
    "- Screen inspection -> `desktop_observe` -> `gui_action`.\n"
    "- Heavy multi-file tasks -> `ask_brain` (`agy_cli`/`claude_code`).\n"
    "- Commands/sudo -> `shell_exec`; clipboard -> `clipboard_manage`.\n"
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


def profile_grounded_examples(profile: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Generate grounded personal/system SFT trajectories from live `system_profile.json`."""
    if not profile:
        return []
    user = profile.get("username", "woolly")
    os_name = profile.get("os", "Fedora Linux")
    gpu = profile.get("nvidia_gpu", "NVIDIA RTX 5060")
    ram = profile.get("ram_total_gb", 32.0)
    locs = profile.get("known_locations", {})
    repo_p = locs.get("repo_root", "/home/woolly/Work/WoollyAI")
    projects = ", ".join(profile.get("work_projects", [])[:6]) or "WoollyAI"

    return [
        {
            "id": "profile_hardware_specs_01",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "What hardware and OS am I running right now?"},
                {"role": "assistant", "content": _tc("rag_search", {"query": "profile hardware os gpu ram", "limit": 3, "kind": "workspace"})},
                {
                    "role": "user",
                    "content": f'TOOL_OK (exit 0)\nSTDOUT:\n[{{"kind": "workspace", "title": "profile:hardware_os", "content": "User {user} on {os_name}, {ram} GB RAM, GPU: {gpu}."}}]',
                },
                {
                    "role": "assistant",
                    "content": _ans(f"You're running {os_name} on your laptop with {ram} GB of RAM and {gpu}."),
                },
            ],
        },
        {
            "id": "profile_locations_02",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Where is my Woolly repo and what projects do I have in Work?"},
                {"role": "assistant", "content": _tc("rag_search", {"query": "locations projects work_dir repo_root", "limit": 3, "kind": "workspace"})},
                {
                    "role": "user",
                    "content": f'TOOL_OK (exit 0)\nSTDOUT:\n[{{"kind": "workspace", "title": "profile:locations_tools", "content": "repo_root={repo_p}, work_projects={projects}"}}]',
                },
                {
                    "role": "assistant",
                    "content": _ans(f"Your Woolly repo is at `{repo_p}`, and your Work directory includes: {projects}."),
                },
            ],
        },
        {
            "id": "profile_workstyle_03",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "How should we handle git commits and external cloud calls?"},
                {"role": "assistant", "content": _tc("rag_search", {"query": "user preferences workstyle git offline", "limit": 3, "kind": "workspace"})},
                {
                    "role": "user",
                    "content": 'TOOL_OK (exit 0)\nSTDOUT:\n[{"kind": "workspace", "title": "profile:user_workstyle", "content": "Offline-first on 127.0.0.1; informal concise commits; escalate to agy CLI only when unlocked and confirmed."}]',
                },
                {
                    "role": "assistant",
                    "content": _ans("I stay strictly offline on 127.0.0.1 unless unlocked and confirmed, keep commits casual and direct, and escalate heavy coding cleanly to agy CLI."),
                },
            ],
        },
    ]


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
            "id": "seed_battery_and_time_03",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "What time is it and how's my battery?"},
                {"role": "assistant", "content": _tc("system_monitor", {})},
                {
                    "role": "user",
                    "content": 'TOOL_OK (exit 0)\nSTDOUT:\n{"local_datetime": "2027-01-01 23:05:12 IST", "battery_percent": 77, "battery_status": "Not charging"}',
                },
                {
                    "role": "assistant",
                    "content": _ans("It's 11:05 PM IST right now, and your battery is at 77%, not charging."),
                },
            ],
        },
        {
            "id": "seed_permanent_memory_decision_04",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Remember that I always deploy my personal experiments to port 9095 on the Xeon server."},
                {
                    "role": "assistant",
                    "content": _tc("memory_save", {
                        "kind": "note",
                        "title": "Xeon experiment port",
                        "content": "Personal experiments deploy to port 9095 on the Xeon LAN server.",
                        "tags": "xeon port preference",
                    }),
                },
                {
                    "role": "user",
                    "content": "TOOL_OK (exit 0)\nSTDOUT:\nSaved note 'Xeon experiment port' (mem_1234567890)",
                },
                {
                    "role": "assistant",
                    "content": _ans("Got it! I saved your Xeon port 9095 preference to permanent memory."),
                },
            ],
        },
        {
            "id": "seed_todo_add_05",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Add a high priority todo to record 100 more lines in Voice Studio tonight."},
                {
                    "role": "assistant",
                    "content": _tc("todo_manage", {
                        "action": "add",
                        "title": "Record 100 more lines in Voice Studio",
                        "priority": "high",
                        "due": "tonight",
                    }),
                },
                {
                    "role": "user",
                    "content": 'TOOL_OK (exit 0)\nSTDOUT:\n{"added": {"id": "todo_ab12cd34", "title": "Record 100 more lines in Voice Studio", "priority": "high", "due": "tonight"}}',
                },
                {
                    "role": "assistant",
                    "content": _ans("Added high-priority task: Record 100 more lines in Voice Studio, due tonight!"),
                },
            ],
        },
        {
            "id": "seed_todo_list_and_complete_06",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Mark my Voice Studio recording task as done."},
                {
                    "role": "assistant",
                    "content": _tc("todo_manage", {"action": "complete", "title": "Voice Studio"}),
                },
                {
                    "role": "user",
                    "content": "TOOL_OK (exit 0)\nSTDOUT:\nCompleted todo 'Record 100 more lines in Voice Studio' (todo_ab12cd34).",
                },
                {
                    "role": "assistant",
                    "content": _ans("Nice work! I marked your Voice Studio recording task complete."),
                },
            ],
        },
        {
            "id": "seed_cli_help_before_run_07",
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
            "id": "seed_rag_memory_08",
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
            "id": "seed_offline_lock_honesty_09",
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
            "id": "seed_tier2_denial_honesty_10",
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
            "id": "seed_gui_observe_and_click_11",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Click the Play button in Voice Studio."},
                {"role": "assistant", "content": _tc("desktop_observe", {"mode": "auto", "max_elements": 40})},
                {
                    "role": "user",
                    "content": 'TOOL_OK (exit 0)\nSTDOUT:\nDesktop (layer0_atspi+layer1_ocr, 180ms): app=\'Firefox\', frame=1280x720, screen=2048x1152\nElements:\n[1] (ocr:ocr_text) "Record" @(240,410)\n[2] (ocr:ocr_text) "Play Trimmed" @(380,410)',
                },
                {"role": "assistant", "content": _tc("gui_action", {"action": "click_element", "element_id": 2})},
                {
                    "role": "user",
                    "content": "TOOL_OK (exit 0)\nSTDOUT:\nClicked [2] 'Play Trimmed' at norm=(297,570) on screen=2048x1152",
                },
                {
                    "role": "assistant",
                    "content": _ans("Done! I clicked the Play Trimmed button for you."),
                },
            ],
        },
        {
            "id": "seed_ask_brain_agy_cli_12",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "Ask Antigravity CLI to review the Notch UI animations and suggest any Qt perf fixes."},
                {
                    "role": "assistant",
                    "content": _tc("ask_brain", {
                        "task": "Review segment2-notch-agent/notch-ui QML animations for Qt 6 performance.",
                        "provider": "agy_cli",
                    }),
                },
                {
                    "role": "user",
                    "content": "TOOL_OK (exit 0)\nSTDOUT:\n[antigravity_cli]\nAnimations look clean; QML cache and SpringAnimation keep overhead low.",
                },
                {
                    "role": "assistant",
                    "content": _ans("Antigravity checked the Notch UI QML files and confirmed the spring animations look good and lightweight."),
                },
            ],
        },
        {
            "id": "seed_clipboard_read_13",
            "messages": [
                {"role": "system", "content": CORE_SYSTEM_PROMPT},
                {"role": "user", "content": "What did I just copy to my clipboard?"},
                {"role": "assistant", "content": _tc("clipboard_manage", {"action": "read"})},
                {
                    "role": "user",
                    "content": "TOOL_OK (exit 0)\nSTDOUT:\nhttps://github.com/WoollyBonsai/WoollyAI",
                },
                {
                    "role": "assistant",
                    "content": _ans("Your clipboard holds the GitHub repo URL for WoollyAI."),
                },
            ],
        },
        {
            "id": "seed_voice_greeting_14",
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
    profile_json: Path | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    examples: list[dict[str, Any]] = list(curated_seed_examples())

    profile_data: dict[str, Any] | None = None
    if profile_json and profile_json.is_file():
        try:
            profile_data = json.loads(profile_json.read_text(encoding="utf-8"))
        except Exception:
            profile_data = None
    prof_examples = profile_grounded_examples(profile_data)
    examples.extend(prof_examples)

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
        "profile_examples": len(prof_examples),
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
    parser.add_argument("--profile-json", type=Path, default=repo_root / "data" / "agent_memory" / "system_profile.json")
    args = parser.parse_args()
    report = build_sft_bundle(args.traces, args.out_dir, args.out_zip, profile_json=args.profile_json)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
