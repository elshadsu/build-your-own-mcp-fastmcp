"""Every tool, called through FastMCP's in-process client."""
from __future__ import annotations

import json

import pytest

TOOLS = {"list_logs", "summarize_logs", "search_logs", "group_lines", "read_lines", "timeline", "save_finding"}


async def test_the_server_lists_its_seven_tools_with_read_only_hints(client):
    tools = {tool.name: tool for tool in await client.list_tools()}
    assert set(tools) == TOOLS
    for name in TOOLS - {"save_finding"}:
        assert tools[name].annotations.read_only_hint is True
        assert tools[name].annotations.open_world_hint is False
    finding = tools["save_finding"].annotations
    assert (finding.read_only_hint, finding.destructive_hint, finding.idempotent_hint) == (False, False, False)


async def test_read_only_removes_only_save_finding(log_root, reports_dir):
    from fastmcp import Client

    from logtriage.app import build_server

    async with Client(build_server(log_root, reports_dir, read_only=True)) as read_only:
        assert {tool.name for tool in await read_only.list_tools()} == TOOLS - {"save_finding"}


async def test_list_logs_names_every_file_with_its_format(client):
    result = await client.call_tool("list_logs", {})
    out = result.structured_content
    assert out["path"] == "." and out["total"] == out["shown"] == 3 and out["note"] == ""
    formats = {f["path"]: f["format"] for f in out["files"]}
    assert formats == {"app.log": "app", "db/postgres.log": "postgres", "worker.log": "app"}
    assert json.loads(result.content[0].text) == out  # the text block holds the same object


async def test_summarize_logs_counts_levels_and_groups(client):
    out = (await client.call_tool("summarize_logs", {"path": "app.log", "min_level": "any"})).structured_content
    assert out["files_scanned"] == 1 and out["lines_scanned"] == out["lines_in_window"] == 6
    assert out["by_level"] == {"critical": 0, "error": 3, "warning": 1, "info": 2, "debug": 0, "unknown": 0}
    assert out["groups"][0]["count"] == 3 and out["groups"][0]["level"] == "error"
    assert out["first_seen"] == "2026-01-15T10:00:00Z" and out["last_seen"] == "2026-01-15T10:05:00Z"
    assert out["scan_id"].startswith("s_") and len(out["scan_id"]) == 18 and out["expires_at"].endswith("Z")


async def test_search_logs_pages_a_total_larger_than_its_page(client):
    out = (await client.call_tool("search_logs", {"path": "worker.log", "pattern": "job", "limit": 5})).structured_content
    assert (out["total"], out["shown"]) == (60, 5)
    assert out["note"] == "Showing 5 of 60 matches. Pass offset=5 for more."
    assert [m["line"] for m in out["matches"]] == [1, 2, 3, 4, 5]
    last = (await client.call_tool("search_logs", {"path": "worker.log", "pattern": "job", "limit": 5, "offset": 55})).structured_content
    assert (last["total"], last["shown"], last["note"]) == (60, 5, "")
    assert [m["line"] for m in last["matches"]] == [56, 57, 58, 59, 60]


async def test_search_logs_filters_by_level_and_window(client):
    out = (await client.call_tool("search_logs", {
        "path": "app.log", "pattern": "charge", "min_level": "error",
        "since": "2026-01-15T10:02", "until": "2026-01-15T10:04",
    })).structured_content
    assert [m["line"] for m in out["matches"]] == [4]


async def test_group_lines_reads_a_group_from_a_scan(client):
    scan = (await client.call_tool("summarize_logs", {"path": "app.log", "min_level": "error"})).structured_content
    group = scan["groups"][0]
    out = (await client.call_tool("group_lines", {"scan_id": scan["scan_id"], "group_id": group["group_id"]})).structured_content
    assert (out["total"], out["shown"], out["note"]) == (3, 3, "")
    assert [line["line"] for line in out["lines"]] == [2, 4, 5]
    assert out["lines"][0]["time"] == "2026-01-15T10:01:00Z" and "A-1001" in out["lines"][0]["text"]


