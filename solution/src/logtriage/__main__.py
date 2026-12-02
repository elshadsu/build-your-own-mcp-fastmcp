"""Command line entry point: parses the flags and serves over stdio."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from logtriage.app import build_server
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
    args = parser.parse_args(argv)
    if args.scan_ttl < 1:
        print("--scan-ttl must be 1 or more", file=sys.stderr)
        raise SystemExit(2)

    if not _readable_folder(args.root):
        print(f'log root "{args.root}" is not a readable folder', file=sys.stderr)
        raise SystemExit(2)

    configure_logging(args.log_level)
    server = build_server(Path(args.root).resolve(), Path(args.reports).resolve(), args.read_only, args.scan_ttl)
    server.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
