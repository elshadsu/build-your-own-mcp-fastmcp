"""The summarize_logs tool."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from logtriage.errors import e3_bad_time, e4_until_not_later
from logtriage.logs.formats import LEVEL_RANK, format_time, parse_time_text
from logtriage.logs.groups import group_id, pattern_of
from logtriage.logs.reader import (
    FileTooLarge,
    UnreadableFile,
    read_failure,
    read_lines,
    resolve_path,
    skip_reason,
    walk_files,
)
from logtriage.auth import current_caller
from logtriage.scans import MAX_LINES_PER_GROUP, Scan, ScanStore, StoredGroup, new_scan_id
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
    """Read a `since` or `until` argument; a value that does not read is refused with E3."""
    if value is None:
        return None
    parsed = parse_time_text(value)
    if parsed is None:
        raise ToolError(e3_bad_time(name))
    return parsed


def parse_window(since: str | None, until: str | None) -> tuple[datetime | None, datetime | None]:
    """Both ends of a window. A bad end is E3 (`since` is reported first); an `until` that is
    not later than `since` is E4. Times are already cut to whole seconds."""
    start = parse_bound("since", since)
    end = parse_bound("until", until)
    if start is not None and end is not None and end <= start:
        raise ToolError(e4_until_not_later())
    return start, end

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
    positions: list[tuple[int, int]] = field(default_factory=list)

    def add(self, path: str, time: datetime | None, file_index: int, number: int) -> None:
        self.count += 1
        if len(self.positions) < MAX_LINES_PER_GROUP:
            self.positions.append((file_index, number))
        if time is not None:
            if self.first is None or time < self.first:
                self.first = time
            if self.last is None or time > self.last:
                self.last = time
        if not self.files or self.files[-1] != path:
            self.files.append(path)

    def merge(self, other: _Group) -> None:
        """Add the lines `other` holds from one later file, as if they had been added here."""
        self.count += other.count
        self.positions.extend(other.positions[: max(0, MAX_LINES_PER_GROUP - len(self.positions))])
        if other.first is not None and (self.first is None or other.first < self.first):
            self.first = other.first
        if other.last is not None and (self.last is None or other.last > self.last):
            self.last = other.last
        for path in other.files:
            if not self.files or self.files[-1] != path:
                self.files.append(path)


@dataclass
class _FilePart:
    """What one file adds to a summary. It counts only once the whole file has been read, so a
    file that fails halfway adds nothing, and each file is read only once."""

    lines_scanned: int = 0
    lines_in_window: int = 0
    first_seen: datetime | None = None
    last_seen: datetime | None = None
    by_level: dict[str, int] = field(default_factory=lambda: {level: 0 for level in LEVEL_RANK})
    groups: dict[tuple[str, str, str], _Group] = field(default_factory=dict)


def register(server: FastMCP, root: Path, store: ScanStore) -> None:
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
        called = datetime.fromtimestamp(store.now(), timezone.utc)
        start, end = parse_window(since, until)
        _, normalized = resolve_path(root, path)
        files = walk_files(root, path)

        skipped: list[Skipped] = []
        files_scanned = lines_scanned = lines_in_window = 0
        first_seen: datetime | None = None
        last_seen: datetime | None = None
        by_level = {level: 0 for level in LEVEL_RANK}
        groups: dict[tuple[str, str, str], _Group] = {}
        scanned: list[str] = []
        scanned_formats: list[str] = []

        for log in files:
            fmt, reason = skip_reason(log)
            file_index = len(scanned)
            part = _FilePart()
            if reason is None:
                try:
                    for line in read_lines(log.location, fmt):
                        part.lines_scanned += 1
                        if not in_window(line.time, start, end):
                            continue
                        part.lines_in_window += 1
                        part.by_level[line.level] += 1
                        if line.time is not None:
                            if part.first_seen is None or line.time < part.first_seen:
                                part.first_seen = line.time
                            if part.last_seen is None or line.time > part.last_seen:
                                part.last_seen = line.time
                        if not level_passes(line.level, min_level):
                            continue
                        pattern = pattern_of(line.message)
                        key = (fmt, line.level, pattern)
                        group = part.groups.get(key)
                        if group is None:
                            example = Example(file=log.path, line=line.number, text=line.text[:TEXT_LIMIT])
                            group = part.groups[key] = _Group(fmt, line.level, pattern, example)
                        group.add(log.path, line.time, file_index, line.number)
                except (FileTooLarge, UnreadableFile) as exc:
                    reason = read_failure(exc)
            if reason is not None:
                skipped.append(Skipped(path=log.path, reason=reason))
                continue
            files_scanned += 1
            scanned.append(log.path)
            scanned_formats.append(fmt)
            lines_scanned += part.lines_scanned
            lines_in_window += part.lines_in_window
            for level, count in part.by_level.items():
                by_level[level] += count
            if part.first_seen is not None and (first_seen is None or part.first_seen < first_seen):
                first_seen = part.first_seen
            if part.last_seen is not None and (last_seen is None or part.last_seen > last_seen):
                last_seen = part.last_seen
            for key, group in part.groups.items():
                if key in groups:
                    groups[key].merge(group)
                else:
                    groups[key] = group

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
        expires = called + timedelta(seconds=store.ttl_seconds)
        result = SummarizeLogsResult(
            scan_id=new_scan_id(),
            expires_at=format_time(expires),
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
        store.add(
            Scan(
                scan_id=result.scan_id,
                caller=current_caller(),
                expires_at=called.timestamp() + store.ttl_seconds,
                request={"path": normalized, "since": result.since, "until": result.until,
                         "min_level": min_level, "limit": limit},
                files=scanned,
                formats=scanned_formats,
                groups={
                    group_id(g.format, g.level, g.pattern): StoredGroup(g.pattern, g.count, g.positions)
                    for g in groups.values()
                },
                summary=result,
            )
        )
        return result
