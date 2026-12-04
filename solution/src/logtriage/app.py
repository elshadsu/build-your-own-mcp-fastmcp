"""Builds the Log Triage server object."""

from __future__ import annotations

from pathlib import Path

import fastmcp
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from opentelemetry import trace

from logtriage import __version__
from logtriage import prompts, resources, telemetry
from logtriage.log_setup import get_logger
from logtriage.scans import ScanStore
from logtriage.spans import RequestSpans
from logtriage.tools import context, files, findings, search, summary, timeline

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
        "Use read_lines for the lines around one line. Saved findings are listed at triage://reports. "
        "Use timeline with a scan_id to see how often a pattern occurs over time, and how a number "
        "in those lines moves. For a guided investigation, use the triage prompt."
    )


logger = get_logger()


class CallLog(Middleware):
    """One debug line for every tools/call, and the detail of a masked unexpected error at error.

    With telemetry enabled the debug line also names the request's trace.

    The middleware wraps the whole call, so a call the schema refuses before the tool runs still
    writes its line. Nothing logged here reaches the caller.
    """

    async def on_call_tool(self, context, call_next):
        name = context.message.name
        span = trace.get_current_span().get_span_context()
        if telemetry.enabled() and span.is_valid:
            logger.debug("tools/call tool=%s trace_id=%s", name, trace.format_trace_id(span.trace_id))
        else:
            logger.debug("tools/call tool=%s", name)
        try:
            return await call_next(context)
        except ToolError as exc:
            # The contract's own errors have no cause. A masked unexpected error keeps the
            # exception that was masked as its cause.
            cause = exc.__cause__
            if type(exc) is ToolError and cause is not None:
                logger.error(
                    "unexpected error in %s: %r", name, cause,
                    exc_info=(type(cause), cause, cause.__traceback__),
                )
            raise


def build_server(
    root: Path, reports: Path, read_only: bool = False, scan_ttl: int = DEFAULT_SCAN_TTL
) -> FastMCP:
    """Create the server and register its tools."""
    # FastMCP opens no request spans of its own, whatever FASTMCP_TELEMETRY_MODE says. It still
    # makes the caller's _meta trace context current, and RequestSpans opens the one SERVER span.
    fastmcp.settings.telemetry_mode = "propagation_only"
    server = FastMCP(
        name=NAME,
        version=__version__,
        instructions=instructions_for(scan_ttl),
        cache_ttl=FRESHNESS_SECONDS,
        cache_scope=FRESHNESS_SCOPE,
        mask_error_details=True,  # an unexpected error reaches the caller without its message
    )
    server.add_middleware(RequestSpans(server))  # first, so the span wraps logging and handlers
    server.add_middleware(CallLog())
    store = ScanStore(scan_ttl)
    files.register(server, root)
    summary.register(server, root, store)
    context.register(server, root, store)
    context.register_read_lines(server, root)
    timeline.register(server, root, store)
    resources.register(server, reports, store)
    prompts.register(server)
    search.register(server, root)
    if not read_only:
        findings.register(server, root, reports)
    return server