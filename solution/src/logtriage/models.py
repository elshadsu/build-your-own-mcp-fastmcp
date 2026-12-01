"""Output models of the tools."""

from __future__ import annotations

from pydantic import BaseModel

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
