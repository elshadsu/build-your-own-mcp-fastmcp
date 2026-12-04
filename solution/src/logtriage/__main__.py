"""Command line entry point: parses the flags and serves over stdio."""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
from pathlib import Path

from logtriage import __version__, telemetry
from logtriage.app import build_server
from logtriage.auth import ENV_NAME as TOKENS_ENV, parse_tokens
from logtriage.http import parse_address, serve_http
from logtriage.log_setup import LEVELS, configure_logging


def _readable_folder(path: str) -> bool:
    try:
        if not os.path.isdir(path) or not os.access(path, os.R_OK | os.X_OK):
            return False
        os.listdir(path)
    except OSError:
        return False
    return True


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="log-triage", description="Log Triage MCP server (stdio).")
    parser.add_argument("--root", required=True, metavar="DIR", help="log root; every path is resolved under it")
    parser.add_argument("--reports", default="reports", metavar="DIR", help="where save_finding writes (default: reports)")
    parser.add_argument("--read-only", action="store_true", help="do not register save_finding")
    parser.add_argument("--scan-ttl", type=int, default=900, metavar="SECONDS", help="how long a scan_id works, 1 or more (default: 900)")
    parser.add_argument(
        "--log-level", choices=list(LEVELS), default="warning", metavar="LEVEL",
        help="debug, info, warning or error: the server's own logging threshold (default: warning)",
    )
    parser.add_argument(
        "--http", metavar="HOST:PORT", default=None,
        help="serve streamable HTTP at /mcp on this address instead of stdio, for example 127.0.0.1:8765",
    )
    args = parser.parse_args(argv)
    if args.scan_ttl < 1:
        print("--scan-ttl must be 1 or more", file=sys.stderr)
        raise SystemExit(2)

    if not _readable_folder(args.root):
        print(f'log root "{args.root}" is not a readable folder', file=sys.stderr)
        raise SystemExit(2)

    address = tokens = None
    if args.http is not None:
        try:
            address = parse_address(args.http)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            raise SystemExit(2)
        if not os.environ.get(TOKENS_ENV):
            print(f"{TOKENS_ENV} is required with --http", file=sys.stderr)
            raise SystemExit(2)
        try:
            tokens = parse_tokens(os.environ[TOKENS_ENV])
        except ValueError as exc:
            print(exc, file=sys.stderr)
            raise SystemExit(2)
    configure_logging(args.log_level)
    telemetry.configure(__version__)
    server = build_server(Path(args.root).resolve(), Path(args.reports).resolve(), args.read_only, args.scan_ttl)
    # Over HTTP uvicorn finishes its graceful shutdown and then raises the signal again with the
    # handler that was in place before it started, so this handler runs after the server has drained.
    for name in ("SIGINT", "SIGTERM"):
        signal.signal(getattr(signal, name), telemetry.flush_and_exit)
    try:
        if address is None:
            server.run(transport="stdio", show_banner=False)
        else:
            asyncio.run(serve_http(server, *address, tokens, args.log_level))
    finally:
        telemetry.shutdown()


if __name__ == "__main__":
    main()
