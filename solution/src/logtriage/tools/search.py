"""The search_logs tool."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from logtriage.errors import e5_bad_pattern
from logtriage.logs.formats import format_time
from logtriage.logs.reader import FileTooLarge, UnreadableFile, list_files, read_lines, resolve_path, skip_reason
from logtriage.models import Match, MinLevel, SearchLogsResult
from logtriage.tools.summary import TEXT_LIMIT, in_window, level_passes, parse_window


def register(server: FastMCP, root: Path) -> None:
    @server.tool(
        name="search_logs",
        title="Search logs",
        description=(
            "Find the log lines under a path that match a regular expression, searched anywhere in "
            "the raw line. Filter by time window and min_level. Matches come in file and line "
            "order, paged with limit and offset."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    def search_logs(
        pattern: Annotated[str, Field(min_length=1, max_length=200)],
        path: Annotated[str, Field(max_length=500)] = ".",
        since: Annotated[str | None, Field(max_length=40)] = None,
        until: Annotated[str | None, Field(max_length=40)] = None,
        min_level: MinLevel = "any",
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> SearchLogsResult:
        start, end = parse_window(since, until)
        try:
            regex = re.compile(pattern, re.ASCII)
        except re.error as exc:
            raise ToolError(e5_bad_pattern("pattern")) from None
        _, normalized = resolve_path(root, path)
        files = list_files(root, path)

        matches: list[Match] = []
        total = 0
        for log in files:
            fmt, reason = skip_reason(log)
            if reason is not None:
                continue
            # A file's matches count only once the whole file has been read, so a file that fails
            # halfway adds nothing, and each file is read only once.
            found: list[Match] = []
            count = 0
            try:
                for line in read_lines(log.location, fmt):
                    if not in_window(line.time, start, end):
                        continue
                    if not level_passes(line.level, min_level):
                        continue
                    if not regex.search(line.text):
                        continue
                    if offset <= total + count < offset + limit:
                        found.append(
                            Match(
                                file=log.path,
                                line=line.number,
                                time=format_time(line.time) if line.time else None,
                                level=line.level,
                                text=line.text[:TEXT_LIMIT],
                            )
                        )
                    count += 1
            except (FileTooLarge, UnreadableFile):
                continue
            matches.extend(found)
            total += count

        shown = len(matches)
        note = ""
        if offset + shown < total:
            note = f"Showing {shown} of {total} matches. Pass offset={offset + shown} for more."
        return SearchLogsResult(
            path=normalized, pattern=pattern, matches=matches, total=total, shown=shown, note=note
        )
