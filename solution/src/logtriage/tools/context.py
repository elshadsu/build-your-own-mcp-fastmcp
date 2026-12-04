"""The group_lines tool: a group's lines from a scan, read back from the files."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from logtriage.errors import (
    e6_unknown_scan,
    e7_unknown_group,
    e8_past_the_end,
    e10_is_a_folder,
)
from logtriage.logs.formats import format_time
from logtriage.logs.reader import iter_raw_lines, read_lines, resolve_path
from logtriage.paths import reopen
from logtriage.models import GroupLine, GroupLinesResult, NumberedLine, ReadLinesResult
from logtriage.auth import current_caller
from logtriage.scans import MAX_LINES_PER_GROUP, ScanStore

TEXT_LIMIT = 500


def register(server: FastMCP, root: Path, store: ScanStore) -> None:
    @server.tool(
        name="group_lines",
        title="Show a group's lines",
        description=(
            "Show the lines of one message group from an earlier summarize_logs scan, in scan order "
            "and paged, without scanning the files again. Pass the scan_id and a group_id from it."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    def group_lines(
        scan_id: Annotated[str, Field(pattern=r"^s_[0-9a-f]{16}$")],
        group_id: Annotated[str, Field(pattern=r"^[0-9a-f]{12}$")],
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> GroupLinesResult:
        scan = store.get(current_caller(), scan_id)
        if scan is None:
            raise ToolError(e6_unknown_scan(scan_id))
        group = scan.groups.get(group_id)
        if group is None:
            raise ToolError(e7_unknown_group(group_id, scan_id))

        kept = len(group.positions)
        page = group.positions[offset : offset + limit]
        wanted: dict[int, set[int]] = {}
        for file_index, number in page:
            wanted.setdefault(file_index, set()).add(number)

        found: dict[tuple[int, int], GroupLine] = {}
        for file_index, numbers in wanted.items():
            relative = scan.files[file_index]
            location = reopen(root, relative)
            remaining = set(numbers)
            with closing(read_lines(location, scan.formats[file_index])) as lines:
                for line in lines:
                    if line.number in remaining:
                        found[(file_index, line.number)] = GroupLine(
                            file=relative,
                            line=line.number,
                            time=format_time(line.time) if line.time else None,
                            text=line.text[:TEXT_LIMIT],
                        )
                        remaining.discard(line.number)
                        if not remaining:
                            break  # closing the reader here ends its read span

        lines = [found[p] for p in page if p in found]
        shown = len(lines)
        parts = []
        if offset + shown < kept:
            parts.append(f"Showing {shown} of {group.count} lines. Pass offset={offset + shown} for more.")
        if group.count > MAX_LINES_PER_GROUP:
            parts.append(f"Only the first {MAX_LINES_PER_GROUP} lines are kept.")
        return GroupLinesResult(
            scan_id=scan_id,
            group_id=group_id,
            pattern=group.pattern,
            lines=lines,
            total=group.count,
            shown=shown,
            note=" ".join(parts),
        )


def register_read_lines(server: FastMCP, root: Path) -> None:
    @server.tool(
        name="read_lines",
        title="Read lines around a line",
        description=(
            "Read the lines around one line of one file under the log root, with before and after "
            "counts, clipped to the file. Any file can be read; a folder is refused."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    def read_lines_around(
        path: Annotated[str, Field(max_length=500)],
        line: Annotated[int, Field(ge=1)],
        before: Annotated[int, Field(ge=0, le=50)] = 5,
        after: Annotated[int, Field(ge=0, le=200)] = 20,
    ) -> ReadLinesResult:
        location, normalized = resolve_path(root, path)
        if location.is_dir():
            raise ToolError(e10_is_a_folder(normalized))
        start = max(1, line - before)
        end = line + after
        window: list[NumberedLine] = []
        total = 0
        for total, text in enumerate(iter_raw_lines(location), 1):
            if start <= total <= end:
                window.append(NumberedLine(line=total, text=text[:TEXT_LIMIT]))
        if line > total:
            raise ToolError(e8_past_the_end(line, normalized, total))
        return ReadLinesResult(
            file=normalized,
            start=window[0].line,
            end=window[-1].line,
            total_lines=total,
            lines=window,
        )
