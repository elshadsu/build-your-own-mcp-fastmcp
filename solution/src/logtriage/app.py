"""Builds the Log Triage server object."""

from __future__ import annotations

from pathlib import Path

from fastmcp import FastMCP

from logtriage import __version__
from logtriage.tools import files, findings, search, summary

NAME = "log-triage"

INSTRUCTIONS = (
    "Log Triage reads log files under one folder. Start with list_logs to see what is there. "
    "Use summarize_logs on a file or folder, with since and until when you know the time, to get "
    "counts and message groups instead of raw lines. Use search_logs to find the lines that match a "
    "pattern. Record a conclusion with save_finding and cite a file and line for every piece of "
    "evidence. All times are UTC."
)


def build_server(root: Path, reports: Path, read_only: bool = False) -> FastMCP:
    """Create the server and register its tools."""
    server = FastMCP(name=NAME, version=__version__, instructions=INSTRUCTIONS)
    files.register(server, root)
    summary.register(server, root)
    search.register(server, root)
    if not read_only:
        findings.register(server, reports)
    return server
