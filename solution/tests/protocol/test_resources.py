"""Every resource and template, read through FastMCP's in-process client."""
from __future__ import annotations

import json

import pytest
from mcp import MCPError

NOT_FOUND = -32602
FORMAT_NAMES = ["app", "nginx-access", "nginx-error", "php-fpm", "postgres", "redis", "syslog", "pytest", "gotest"]


def document(contents) -> dict:
    assert len(contents) == 1
    return json.loads(contents[0].text)


async def test_the_two_documents_and_two_templates_are_listed(client):
    resources = {str(r.uri): r for r in await client.list_resources()}
    assert set(resources) == {"triage://formats", "triage://reports"}
    assert {r.mime_type for r in resources.values()} == {"application/json"}
    templates = {t.uri_template: t for t in await client.list_resource_templates()}
    assert {k: v.mime_type for k, v in templates.items()} == {
        "triage://reports/{name}": "text/markdown",
        "triage://scans/{scan_id}": "application/json",
    }


async def test_the_formats_document_lists_the_nine_formats_in_order(client):
    contents = await client.read_resource("triage://formats")
    formats = document(contents)["formats"]
    assert [f["name"] for f in formats] == FORMAT_NAMES
    by_name = {f["name"]: f for f in formats}
    assert by_name["syslog"]["levels"] == ["unknown"]
    assert by_name["nginx-access"]["levels"] == ["error", "warning", "info", "unknown"]
    assert by_name["pytest"]["timestamp"] == "run header"
    assert by_name["redis"]["example"].startswith("1:M 15 Jan 2026")  # the second sample line


async def test_the_reports_document_is_empty_before_any_save(client):
    assert document(await client.read_resource("triage://reports")) == {"count": 0, "reports": []}


async def test_a_saved_finding_is_listed_and_readable(client, reports_dir):
    args = {"severity": "low", "summary": "A note.", "evidence": [{"file": "app.log", "line": 1, "note": "start"}]}
    zeta = (await client.call_tool("save_finding", {"title": "Zeta cache misses", **args})).structured_content
    alpha = (await client.call_tool("save_finding", {"title": "Alpha queue backlog", **args})).structured_content
    listed = document(await client.read_resource("triage://reports"))
    assert listed == {"count": 2, "reports": [
        {"name": "alpha-queue-backlog", "title": "Alpha queue backlog", "severity": "low", "created": alpha["created"]},
        {"name": "zeta-cache-misses", "title": "Zeta cache misses", "severity": "low", "created": zeta["created"]},
    ]}
    contents = await client.read_resource("triage://reports/zeta-cache-misses")
    assert contents[0].mime_type == "text/markdown"
    assert contents[0].text == (reports_dir / "zeta-cache-misses.md").read_bytes().decode("utf-8")


async def test_a_scan_is_readable_as_the_summarize_logs_result(client):
    scan = (await client.call_tool("summarize_logs", {"path": "app.log", "min_level": "any"})).structured_content
    contents = await client.read_resource(f"triage://scans/{scan['scan_id']}")
    assert contents[0].mime_type == "application/json"
    assert document(contents) == scan


@pytest.mark.parametrize("uri", [
    "triage://scans/s_0123456789abcdef",
    "triage://reports/missing-finding",
    "triage://reports/a.b",
    "triage://nothing/here",
], ids=["unknown-scan", "unknown-report", "embedded-dot", "no-template"])
async def test_what_is_not_there_is_the_not_found_error_with_the_uri(client, uri):
    with pytest.raises(MCPError) as caught:
        await client.read_resource(uri)
    assert caught.value.error.code == NOT_FOUND
    assert uri in caught.value.error.message or (caught.value.error.data or {}).get("uri") == uri