async def test_read_lines_returns_the_window_around_a_line(client):
    out = (await client.call_tool("read_lines", {"path": "app.log", "line": 3, "before": 1, "after": 1})).structured_content
    assert (out["file"], out["start"], out["end"], out["total_lines"]) == ("app.log", 2, 4, 6)
    assert [line["line"] for line in out["lines"]] == [2, 3, 4]


async def test_read_lines_clips_the_window_to_the_file(client):
    out = (await client.call_tool("read_lines", {"path": "app.log", "line": 6, "before": 50, "after": 200})).structured_content
    assert (out["start"], out["end"]) == (1, 6)


async def test_save_finding_writes_the_file_and_refuses_a_second_save(client, reports_dir):
    args = {
        "title": "Charges failed", "severity": "high", "summary": "Three charges failed.",
        "evidence": [{"file": "app.log", "line": 2, "note": "first failure"}],
    }
    out = (await client.call_tool("save_finding", args)).structured_content
    assert (out["name"], out["path"]) == ("charges-failed", "charges-failed.md")
    text = (reports_dir / "charges-failed.md").read_bytes().decode("utf-8")
    assert text.startswith("# Charges failed\n\n- Severity: high\n- Saved: ") and text.endswith("- `app.log` line 2: first failure\n")
    again = await client.call_tool("save_finding", {**args, "severity": "low"}, raise_on_error=False)
    assert again.is_error and again.content[0].text == 'a finding named "charges-failed" already exists. Choose a different title.'
    assert (reports_dir / "charges-failed.md").read_bytes().decode("utf-8") == text


@pytest.mark.parametrize("tool, args, text", [
    ("list_logs", {"path": "../"}, 'path "../" is outside the log root. Pass a path relative to the log root; list_logs with path "." shows what is there.'),
    ("list_logs", {"path": "nope"}, 'path "nope" does not exist under the log root. Call list_logs to see what is there.'),
    ("summarize_logs", {"since": "yesterday"}, "since must be a date like 2026-01-31 or a time like 2026-01-31T14:00:00Z."),
    ("summarize_logs", {"since": "2026-01-02", "until": "2026-01-01"}, "until must be later than since."),
    ("search_logs", {"pattern": "quota("}, "pattern is not a valid regular expression. Escape special characters such as ( [ . * with a backslash, or search for a plain word."),
    ("group_lines", {"scan_id": "s_0123456789abcdef", "group_id": "0123456789ab"}, 'scan "s_0123456789abcdef" is unknown or has expired. Call summarize_logs again for a new scan_id.'),
    ("read_lines", {"path": "db", "line": 1}, '"db" is a folder. This needs one file; call list_logs to pick one.'),
    ("read_lines", {"path": "app.log", "line": 7}, 'line 7 is past the end of "app.log", which has 6 lines.'),
], ids=["outside", "missing", "bad-since", "until-before-since", "bad-pattern", "unknown-scan", "folder", "past-the-end"])
async def test_a_refusal_is_a_tool_error_with_the_contract_text(client, tool, args, text):
    result = await client.call_tool(tool, args, raise_on_error=False)
    assert result.is_error and result.structured_content is None
    assert " ".join(block.text for block in result.content) == text


async def test_a_group_the_scan_does_not_keep_is_refused(client):
    scan = (await client.call_tool("summarize_logs", {"path": "app.log"})).structured_content
    result = await client.call_tool("group_lines", {"scan_id": scan["scan_id"], "group_id": "0123456789ab"}, raise_on_error=False)
    assert result.is_error
    assert result.content[0].text == f'group "0123456789ab" is not in scan "{scan["scan_id"]}". Use a group_id from that scan\'s groups.'


async def test_arguments_out_of_bounds_are_refused_before_the_tool_runs(client):
    result = await client.call_tool("search_logs", {"pattern": "x", "limit": 201}, raise_on_error=False)
    assert result.is_error and result.structured_content is None
