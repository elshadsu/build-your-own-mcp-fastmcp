"""Builds the Log Triage server object."""

from __future__ import annotations

from pathlib import Path

from fastmcp import FastMCP

from logtriage import __version__
from logtriage import resources
from logtriage.scans import ScanStore
from logtriage.tools import context, files, findings, search, summary

NAME = "log-triage"

INSTRUCTIONS = (
    "Log Triage reads log files under one folder. Start with list_logs to see what is there. "
    "Use summarize_logs on a file or folder, with since and until when you know the time, to get "
    "counts and message groups instead of raw lines. Use search_logs to find the lines that match a "
    "pattern. Record a conclusion with save_finding and cite a file and line for every piece of "
    "evidence. All times are UTC."
)


DEFAULT_SCAN_TTL = 900
# The freshness pair of CONTRACT.md, section 4: ttlMs 30000, cacheScope private, on every list and read.
FRESHNESS_SECONDS = 30
FRESHNESS_SCOPE = "private"


def lifetime_text(seconds: int) -> str:
    """The exact scan lifetime: whole minutes when divisible by 60, seconds otherwise."""
    if seconds % 60 == 0:
        minutes = seconds // 60
        return f"{minutes} minute" if minutes == 1 else f"{minutes} minutes"
    return f"{seconds} second" if seconds == 1 else f"{seconds} seconds"


def instructions_for(scan_ttl: int) -> str:
    return (
        f"{INSTRUCTIONS} summarize_logs returns a scan_id that works for {lifetime_text(scan_ttl)}; "
        "pass it to group_lines to read one group's lines without scanning again. "
        "Use read_lines for the lines around one line. Saved findings are listed at triage://reports."
    )


def build_server(
    root: Path, reports: Path, read_only: bool = False, scan_ttl: int = DEFAULT_SCAN_TTL
) -> FastMCP:
    """Create the server and register its tools."""
    server = FastMCP(
        name=NAME,
        version=__version__,
        instructions=instructions_for(scan_ttl),
        cache_ttl=FRESHNESS_SECONDS,
        cache_scope=FRESHNESS_SCOPE,
        mask_error_details=True,  # an unexpected error reaches the caller without its message
    )
    store = ScanStore(scan_ttl)
    files.register(server, root)
    summary.register(server, root, store)
    context.register(server, root, store)
    context.register_read_lines(server, root)
    resources.register(server, reports, store)
    search.register(server, root)
    if not read_only:
        findings.register(server, root, reports)
    return server