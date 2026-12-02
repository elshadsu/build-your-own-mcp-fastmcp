"""The save_finding tool."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from pydantic import Field

from logtriage.auth import current_principal
from logtriage.errors import e8_past_the_end, e9_finding_exists, e10_is_a_folder, e13_read_only_caller
from logtriage.logs.formats import format_time
from logtriage.logs.reader import count_lines
from logtriage.models import Evidence, SaveFindingResult
from logtriage.paths import screen

SLUG_LIMIT = 60
_NOT_SLUG = re.compile(r"[^a-z0-9]+", re.ASCII)
_UPPER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def slug_of(title: str) -> str:
    """The file name of a finding, by the six steps of CONTRACT.md."""
    slug = title.translate(_UPPER)  # only the ASCII letters are lowercased
    slug = _NOT_SLUG.sub("-", slug).strip("-")
    slug = slug[:SLUG_LIMIT].rstrip("-")
    return slug or "finding"


def render(title: str, severity: str, saved: str, summary: str, evidence: list[Evidence]) -> str:
    lines = [f"# {title}", "", f"- Severity: {severity}", f"- Saved: {saved}", "", summary, "", "## Evidence", ""]
    lines += [f"- `{item.file}` line {item.line}: {item.note}" for item in evidence]
    return "\n".join(lines) + "\n"


def check_evidence(root: Path, item: Evidence) -> None:
    """One evidence item: its file is screened like a path (E1, E2), is a file (E10), has the line (E8)."""
    location, normalized = screen(root, item.file)
    if location.is_dir():
        raise ToolError(e10_is_a_folder(normalized))
    total = count_lines(location)
    if item.line > total:
        raise ToolError(e8_past_the_end(item.line, normalized, total))


def is_read_only_caller() -> bool:
    """Whether the request comes from a read-only principal (never over stdio)."""
    principal = current_principal()
    return principal is not None and principal.read_only


class HideFromReadOnlyCallers(Middleware):
    """A read-only principal does not see save_finding in tools/list.

    Hiding the tool and refusing a call to it are separate: a call still reaches the tool and
    answers E13, which a hidden tool would not (it would be an unknown tool).
    """

    async def on_list_tools(self, context, call_next):
        tools = await call_next(context)
        if is_read_only_caller():
            return [tool for tool in tools if tool.name != "save_finding"]
        return tools


def register(server: FastMCP, root: Path, reports: Path) -> None:
    server.add_middleware(HideFromReadOnlyCallers())
    @server.tool(
        name="save_finding",
        title="Save a finding",
        description=(
            "Save one finding as a markdown file under the reports folder: a title, a severity, a "
            "summary and evidence citing a file and line for each point. A title whose file name "
            "already exists is refused, and the existing finding is left unchanged."
        ),
        annotations={
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    )
    def save_finding(
        title: Annotated[str, Field(min_length=3, max_length=120)],
        severity: Literal["low", "medium", "high", "critical"],
        summary: Annotated[str, Field(min_length=1, max_length=4000)],
        evidence: Annotated[list[Evidence], Field(min_length=1, max_length=20)],
    ) -> SaveFindingResult:
        if is_read_only_caller():
            raise ToolError(e13_read_only_caller())
        name = slug_of(title)
        target = reports / f"{name}.md"
        # 1. The name comes first, then each evidence item in the order given; nothing is written
        #    until all of them pass.
        if target.exists() or target.is_symlink():
            raise ToolError(e9_finding_exists(name))
        for item in evidence:
            check_evidence(root, item)
        created = format_time(datetime.now(timezone.utc))
        reports.mkdir(parents=True, exist_ok=True)
        # Bytes, so the file holds "\n" line ends on every platform. "x" creates the file only
        # when it is not there, so a finding saved meanwhile is not overwritten.
        try:
            with open(target, "xb") as handle:
                handle.write(render(title, severity, created, summary, evidence).encode("utf-8"))
        except FileExistsError:
            raise ToolError(e9_finding_exists(name)) from None
        return SaveFindingResult(name=name, path=f"{name}.md", created=created)