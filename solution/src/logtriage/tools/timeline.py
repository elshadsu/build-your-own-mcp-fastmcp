"""The timeline tool: how often something happened over time, and how a number in those lines moved."""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from logtriage.errors import e5_bad_pattern, e6_unknown_scan, e11_value_pattern_groups, e12_too_many_buckets
from logtriage.logs.formats import format_time, parse_time_text
from logtriage.logs.reader import read_lines
from logtriage.models import TimelineBucket, TimelineResult
from logtriage.paths import reopen
from logtriage.auth import current_caller
from logtriage.scans import ScanStore

MAX_BUCKETS = 500
DAY = 86_400
_NUMBER = re.compile(r"[+-]?[0-9]+(\.[0-9]+)?")


def _compile(pattern: str, field: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern, re.ASCII)
    except re.error:
        raise ToolError(e5_bad_pattern(field)) from None


def _value_of(regex: re.Pattern[str], text: str) -> float | None:
    """The number in the first match's group, or None when the line has no usable value."""
    match = regex.search(text)
    if match is None:
        return None
    group = match.group(1)
    if group is None or _NUMBER.fullmatch(group) is None:
        return None
    try:
        value = float(group)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    mid = ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
    return round(mid, 3)


def _seconds(moment: datetime) -> int:
    return int(moment.astimezone(timezone.utc).timestamp())


def _stamp(seconds: int) -> str:
    return format_time(datetime.fromtimestamp(seconds, timezone.utc))


def _bucket_count(first: int, until: int, anchor: int, width: int) -> int:
    """The buckets from the one holding `first` while their start is before `until`."""
    last = -((anchor - until) // width) - 1  # ceil((until - anchor) / width) - 1
    return last - (first - anchor) // width + 1


def register(server: FastMCP, root: Path, store: ScanStore) -> None:
    @server.tool(
        name="timeline",
        title="Timeline of matching lines",
        description=(
            "Count the lines of an earlier scan that match a pattern, in time buckets, with the min, "
            "median and max of a number captured from those lines. Reads the scan's files again, "
            "inside the scan's window."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    def timeline(
        scan_id: Annotated[str, Field(pattern=r"^s_[0-9a-f]{16}$")],
        pattern: Annotated[str | None, Field(min_length=1, max_length=200)] = None,
        bucket_minutes: Annotated[int, Field(ge=1, le=1440)] = 60,
        value_pattern: Annotated[str | None, Field(min_length=1, max_length=200)] = None,
    ) -> TimelineResult:
        # Refusals, in order: E6, E5 for pattern, E5 for value_pattern, E11, E12.
        scan = store.get(current_caller(), scan_id)
        if scan is None:
            raise ToolError(e6_unknown_scan(scan_id))
        regex = _compile(pattern, "pattern") if pattern is not None else None
        value_regex = _compile(value_pattern, "value_pattern") if value_pattern is not None else None
        if value_regex is not None and value_regex.groups != 1:
            raise ToolError(e11_value_pattern_groups())

        width = bucket_minutes * 60
        since = parse_time_text(scan.request["since"]) if scan.request["since"] else None
        until = parse_time_text(scan.request["until"]) if scan.request["until"] else None
        since_s = _seconds(since) if since else None
        until_s = _seconds(until) if until else None

        anchor: int | None = None
        if since_s is not None:
            anchor = since_s - since_s % DAY
        if since_s is not None and until_s is not None:
            # With both ends the count is known before any file is read.
            needed = _bucket_count(since_s, until_s, anchor, width)
            if needed > MAX_BUCKETS:
                raise ToolError(e12_too_many_buckets(needed))

        counted: list[tuple[int, float | None]] = []
        for relative, fmt in zip(scan.files, scan.formats):
            for line in read_lines(reopen(root, relative), fmt):
                if line.time is None:
                    continue  # a line without a time never counts
                moment = _seconds(line.time)
                if since_s is not None and moment < since_s:
                    continue
                if until_s is not None and moment >= until_s:
                    continue
                if regex is not None and regex.search(line.text) is None:
                    continue
                value = _value_of(value_regex, line.text) if value_regex is not None else None
                counted.append((moment, value))

        first_s = min(moment for moment, _ in counted) if counted else None
        last_s = max(moment for moment, _ in counted) if counted else None
        if anchor is None and first_s is not None:
            anchor = first_s - first_s % DAY

        start_s: int | None = None
        end_s: int | None = None
        needed = 0
        if anchor is not None:
            first_bucket = since_s if since_s is not None else first_s
            start_s = anchor + (first_bucket - anchor) // width * width
            if until_s is not None:
                needed = _bucket_count(first_bucket, until_s, anchor, width)
            elif last_s is not None:
                needed = (last_s - anchor) // width - (first_bucket - anchor) // width + 1
            if needed:
                end_s = start_s + needed * width
        if needed > MAX_BUCKETS:
            raise ToolError(e12_too_many_buckets(needed))

        buckets: list[TimelineBucket] = []
        if start_s is not None and end_s is not None:
            counts = [0] * needed
            values: list[list[float]] = [[] for _ in range(needed)]
            for moment, value in counted:
                index = (moment - start_s) // width
                counts[index] += 1
                if value is not None:
                    values[index].append(value)
            for index in range(needed):
                found = values[index]
                buckets.append(
                    TimelineBucket(
                        start=_stamp(start_s + index * width),
                        count=counts[index],
                        value_count=len(found),
                        min=min(found) if found else None,
                        median=_median(found) if found else None,
                        max=max(found) if found else None,
                    )
                )
        return TimelineResult(
            scan_id=scan_id,
            pattern=pattern,
            value_pattern=value_pattern,
            bucket_minutes=bucket_minutes,
            start=_stamp(start_s) if start_s is not None else None,
            end=_stamp(end_s) if end_s is not None else None,
            total=len(counted),
            buckets=buckets,
        )
