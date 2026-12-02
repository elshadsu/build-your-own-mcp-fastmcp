"""The timeline tool, called through FastMCP's in-process client on the fixture log root.

app.log holds six lines from 10:00 to 10:05 on 2026-01-15, three of them "charge failed" at 10:01,
10:03 and 10:04. worker.log holds 60 lines "job N done" at 11:00:00 to 11:00:59.
"""
from __future__ import annotations

import pytest

from logtriage.app import instructions_for

DAY = "2026-01-15"


async def scan(client, path="app.log", **args) -> str:
    result = await client.call_tool("summarize_logs", {"path": path, "min_level": "any", **args})
    return result.structured_content["scan_id"]


async def timeline(client, scan_id, **args) -> dict:
    return (await client.call_tool("timeline", {"scan_id": scan_id, **args})).structured_content


async def refusal(client, scan_id, **args) -> str:
    result = await client.call_tool("timeline", {"scan_id": scan_id, **args}, raise_on_error=False)
    assert result.is_error and result.structured_content is None
    return " ".join(block.text for block in result.content)


def test_the_server_is_version_0_4_0_and_its_instructions_hold_the_timeline_sentence_and_then_the_prompt_sentence(server):
    assert server.version == "0.4.0"
    text = server.instructions
    assert text.endswith(
        "Use timeline with a scan_id to see how often a pattern occurs over time, and how a number "
        "in those lines moves. For a guided investigation, use the triage prompt."
    )
    assert text == instructions_for(900) and len(text) <= 1000


async def test_timeline_is_listed_as_a_read_only_tool(client):
    tool = {t.name: t for t in await client.list_tools()}["timeline"]
    assert tool.title == "Timeline of matching lines" or tool.annotations.title == "Timeline of matching lines"
    assert tool.annotations.read_only_hint is True and tool.annotations.open_world_hint is False
    assert 40 <= len(tool.description) <= 400


async def test_matching_lines_are_counted_in_buckets_with_the_empty_ones_between(client):
    out = await timeline(client, await scan(client), pattern="charge failed", bucket_minutes=1)
    assert (out["start"], out["end"], out["total"]) == (f"{DAY}T10:01:00Z", f"{DAY}T10:05:00Z", 3)
    assert [(b["start"][-9:-1], b["count"]) for b in out["buckets"]] == [("10:01:00", 1), ("10:02:00", 0), ("10:03:00", 1), ("10:04:00", 1)]
    assert out["total"] == sum(b["count"] for b in out["buckets"])
    assert (out["pattern"], out["value_pattern"], out["bucket_minutes"]) == ("charge failed", None, 1)


async def test_the_window_of_the_scan_sets_the_first_and_last_bucket(client):
    scan_id = await scan(client, since=f"{DAY}T10:02", until=f"{DAY}T10:05")
    out = await timeline(client, scan_id, pattern="charge", bucket_minutes=1)
    assert (out["start"], out["end"], out["total"]) == (f"{DAY}T10:02:00Z", f"{DAY}T10:05:00Z", 2)
    assert [b["count"] for b in out["buckets"]] == [0, 1, 1]  # the empty 10:02 bucket is kept
    every = await timeline(client, scan_id, bucket_minutes=1)
    assert [b["count"] for b in every["buckets"]] == [1, 1, 1]  # no pattern: every line in the window


async def test_the_grid_is_anchored_at_midnight_and_not_at_the_first_line(client):
    out = await timeline(client, await scan(client), bucket_minutes=90)
    assert out["start"] == f"{DAY}T09:00:00Z" and out["end"] == f"{DAY}T10:30:00Z"  # 00:00 + 6 x 90 minutes
    assert [b["count"] for b in out["buckets"]] == [6]
    day = await timeline(client, await scan(client), bucket_minutes=1440)
    assert (day["start"], day["end"]) == (f"{DAY}T00:00:00Z", "2026-01-16T00:00:00Z")


async def test_values_give_min_median_and_max_of_the_captured_number(client):
    out = await timeline(client, await scan(client, "worker.log"), value_pattern=r"job (\d+) done")
    (bucket,) = out["buckets"]
    assert (bucket["count"], bucket["value_count"]) == (60, 60)
    assert (bucket["min"], bucket["median"], bucket["max"]) == (0, 29.5, 59)


