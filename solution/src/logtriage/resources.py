"""The resources of CONTRACT.md, section 4: formats, reports, and the report and scan templates."""
from __future__ import annotations

import json
import os
from pathlib import Path

from fastmcp import FastMCP
from mcp import MCPError

from logtriage.auth import current_caller
from logtriage.scans import ScanStore

NOT_FOUND = -32602  # JSON-RPC invalid params, the protocol's resource-not-found code

_ALL_LEVELS = ["critical", "error", "warning", "info", "debug", "unknown"]

# name, levels, timestamp, example: the nine formats in the order of docs/log-formats.md.
# The example is the first line of the format's sample block that matches its sniff pattern.
_FORMATS = [
    ("app", _ALL_LEVELS, "yyyy-mm-ddTHH:MM:SS.fffZ",
     "2026-01-15T10:04:12.345Z ERROR billing charge failed order=A-1042 amount=19.99 "
     "client=192.0.2.10 trace=3f2a9c1e7b6d4a58"),
    ("nginx-access", ["error", "warning", "info", "unknown"], "dd/Mon/yyyy:HH:MM:SS \u00b1zzzz",
     '192.0.2.10 - - [15/Jan/2026:10:04:12 +0100] "GET /catalog/items?page=2 HTTP/1.1" 502 157 "-" '
     '"curl/8.5.0"'),
    ("nginx-error", _ALL_LEVELS, "yyyy/mm/dd HH:MM:SS",
     '2026/01/15 10:04:12 [crit] 41#41: *7 open() "/var/www/myhost/cache/a1.tmp" failed '
     "(13: Permission denied), client: 192.0.2.10, server: myhost"),
    ("php-fpm", _ALL_LEVELS, "dd-Mon-yyyy HH:MM:SS",
     "[15-Jan-2026 10:04:12] WARNING: [pool www] child 38 exited on signal 9 (SIGKILL) after "
     "12.5 seconds from start"),
    ("postgres", _ALL_LEVELS, "yyyy-mm-dd HH:MM:SS.fff UTC",
     "2026-01-15 10:04:12.345 UTC [2231] ERROR:  duplicate key value violates unique constraint "
     '"users_email_key"'),
    ("redis", ["warning", "info", "debug", "unknown"], "dd Mon yyyy HH:MM:SS.fff",
     "1:M 15 Jan 2026 10:04:12.345 # WARNING overcommit_memory is set to 0! Background save may "
     "fail under low memory condition."),
    ("syslog", ["unknown"], "yyyy-mm-ddTHH:MM:SS.fff\u00b1hh:mm",
     "2026-01-15T10:04:12.345678+02:00 myhost sshd[812]: Accepted publickey for deploy from "
     "192.0.2.10 port 50122 ssh2"),
    ("pytest", ["error", "info", "unknown"], "run header", "=== run 2026-01-15T10:00:00Z ==="),
    ("gotest", ["error", "info", "debug", "unknown"], "run header", "=== run 2026-01-15T10:00:00Z ==="),
]


def formats_document() -> dict:
    return {
        "formats": [
            {"name": name, "levels": levels, "timestamp": timestamp, "example": example}
            for name, levels, timestamp, example in _FORMATS
        ]
    }


def not_found(uri: str) -> MCPError:
    """The resource-not-found error of CONTRACT.md, section 4."""
    return MCPError(code=NOT_FOUND, message=f"Resource not found: {uri}", data={"uri": uri})


def is_report_name(name: str) -> bool:
    """The one rule for a report name, used by the list and by the read.

    A name is the file name without `.md`. It holds no dot (so no dot files and no embedded
    dots), no path separator and no NUL byte.
    """
    return bool(name) and not any(c in name for c in ".\\/\x00")


def _read_report(reports: Path, name: str) -> tuple[str, dict[str, str]] | None:
    """The text and the title, severity and created of a report the list would show; else None."""
    if not is_report_name(name):
        return None
    path = reports / f"{name}.md"
    try:
        if path.is_symlink() or not path.is_file():
            return None
        text = path.read_bytes().decode("utf-8", "replace")
    except OSError:
        return None
    found: dict[str, str] = {}
    for line in text.split("\n"):
        for key, prefix in (("title", "# "), ("severity", "- Severity: "), ("created", "- Saved: ")):
            if key not in found and line.startswith(prefix):
                found[key] = line[len(prefix):].rstrip("\r")
    if len(found) != 3:
        return None
    return text, found


def _report_names(reports: Path) -> list[str]:
    try:
        entries = [e.name for e in os.scandir(reports)]
    except OSError:
        return []
    names = [e[:-3] for e in entries if e.endswith(".md") and is_report_name(e[:-3])]
    names.sort(key=lambda n: n.encode("utf-8", "surrogateescape"))
    return names


def register(server: FastMCP, reports: Path, store: ScanStore) -> None:
    @server.resource(
        "triage://formats",
        name="formats",
        description="The nine log formats the server reads, with their levels and timestamps.",
        mime_type="application/json",
    )
    def formats() -> str:
        return json.dumps(formats_document(), ensure_ascii=False)

    @server.resource(
        "triage://reports",
        name="reports",
        description="The findings saved under the reports folder.",
        mime_type="application/json",
    )
    def report_list() -> str:
        items = []
        for name in _report_names(reports):
            report = _read_report(reports, name)
            if report is not None:
                items.append({"name": name, **report[1]})
        return json.dumps({"count": len(items), "reports": items}, ensure_ascii=False)

    @server.resource(
        "triage://reports/{name}",
        name="report",
        description="One saved finding, as the markdown file.",
        mime_type="text/markdown",
    )
    def report(name: str) -> str:
        found = _read_report(reports, name)
        if found is None:
            raise not_found(f"triage://reports/{name}")
        return found[0]

    @server.resource(
        "triage://scans/{scan_id}",
        name="scan",
        description="The summarize_logs result of one scan that has not expired.",
        mime_type="application/json",
    )
    def scan(scan_id: str) -> str:
        stored = store.get(current_caller(), scan_id)
        if stored is None:
            raise not_found(f"triage://scans/{scan_id}")
        return json.dumps(stored.summary.model_dump(mode="json"), ensure_ascii=False)
