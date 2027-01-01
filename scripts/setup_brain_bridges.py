#!/usr/bin/env python3
"""Configure two-way MCP bridges between Woolly Local Hand, Antigravity (`agy` CLI), and Claude Code."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MCP_SERVER_SCRIPT = REPO_ROOT / "segment2-notch-agent" / "woolly_agent" / "mcp_bridge" / "server.py"


def main() -> None:
    py = sys.executable or "/usr/bin/python3"
    agy_bin = shutil.which("agy") or str(Path.home() / ".local" / "bin" / "agy")
    if Path(agy_bin).is_file():
        cmd = [agy_bin, "mcp", "add", "woolly-local-hand", py, str(MCP_SERVER_SCRIPT)]
        print("Registering woolly-local-hand with Antigravity (`agy mcp add`)...")
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            print("OK:", proc.stdout.strip() or "woolly-local-hand added to agy MCP registry")
        else:
            print("WARN (`agy mcp add` exit", proc.returncode, "):", proc.stderr.strip() or proc.stdout.strip())
    else:
        print("`agy` CLI not found; install Antigravity CLI to register MCP automatically.")

    claude_bin = shutil.which("claude")
    if claude_bin:
        cmd_c = [claude_bin, "mcp", "add", "woolly-local-hand", "--", py, str(MCP_SERVER_SCRIPT)]
        print("Registering woolly-local-hand with Claude Code (`claude mcp add`)...")
        proc_c = subprocess.run(cmd_c, capture_output=True, text=True, check=False)
        print("Claude status:", proc_c.returncode, proc_c.stdout.strip() or proc_c.stderr.strip())
    else:
        print(
            "\nClaude Code not found yet. Once installed later, run:\n"
            f"  claude mcp add woolly-local-hand -- {py} {MCP_SERVER_SCRIPT}"
        )


if __name__ == "__main__":
    main()
