"""The summarize_logs tool."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from logtriage.logs.formats import LEVEL_RANK, UNKNOWN, format_time, parse_time_text
from logtriage.logs.groups import group_id, pattern_of
from logtriage.logs.reader import PathOutsideRoot, file_format, list_files, read_lines, resolve_path
from logtriage.models import (
    ByLevel,
    Example,
    Group,
    MinLevel,
    Skipped,
    SummarizeLogsResult,
)

TEXT_LIMIT = 500
SKIPPED_LIMIT = 20
GROUP_FILES = 5


def parse_bound(name: str, value: str | None) -> datetime | None:
    """Read a `since` or `until` argument; a value that does not read is a tool error."""
    if value is None:
        return None
    parsed = parse_time_text(value)
    if parsed is None:
        raise ToolError(
            f"{name} must be YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS[.fff]][Z|+HH:MM], got {value!r}"
        )
    return parsed


def in_window(time: datetime | None, since: datetime | None, until: datetime | None) -> bool:
    """since <= time < until; an untimed line is in only a window with no ends."""
    if since is None and until is None:
        return True
    if time is None:
        return False
    if since is not None and time < since:
        return False
    if until is not None and time >= until:
        return False
    return True


def level_passes(level: str, min_level: str) -> bool:
    if min_level == "any":
        return True
    return LEVEL_RANK[level] >= LEVEL_RANK[min_level]


@dataclass
class _Group:
    format: str
    level: str
    pattern: str
    example: Example
    count: int = 0
    first: datetime | None = None
    last: datetime | None = None
    files: list[str] = field(default_factory=list)

    def add(self, path: str, time: datetime | None) -> None:
        self.count += 1
        if time is not None:
            if self.first is None or time < self.first:
                self.first = time
            if self.last is None or time > self.last:
                self.last = time
        if not self.files or self.files[-1] != path:
            self.files.append(path)


def register(server: FastMCP, root: Path) -> None:
    @server.tool(
        name="summarize_logs",
        title="Summarize logs",
        description=(
            "Summarize a log file or folder in a time window: lines scanned, counts by level, and "
            "message groups (lines with the same format, level and pattern) at or above min_level, "
            "most frequent first, each with its times, files and one example line."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    def summarize_logs(
        path: Annotated[str, Field(max_length=500)] = ".",
        since: Annotated[str | None, Field(max_length=40)] = None,
        until: Annotated[str | None, Field(max_length=40)] = None,
        min_level: MinLevel = "warning",
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> SummarizeLogsResult:
        start = parse_bound("since", since)
        end = parse_bound("until", until)
        try:
            _, normalized = resolve_path(root, path)
            files = list_files(root, path)
        except (PathOutsideRoot, OSError, ValueError) as exc:
            raise ToolError(str(exc)) from exc

        skipped: list[Skipped] = []
        files_scanned = lines_scanned = lines_in_window = 0
        first_seen: datetime | None = None
        last_seen: datetime | None = None
        by_level = {level: 0 for level in LEVEL_RANK}
        groups: dict[tuple[str, str, str], _Group] = {}

        for log in files:
            fmt = file_format(log.location)
            if fmt == UNKNOWN:
                skipped.append(Skipped(path=log.path, reason="unknown format"))
                continue
            files_scanned += 1
            for line in read_lines(log.location, fmt):
                lines_scanned += 1
                if not in_window(line.time, start, end):
                    continue
                lines_in_window += 1
                by_level[line.level] += 1
                if line.time is not None:
                    if first_seen is None or line.time < first_seen:
                        first_seen = line.time
                    if last_seen is None or line.time > last_seen:
                        last_seen = line.time
                if not level_passes(line.level, min_level):
                    continue
                pattern = pattern_of(line.message)
                key = (fmt, line.level, pattern)
                group = groups.get(key)
                if group is None:
                    example = Example(file=log.path, line=line.number, text=line.text[:TEXT_LIMIT])
                    group = groups[key] = _Group(fmt, line.level, pattern, example)
                group.add(log.path, line.time)

        built = [
            Group(
                group_id=group_id(g.format, g.level, g.pattern),
                format=g.format,
                level=g.level,
                pattern=g.pattern,
                count=g.count,
                first_seen=format_time(g.first) if g.first else None,
                last_seen=format_time(g.last) if g.last else None,
                file_count=len(g.files),
                files=g.files[:GROUP_FILES],
                example=g.example,
            )
            for g in groups.values()
        ]
        # Count, highest first; first_seen, earliest first, none last; then group_id.
        built.sort(key=lambda g: (-g.count, g.first_seen is None, g.first_seen or "", g.group_id))
        total = len(built)
        shown_groups = built[:limit]
        note = ""
        if len(shown_groups) < total:
            note = (
                f"Showing {len(shown_groups)} of {total} groups. "
                "Raise limit (up to 100) or narrow the path or the window."
            )
        skipped.sort(key=lambda s: s.path.encode("utf-8", "surrogateescape"))
        return SummarizeLogsResult(
            path=normalized,
            since=format_time(start) if start else None,
            until=format_time(end) if end else None,
            min_level=min_level,
            files_scanned=files_scanned,
            skipped=skipped[:SKIPPED_LIMIT],
            lines_scanned=lines_scanned,
            lines_in_window=lines_in_window,
            first_seen=format_time(first_seen) if first_seen else None,
            last_seen=format_time(last_seen) if last_seen else None,
            by_level=ByLevel(**by_level),
            groups=shown_groups,
            total_groups=total,
            shown=len(shown_groups),
            note=note,
        )
