"""The list_logs tool."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from logtriage.logs.reader import PathOutsideRoot, file_format, list_files, resolve_path
from logtriage.models import ListLogsResult, LogFileInfo


def register(server: FastMCP, root: Path) -> None:
    @server.tool(
        name="list_logs",
        title="List log files",
        description=(
            "List the log files under a path in the log root, with the size, compression and "
            "detected format of each file. A file path lists that one file. Results are paged."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    def list_logs(
        path: Annotated[str, Field(max_length=500)] = ".",
        limit: Annotated[int, Field(ge=1, le=500)] = 50,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> ListLogsResult:
        try:
            _, normalized = resolve_path(root, path)
            files = list_files(root, path)
        except (PathOutsideRoot, OSError, ValueError) as exc:
            raise ToolError(str(exc)) from exc
        total = len(files)
        page = files[offset : offset + limit]
        infos = [
            LogFileInfo(
                path=f.path,
                size_bytes=f.size_bytes,
                compressed=f.compressed,
                format=file_format(f.location),
            )
            for f in page
        ]
        shown = len(infos)
        note = ""
        if offset + shown < total:
            note = f"Showing {shown} of {total} files. Pass offset={offset + shown} for more."
        return ListLogsResult(path=normalized, files=infos, total=total, shown=shown, note=note)
