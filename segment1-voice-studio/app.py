"""Entrypoint for Segment 1: Woolly Voice Studio."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import uvicorn

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from studio.config import load_config
from studio.server.api import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Woolly Voice Studio (Segment 1)")
    parser.add_argument("--host", default=None, help="Bind host (default from config.toml: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default from config.toml: 8765)")
    parser.add_argument("--backend", default=None, help="Audio backend override: auto|pipewire|sounddevice|mock")
    args = parser.parse_args()

    cfg = load_config()
    if args.host:
        cfg.host = args.host
    if args.port:
        cfg.port = args.port
    if args.backend:
        cfg.audio_backend = args.backend

    app = create_app(cfg)
    print(f"Woolly Voice Studio running at http://{cfg.host}:{cfg.port} (backend={cfg.audio_backend})")
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")


if __name__ == "__main__":
    main()
