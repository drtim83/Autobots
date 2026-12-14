"""Autobots CLI entrypoint (`autobots serve`, `autobots doctor`, `autobots setup`)."""

from __future__ import annotations

import argparse
import asyncio
import json

import uvicorn

from . import __author__, __version__
from .config import ConfigManager
from .llama_manager import LlamaManager
from .prerequisites import PrerequisiteManager
from .server import create_app
from .ws_hub import WSHub


async def _run_doctor() -> int:
    cfg = ConfigManager()
    llama = LlamaManager(cfg)
    pm = PrerequisiteManager(cfg, llama, WSHub())
    report = await pm.check_all()
    print(f"Autobots v{__version__} — {__author__}")
    print(f"System: {report['system']['chip']} ({report['system']['ram_total_gb']} GB RAM)")
    print(f"Advice: {report['system']['recommendation']}\n")
    for chk in report["checks"]:
        mark = "OK  " if chk["ok"] else "MISS"
        print(f"[{mark}] {chk['name']}: {chk['detail']}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="autobots",
        description=f"Autobots v{__version__} — Hybrid local llama.cpp + Gemini multi-agent platform by {__author__}",
    )
    sub = parser.add_subparsers(dest="cmd")

    p_serve = sub.add_parser("serve", help="Start Autobots API, UI & Telegram gateway")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8787)

    sub.add_parser("doctor", help="Inspect macOS prerequisites, llama.cpp, Gemini & Telegram")
    sub.add_parser("setup", help="Print prerequisite JSON status")
    sub.add_parser("version", help="Show version and author")

    args = parser.parse_args()

    if args.cmd == "version":
        print(f"Autobots v{__version__} by {__author__}")
        return
    if args.cmd == "doctor":
        raise SystemExit(asyncio.run(_run_doctor()))
    if args.cmd == "setup":
        cfg = ConfigManager()
        pm = PrerequisiteManager(cfg, LlamaManager(cfg), WSHub())
        print(json.dumps(asyncio.run(pm.check_all()), indent=2))
        return

    host = getattr(args, "host", "127.0.0.1")
    port = getattr(args, "port", 8787)
    app = create_app(start_background=True)
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
