#!/usr/bin/env python3
"""Interactive Notch UI State Simulator (`demo_notch_states.py`).

Simulates the daemon WebSocket server (`ws://127.0.0.1:8766`) so you can preview
all 5 animated Notch UI states—including the live 12-bar waveform, Tier 1/Tier 2
Safety Gate confirmation cards, and Markdown quick-chat response—without loading
any LLM or STT model.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
import websockets
from websockets.asyncio.server import ServerConnection


async def run_demo_sequence(ws: ServerConnection, loop_forever: bool = True) -> None:
    step_t = 0.0

    async def send(obj: dict) -> None:
        await ws.send(json.dumps(obj))

    while True:
        # 1. Idle
        await send({
            "type": "state_changed",
            "state": "idle",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "Ready",
            "offline_only_lock": True,
        })
        await asyncio.sleep(2.2)

        # 2. Listening with reactive 12-bar waveform
        await send({
            "type": "state_changed",
            "state": "listening",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "Listening...",
            "offline_only_lock": True,
        })
        for i in range(45):
            step_t += 0.18
            bars = [
                round(0.2 + 0.75 * abs(math.sin(step_t + k * 0.45)), 3)
                for k in range(12)
            ]
            partial = "check disk space and git status" if i > 18 else "check disk space..."
            await send({
                "type": "audio_level",
                "rms_dbfs": -14.2,
                "bars": bars,
                "partial_transcript": partial,
            })
            await asyncio.sleep(0.06)

        # 3. Thinking / Tool Running (Offline Local)
        await send({
            "type": "state_changed",
            "state": "tool_running",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "Running `df -h && git status`...",
            "offline_only_lock": True,
        })
        await asyncio.sleep(2.4)

        # 3b. Brain Escalated indicator preview
        await send({
            "type": "state_changed",
            "state": "thinking",
            "mode": "brain_escalated",
            "brain_provider": "antigravity",
            "status_text": "Brain Escalated: Reviewing multi-file plan...",
            "offline_only_lock": False,
        })
        await asyncio.sleep(2.2)

        # 4. Safety Confirmation Gate (Tier 2 Crimson)
        await send({
            "type": "state_changed",
            "state": "confirm_required",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "Awaiting confirmation",
            "offline_only_lock": True,
        })
        await send({
            "type": "confirm_required",
            "request_id": "demo_tier2",
            "kind": "shell_safety",
            "tier": 2,
            "risk_label": "TIER 2 — SUDO / PRIVILEGE ESCALATION",
            "reason": "Privilege escalation via 'sudo' wrapping 'dnf check-update'",
            "command": "sudo dnf check-update",
            "cwd": "/home/woolly/Work/WoollyAI",
            "explanation": "Requests administrator privileges via pkexec to check Fedora updates.",
        })
        await asyncio.sleep(4.0)

        # 5. Responding with Markdown + code block + quick-chat input
        await send({
            "type": "state_changed",
            "state": "responding",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "Ready",
            "offline_only_lock": True,
        })
        await send({
            "type": "response_done",
            "request_id": "demo_resp",
            "markdown": (
                "### System Check Complete\n"
                "- Root `/` free: **142 GiB**\n"
                "- Git branch: `main` (clean)\n\n"
                "```bash\ndf -h / && git status -sb\n```"
            ),
            "tools_used": [{"name": "shell_exec", "tier": 0, "exit_code": 0}],
            "error": None,
        })
        await asyncio.sleep(5.0)
        if not loop_forever:
            break


async def serve_demo(host: str, port: int, once: bool) -> None:
    async def handler(ws: ServerConnection) -> None:
        print("Notch UI connected to demo server!")
        demo_task = asyncio.create_task(run_demo_sequence(ws, loop_forever=not once))
        try:
            async for raw in ws:
                msg = json.loads(str(raw))
                print("UI -> Demo:", msg)
                if msg.get("type") == "submit_text":
                    await ws.send(json.dumps({
                        "type": "state_changed",
                        "state": "responding",
                        "mode": "offline_local",
                        "brain_provider": "none",
                        "status_text": "Echo",
                        "offline_only_lock": True,
                    }))
                    await ws.send(json.dumps({
                        "type": "response_done",
                        "request_id": "demo_chat",
                        "markdown": f"**Demo Echo:** `{msg.get('text')}`",
                        "tools_used": [],
                        "error": None,
                    }))
        except websockets.ConnectionClosed:
            pass
        finally:
            demo_task.cancel()

    async with websockets.serve(handler, host, port):
        print(f"Demo WS server listening on ws://{host}:{port}. Launch woolly-notch-ui to preview all 5 states.")
        await asyncio.Future()


def main() -> None:
    parser = argparse.ArgumentParser(description="Preview all 5 Woolly Notch UI animated states")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    asyncio.run(serve_demo(args.host, args.port, args.once))


if __name__ == "__main__":
    main()
