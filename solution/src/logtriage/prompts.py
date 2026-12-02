"""The triage prompt: a guided investigation of a symptom in the logs.

The text is for an agent that knows nothing about these logs, so it names no host, service, date,
address or message. It says how to investigate, with the tools of this server, and nothing about
what any log holds.
"""
from __future__ import annotations

from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field

NAME = "triage"

# The tools in the order the investigation uses them. The first mention of each name in the
# rendered text follows this order.
GUIDE = """\
You are investigating a symptom in log files. You know nothing about these logs yet, so find out \
what they hold before you assume anything, and let the logs, not a guess, give every conclusion.

1. Call list_logs on the place to look to see which files are there and what format each one has. \
All times in this server are UTC.
2. Call summarize_logs on the symptom's window, with min_level any, and note its scan_id. Then call \
summarize_logs again for a quiet window of the same length just before it, and compare the two: \
which message groups are new in the symptom's window, and which are far more frequent there? A \
group that is steady across days is background, not a cause.
3. Call group_lines with the scan_id and the group_id of a group that stands out, to read its \
lines without scanning again.
4. Call timeline with the same scan_id, with a pattern for that group and a value_pattern when the \
lines carry a number, to see when it began and whether the number moved.
5. Call search_logs for the same pattern in other files, to see which sources saw it and which did \
not.
6. Call read_lines around a key line for the lines before and after it. Before you trust an order \
of events that spans several files, check that those sources agree on time: compare their lines \
about one and the same event.
7. When you have a conclusion, record it with save_finding.

Rules for the answer:
- Cite a file and a line for every claim.
- Say what the logs don't show, and what you could not check.
- Separate what the lines say from what you infer from them.
"""


def render(symptom: str, path: str | None, since: str | None, until: str | None) -> str:
    """The prompt's text: every argument that was given, with its value as given, then the guide."""
    given = [f"Symptom: {symptom}"]
    if path:
        given.append(f"Path: {path}")
    else:
        given.append("Path: the whole log root")
    if since:
        given.append(f"Since: {since}")
    if until:
        given.append(f"Until: {until}")
    return "\n".join(given) + "\n\n" + GUIDE


def register(server: FastMCP) -> None:
    @server.prompt(
        name=NAME,
        title="Triage a symptom",
        description=(
            "A guided investigation of a symptom in the logs: what to look at first, how to compare "
            "the symptom's window with a quiet one, and how to report what was found."
        ),
    )
    def triage(
        symptom: Annotated[str, Field(description="What the user saw, in their words")],
        path: Annotated[str, Field(description="The file or folder to look in; the whole log root when empty")] = "",
        since: Annotated[str, Field(description="The start of the time to look at")] = "",
        until: Annotated[str, Field(description="The end of the time to look at")] = "",
    ) -> str:
        return render(symptom, path, since, until)
