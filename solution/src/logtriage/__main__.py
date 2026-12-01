"""Command line entry point: parses the flags and serves over stdio."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from logtriage.app import build_server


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
    args = parser.parse_args(argv)

    if not _readable_folder(args.root):
        print(f'log root "{args.root}" is not a readable folder', file=sys.stderr)
        raise SystemExit(2)

    server = build_server(Path(args.root).resolve(), Path(args.reports).resolve(), args.read_only)
    server.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