async def test_a_line_without_a_number_still_counts_but_has_no_value(client):
    out = await timeline(client, await scan(client, "worker.log"), value_pattern=r"worker (\w+) ")
    (bucket,) = out["buckets"]
    assert (bucket["count"], bucket["value_count"]) == (60, 0)
    assert (bucket["min"], bucket["median"], bucket["max"]) == (None, None, None)


async def test_no_matching_line_and_no_since_leaves_start_and_end_null(client):
    out = await timeline(client, await scan(client), pattern="nothing like this")
    assert (out["start"], out["end"], out["total"], out["buckets"]) == (None, None, 0, [])


async def test_a_since_without_matches_has_a_start_but_no_end(client):
    out = await timeline(client, await scan(client, since=f"{DAY}T10:02"), pattern="nothing like this", bucket_minutes=60)
    assert (out["start"], out["end"], out["buckets"]) == (f"{DAY}T10:00:00Z", None, [])


async def test_timeline_ignores_the_min_level_of_the_scan(client):
    out = await timeline(client, await scan(client, min_level="error"), bucket_minutes=60)
    assert out["total"] == 6  # six lines, though the scan kept only its error groups


async def test_timeline_reads_the_files_again(client, log_root):
    scan_id = await scan(client)
    (log_root / "app.log").open("a", encoding="utf-8", newline="\n").write("2026-01-15T10:30:00.000Z INFO billing late line\n")
    assert (await timeline(client, scan_id))["total"] == 7


async def test_a_line_without_a_time_never_counts(client, log_root):
    (log_root / "gotest.log").write_text("=== run yesterday ===\n=== RUN   TestX\n", encoding="utf-8")
    out = await timeline(client, await scan(client, "gotest.log"))
    assert (out["total"], out["start"], out["end"], out["buckets"]) == (0, None, None, [])


@pytest.mark.parametrize("args, text", [
    ({"scan_id": "s_0123456789abcdef"}, 'scan "s_0123456789abcdef" is unknown or has expired. Call summarize_logs again for a new scan_id.'),
    ({"pattern": "quota("}, "pattern is not a valid regular expression. Escape special characters such as ( [ . * with a backslash, or search for a plain word."),
    ({"value_pattern": "size=("}, "value_pattern is not a valid regular expression. Escape special characters such as ( [ . * with a backslash, or search for a plain word."),
    ({"value_pattern": "size="}, 'value_pattern must contain exactly one capture group, for example "size=(\\d+)".'),
    ({"value_pattern": "(a)(b)"}, 'value_pattern must contain exactly one capture group, for example "size=(\\d+)".'),
    ({"value_pattern": "(?:a)"}, 'value_pattern must contain exactly one capture group, for example "size=(\\d+)".'),
    # E5 for the pattern comes before E5 for the value pattern, and both before E11.
    ({"pattern": "(", "value_pattern": "(a)(b)"}, "pattern is not a valid regular expression. Escape special characters such as ( [ . * with a backslash, or search for a plain word."),
    ({"value_pattern": "((", "pattern": "x"}, "value_pattern is not a valid regular expression. Escape special characters such as ( [ . * with a backslash, or search for a plain word."),
], ids=["unknown-scan", "bad-pattern", "bad-value-pattern", "no-group", "two-groups", "non-capturing", "e5-before-e11", "value-e5-before-e11"])
async def test_a_refusal_is_a_tool_error_with_the_contract_text(client, args, text):
    args = {"scan_id": await scan(client), **args}
    assert await refusal(client, **args) == text


async def test_a_window_that_needs_more_than_500_buckets_is_refused_before_reading(client, log_root):
    scan_id = await scan(client, since="2026-01-01", until=DAY)
    (log_root / "app.log").unlink()  # nothing can be read: E12 must come first
    text = await refusal(client, scan_id, bucket_minutes=1)
    assert text == "the window needs 20160 buckets and the limit is 500. Pass a larger bucket_minutes."


async def test_more_than_500_buckets_from_the_lines_are_refused_after_reading(client, log_root):
    (log_root / "wide.log").write_text(
        "2026-01-01T00:00:00.000Z INFO a start\n2026-01-15T00:00:00.000Z INFO a end\n", encoding="utf-8", newline="\n"
    )
    text = await refusal(client, await scan(client, "wide.log"), bucket_minutes=1)
    assert text == "the window needs 20161 buckets and the limit is 500. Pass a larger bucket_minutes."
    assert (await timeline(client, await scan(client, "wide.log"), bucket_minutes=60 * 24))["total"] == 2
