"""Output models of the tools."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from typing import Annotated, Literal

from pydantic import Field

from logtriage.logs.formats import FormatName

Level = Literal["unknown", "debug", "info", "warning", "error", "critical"]
MinLevel = Literal["any", "debug", "info", "warning", "error", "critical"]


class LogFileInfo(BaseModel):
    path: str
    size_bytes: int
    compressed: bool
    format: FormatName


class ListLogsResult(BaseModel):
    path: str
    files: list[LogFileInfo]
    total: int
    shown: int
    note: str


class Evidence(BaseModel):
    """One piece of evidence for a finding: a file and line in the logs, and what it shows."""

    model_config = ConfigDict(extra="forbid")

    file: Annotated[str, Field(max_length=500)]
    line: Annotated[int, Field(ge=1)]
    note: Annotated[str, Field(min_length=1, max_length=300)]


class SaveFindingResult(BaseModel):
    name: str
    path: str
    created: str


class Match(BaseModel):
    file: str
    line: int
    time: str | None
    level: Level
    text: str


class SearchLogsResult(BaseModel):
    path: str
    pattern: str
    matches: list[Match]
    total: int
    shown: int
    note: str


class Skipped(BaseModel):
    path: str
    reason: str


class ByLevel(BaseModel):
    critical: int = 0
    error: int = 0
    warning: int = 0
    info: int = 0
    debug: int = 0
    unknown: int = 0


class Example(BaseModel):
    file: str
    line: int
    text: str


class Group(BaseModel):
    group_id: str
    format: FormatName
    level: Level
    pattern: str
    count: int
    first_seen: str | None
    last_seen: str | None
    file_count: int
    files: list[str]
    example: Example


class SummarizeLogsResult(BaseModel):
    scan_id: str
    expires_at: str
    path: str
    since: str | None
    until: str | None
    min_level: MinLevel
    files_scanned: int
    skipped: list[Skipped]
    lines_scanned: int
    lines_in_window: int
    first_seen: str | None
    last_seen: str | None
    by_level: ByLevel
    groups: list[Group]
    total_groups: int
    shown: int
    note: str

class GroupLine(BaseModel):
    file: str
    line: int
    time: str | None
    text: str


class GroupLinesResult(BaseModel):
    scan_id: str
    group_id: str
    pattern: str
    lines: list[GroupLine]
    total: int
    shown: int
    note: str


class NumberedLine(BaseModel):
    line: int
    text: str


class ReadLinesResult(BaseModel):
    file: str
    start: int
    end: int
    total_lines: int
    lines: list[NumberedLine]


class TimelineBucket(BaseModel):
    start: str
    count: int
    value_count: int
    min: float | None
    median: float | None
    max: float | None


class TimelineResult(BaseModel):
    scan_id: str
    pattern: str | None
    value_pattern: str | None
    bucket_minutes: int
    start: str | None
    end: str | None
    total: int
    buckets: list[TimelineBucket]
