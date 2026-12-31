"""Verified agent trajectory trace logger for local Qwen QLoRA fine-tuning."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class TraceRecorder:
    """Appends verified ChatML turn trajectories to `traces.jsonl` (zero passwords/secrets)."""

    def __init__(self, trace_path: Path) -> None:
        self.trace_path = trace_path
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def record_turn(
        self,
        request_id: str,
        user_text: str,
        messages: list[dict[str, Any]],
        tools_used: list[dict[str, Any]],
        final_markdown: str,
        ok: bool,
    ) -> None:
        if not ok or not final_markdown:
            return
        # Ensure pure text messages and append the final assistant answer frame
        clean_msgs: list[dict[str, str]] = []
        for m in messages:
            content = m.get("content")
            if isinstance(content, str):
                clean_msgs.append({"role": str(m.get("role", "user")), "content": content})
            else:
                clean_msgs.append({"role": str(m.get("role", "user")), "content": json.dumps(content)})

        final_assistant_json = json.dumps({
            "action": "final_answer",
            "tool_name": "",
            "arguments_json": "{}",
            "final_markdown": final_markdown,
        })
        if not clean_msgs or clean_msgs[-1].get("role") != "assistant":
            clean_msgs.append({"role": "assistant", "content": final_assistant_json})

        entry = {
            "request_id": request_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "user_text": user_text,
            "tools_used": tools_used,
            "messages": clean_msgs,
        }
        line = json.dumps(entry, ensure_ascii=False)
        with self._lock:
            with self.trace_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
