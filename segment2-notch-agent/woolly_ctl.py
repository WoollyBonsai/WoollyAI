#!/usr/bin/env python3
"""woolly-ctl — CLI trigger for Woolly Notch UI (via D-Bus) and Agent Daemon (via WebSocket)."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import sys

import websockets


def trigger_dbus(method: str) -> bool:
    qdbus = shutil.which("qdbus") or shutil.which("qdbus6")
    if not qdbus:
        return False
    proc = subprocess.run(
        [qdbus, "org.woolly.NotchAgent", "/NotchAgent", f"org.woolly.NotchAgent.{method}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


async def ws_send(payload: dict, host: str = "127.0.0.1", port: int = 8766, wait_response: bool = False) -> None:
    uri = f"ws://{host}:{port}"
    async with websockets.connect(uri) as ws:
        await ws.send(json.dumps(payload))
        if wait_response:
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("type") == "response_done":
                    print(msg.get("markdown", ""))
                    break
                if msg.get("type") == "confirm_required":
                    print(f"[CONFIRM REQUIRED] {msg.get('risk_label')}: {msg.get('command')}")
                    break


def main() -> None:
    parser = argparse.ArgumentParser(prog="woolly-ctl", description="Control Woolly Notch UI and Daemon")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("toggle", help="Toggle Notch UI (D-Bus -> WS fallback)")
    sub.add_parser("listen", help="Start voice listening")
    sub.add_parser("stop", help="Stop listening / cancel turn")
    ask_p = sub.add_parser("ask", help="Send a text prompt silently")
    ask_p.add_argument("text", nargs="+")
    lock_p = sub.add_parser("offline-lock", help="Enable or disable offline-only lock")
    lock_p.add_argument("state", choices=["on", "off"])

    args = parser.parse_args()
    if args.cmd == "toggle":
        if trigger_dbus("Toggle"):
            return
        asyncio.run(ws_send({"type": "start_listening", "mode": "toggle"}))
    elif args.cmd == "listen":
        if not trigger_dbus("Listen"):
            asyncio.run(ws_send({"type": "start_listening", "mode": "toggle"}))
    elif args.cmd == "stop":
        asyncio.run(ws_send({"type": "stop_listening"}))
    elif args.cmd == "ask":
        asyncio.run(ws_send({"type": "submit_text", "text": " ".join(args.text)}, wait_response=True))
    elif args.cmd == "offline-lock":
        asyncio.run(ws_send({"type": "toggle_offline_lock", "enabled": args.state == "on"}))


if __name__ == "__main__":
    main()
