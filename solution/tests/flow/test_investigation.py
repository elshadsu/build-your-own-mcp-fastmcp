"""Whole investigations: scan, group, read around a line, save, and scan again."""
from __future__ import annotations

import json


async def call(client, tool, args=None):
    return (await client.call_tool(tool, args or {})).structured_content


async def test_scan_then_group_lines_then_read_lines_around_one_line(client):
    scan = await call(client, "summarize_logs", {"path": "app.log", "min_level": "error"})
    top = scan["groups"][0]
    assert top["count"] == 3

    lines = await call(client, "group_lines", {"scan_id": scan["scan_id"], "group_id": top["group_id"]})
    assert lines["total"] == top["count"] and lines["pattern"] == top["pattern"]
    assert {line["file"] for line in lines["lines"]} == {"app.log"}
    # The first line of the group is the scan's example line.
    assert (lines["lines"][0]["file"], lines["lines"][0]["line"]) == (top["example"]["file"], top["example"]["line"])

    chosen = lines["lines"][1]
    around = await call(client, "read_lines", {"path": chosen["file"], "line": chosen["line"], "before": 2, "after": 2})
    by_number = {line["line"]: line["text"] for line in around["lines"]}
    assert by_number[chosen["line"]] == chosen["text"]
    assert around["start"] <= chosen["line"] <= around["end"]


async def test_the_same_scan_twice_gives_the_same_counts_and_different_ids(client):
    args = {"path": ".", "min_level": "any"}
    first = await call(client, "summarize_logs", args)
    second = await call(client, "summarize_logs", args)
    assert first["scan_id"] != second["scan_id"]
    same = ("files_scanned", "lines_scanned", "lines_in_window", "by_level", "total_groups", "first_seen", "last_seen")
    assert {key: first[key] for key in same} == {key: second[key] for key in same}
    assert [(g["group_id"], g["count"]) for g in first["groups"]] == [(g["group_id"], g["count"]) for g in second["groups"]]


async def test_a_scan_keeps_its_groups_when_the_files_change_afterwards(client, log_root):
    scan = await call(client, "summarize_logs", {"path": "app.log", "min_level": "error"})
    group_id = scan["groups"][0]["group_id"]
    before = await call(client, "group_lines", {"scan_id": scan["scan_id"], "group_id": group_id})
    (log_root / "extra.log").write_text("2026-01-15T12:00:00.000Z ERROR billing charge failed order=A-9\n", encoding="utf-8")
    after = await call(client, "group_lines", {"scan_id": scan["scan_id"], "group_id": group_id})
    assert after == before


async def test_a_search_hit_leads_to_the_scan_group_that_holds_it(client):
    hit = (await call(client, "search_logs", {"path": "db", "pattern": "deadlock"}))["matches"][0]
    scan = await call(client, "summarize_logs", {"path": "db", "min_level": "error"})
    group = next(g for g in scan["groups"] if g["example"]["line"] == hit["line"])
    lines = await call(client, "group_lines", {"scan_id": scan["scan_id"], "group_id": group["group_id"]})
    assert [line["text"] for line in lines["lines"]] == [hit["text"]]


async def test_an_investigation_ends_in_a_saved_finding_listed_with_the_resources(client):
    scan = await call(client, "summarize_logs", {"path": "app.log", "min_level": "error"})
    group = scan["groups"][0]
    first = (await call(client, "group_lines", {"scan_id": scan["scan_id"], "group_id": group["group_id"]}))["lines"][0]
    saved = await call(client, "save_finding", {
        "title": "Charge failures", "severity": "medium", "summary": f"{group['count']} charges failed.",
        "evidence": [{"file": first["file"], "line": first["line"], "note": "first failure of the group"}],
    })
    listed = json.loads((await client.read_resource("triage://reports"))[0].text)
    assert [r["name"] for r in listed["reports"]] == [saved["name"]]
    text = (await client.read_resource(f"triage://reports/{saved['name']}"))[0].text
    assert f"- `app.log` line {first['line']}: first failure of the group\n" in text
