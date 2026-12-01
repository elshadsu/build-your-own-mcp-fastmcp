"""The save_finding tool."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import Field

from logtriage.logs.formats import format_time
from logtriage.models import Evidence, SaveFindingResult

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


def register(server: FastMCP, reports: Path) -> None:
    @server.tool(
        name="save_finding",
        title="Save a finding",
        description=(
            "Save one finding as a markdown report under the reports folder: a title, a severity, "
            "a summary and evidence citing a file and line for each point. A finding with the same "
            "title overwrites the earlier report."
        ),
        annotations={
            "readOnlyHint": False,
            "destructiveHint": True,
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
        name = slug_of(title)
        created = format_time(datetime.now(timezone.utc))
        reports.mkdir(parents=True, exist_ok=True)
        target = reports / f"{name}.md"
        # Bytes, so the file holds "\n" line ends on every platform.
        target.write_bytes(render(title, severity, created, summary, evidence).encode("utf-8"))
        return SaveFindingResult(name=name, path=f"{name}.md", created=created)
