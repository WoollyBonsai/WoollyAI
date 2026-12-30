#!/usr/bin/env python3
"""Interactive Notch UI State Simulator (`demo_notch_states.py`).

Simulates the daemon WebSocket server (`ws://127.0.0.1:8766`) so you can preview
all 6 animated Notch UI states—including the bezel-to-floating-pill detachment,
gel bubbles, 12-bar waveform, working dots, confirmation card, answer card,
and error pill—without loading any LLM or STT model.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import websockets
from websockets.asyncio.server import ServerConnection


async def run_demo_sequence(ws: ServerConnection, loop_forever: bool = True) -> None:
    step_t = 0.0

    async def send(obj: dict) -> None:
        await ws.send(json.dumps(obj))

    while True:
        # 1. Idle (attached slim bezel pill)
        await send({
            "type": "state_changed",
            "state": "idle",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "Ready",
            "offline_only_lock": True,
        })
        await asyncio.sleep(2.0)

        # 2. Listening (attached top-bezel notch with 12-bar reactive waveform)
        await send({
            "type": "state_changed",
            "state": "listening",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "",
            "offline_only_lock": True,
        })
        for _ in range(42):
            step_t += 0.18
            bars = [
                round(0.18 + 0.78 * abs(math.sin(step_t + k * 0.45)), 3)
                for k in range(12)
            ]
            await send({
                "type": "audio_level",
                "rms_dbfs": -14.2,
                "bars": bars,
                "partial_transcript": "",
            })
            await asyncio.sleep(0.06)

        # 3. Working (disconnects from top bezel -> floating gel pill with spinner + 3 dots)
        await send({
            "type": "state_changed",
            "state": "tool_running",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "",
            "offline_only_lock": True,
        })
        await asyncio.sleep(2.4)

        # 4. Confirm (floating pill, Tier 2 crimson dot + literal command + Allow once / Deny)
        await send({
            "type": "confirm_required",
            "request_id": "demo_tier2",
            "kind": "shell_safety",
            "tier": 2,
            "risk_label": "TIER 2",
            "reason": "Privilege escalation",
            "command": "sudo dnf check-update",
            "cwd": "/home/user",
            "explanation": "Checks Fedora package updates as admin.",
        })
        await asyncio.sleep(3.5)

        # 5. Answer (floating pill, Copy + Close + Markdown + Ask... pill)
        await send({
            "type": "response_done",
            "request_id": "demo_resp",
            "markdown": (
                "Root `/` has **142 GiB** free out of **475 GiB**.\n\n"
                "```bash\ndf -h / && git status -sb\n```"
            ),
            "tools_used": [{"name": "shell_exec", "tier": 0, "exit_code": 0}],
            "error": None,
        })
        await asyncio.sleep(4.2)

        # 6. Error (floating pill, ! icon + Command failed + Close)
        await send({
            "type": "state_changed",
            "state": "error",
            "mode": "offline_local",
            "brain_provider": "none",
            "status_text": "Command failed",
            "offline_only_lock": True,
        })
        await asyncio.sleep(2.8)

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
                        "type": "response_done",
                        "request_id": "demo_chat",
                        "markdown": f"**Echo:** `{msg.get('text')}`",
                        "tools_used": [],
                        "error": None,
                    }))
        except websockets.ConnectionClosed:
            pass
        finally:
            demo_task.cancel()

    async with websockets.serve(handler, host, port):
        print(f"Demo WS server listening on ws://{host}:{port}. Launch woolly-notch-ui to preview all 6 states.")
        await asyncio.Future()


def main() -> None:
    parser = argparse.ArgumentParser(description="Preview all 6 Woolly Notch UI animated states")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    asyncio.run(serve_demo(args.host, args.port, args.once))


if __name__ == "__main__":
    main()
