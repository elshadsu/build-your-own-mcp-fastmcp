"""Two callers over HTTP: scans belong to their owner, and a read-only caller cannot write.

The app is the one `--http` serves (same path, stateless mode, Origin and bearer checks), reached
in-process with FastMCP's `asgi_server`. The stdio caller `local` is the in-process `Client(server)`
on the very same server, so one scan store serves all of them.
"""
from __future__ import annotations

import json

import pytest
import pytest_asyncio
from fastmcp import Client
from fastmcp.utilities.tests import asgi_server
from mcp import MCPError

from logtriage.app import build_server
from logtriage.auth import parse_tokens
from logtriage.http import app_options

TOKENS = "alice-1=alice,alice-2=alice,bob-1=bob,viewer-1=viewer:read-only"
E13 = "save_finding is not available to this caller."
E6 = 'scan "{}" is unknown or has expired. Call summarize_logs again for a new scan_id.'
FINDING = {
    "title": "Charges failed", "severity": "low", "summary": "A finding.",
    "evidence": [{"file": "app.log", "line": 1, "note": "start"}],
}


@pytest.fixture
def mcp_server(log_root, reports_dir):
    """The server with the one scan store that its stdio caller and its HTTP callers share."""
    return build_server(log_root, reports_dir.resolve())


@pytest_asyncio.fixture
async def http(mcp_server):
    async with asgi_server(mcp_server, **app_options(parse_tokens(TOKENS))) as running:
        yield running


def as_caller(http, token: str) -> Client:
    return http.client(headers={"Authorization": f"Bearer {token}"})


async def scan(client, **args) -> dict:
    result = await client.call_tool("summarize_logs", {"path": "app.log", "min_level": "error", **args})
    return result.structured_content


async def error_text(client, tool: str, args: dict) -> str:
    result = await client.call_tool(tool, args, raise_on_error=False)
    assert result.is_error and result.structured_content is None
    return " ".join(block.text for block in result.content)


async def test_a_scan_works_with_another_token_of_its_owner(http):
    async with as_caller(http, "alice-1") as first, as_caller(http, "alice-2") as second:
        made = await scan(first)
        args = {"scan_id": made["scan_id"], "group_id": made["groups"][0]["group_id"]}
        assert (await second.call_tool("group_lines", args)).structured_content["total"] == 3
        assert (await second.call_tool("timeline", {"scan_id": made["scan_id"]})).structured_content["total"] == 6
        document = json.loads((await second.read_resource(f"triage://scans/{made['scan_id']}"))[0].text)
        assert document["scan_id"] == made["scan_id"]


async def test_another_caller_gets_e6_from_every_tool_and_not_found_from_the_resource(http):
    async with as_caller(http, "alice-1") as alice, as_caller(http, "bob-1") as bob:
        made = await scan(alice)
        group = made["groups"][0]["group_id"]
        assert await error_text(bob, "group_lines", {"scan_id": made["scan_id"], "group_id": group}) == E6.format(made["scan_id"])
        assert await error_text(bob, "timeline", {"scan_id": made["scan_id"]}) == E6.format(made["scan_id"])
        with pytest.raises(MCPError) as caught:
            await bob.read_resource(f"triage://scans/{made['scan_id']}")
        assert caught.value.error.code == -32602


async def test_the_stdio_caller_and_an_http_caller_do_not_share_scans(http, mcp_server):
    async with Client(mcp_server) as local, as_caller(http, "alice-1") as alice:
        made = await scan(local)
        assert await error_text(alice, "timeline", {"scan_id": made["scan_id"]}) == E6.format(made["scan_id"])
        assert (await local.call_tool("timeline", {"scan_id": made["scan_id"]})).structured_content["total"] == 6


async def test_each_caller_holds_its_own_twenty_scans(http):
    async with as_caller(http, "alice-1") as alice, as_caller(http, "bob-1") as bob:
        kept = (await scan(alice))["scan_id"]
        first = (await scan(bob))["scan_id"]
        for _ in range(20):
            await scan(bob)
        assert await error_text(bob, "timeline", {"scan_id": first}) == E6.format(first)  # bob's 21st dropped his first
        assert (await alice.call_tool("timeline", {"scan_id": kept})).structured_content["total"] == 6


async def test_a_writer_sees_save_finding_and_a_read_only_caller_does_not(http):
    async with as_caller(http, "alice-1") as alice, as_caller(http, "viewer-1") as viewer:
        writer_tools = {tool.name for tool in await alice.list_tools()}
        viewer_tools = {tool.name for tool in await viewer.list_tools()}
    assert "save_finding" in writer_tools
    assert viewer_tools == writer_tools - {"save_finding"}


async def test_a_read_only_caller_gets_e13_and_nothing_is_written(http, reports_dir):
    async with as_caller(http, "viewer-1") as viewer:
        assert await error_text(viewer, "save_finding", FINDING) == E13
    assert not reports_dir.exists() or list(reports_dir.iterdir()) == []


async def test_a_read_only_caller_still_scans_for_itself_and_reads_resources(http):
    async with as_caller(http, "viewer-1") as viewer, as_caller(http, "alice-1") as alice:
        made = await scan(viewer)
        args = {"scan_id": made["scan_id"], "group_id": made["groups"][0]["group_id"]}
        assert (await viewer.call_tool("group_lines", args)).structured_content["total"] == 3
        assert await error_text(alice, "group_lines", args) == E6.format(made["scan_id"])
        assert json.loads((await viewer.read_resource("triage://reports"))[0].text) == {"count": 0, "reports": []}
        assert (await viewer.read_resource("triage://formats"))


async def test_a_writer_saves_a_finding_that_every_caller_can_list(http):
    async with as_caller(http, "alice-1") as alice, as_caller(http, "viewer-1") as viewer:
        saved = (await alice.call_tool("save_finding", FINDING)).structured_content
        listed = json.loads((await viewer.read_resource("triage://reports"))[0].text)
    assert [report["name"] for report in listed["reports"]] == [saved["name"]]


async def test_read_only_wins_over_the_tokens_and_the_call_is_not_e13(log_root, reports_dir):
    server = build_server(log_root, reports_dir.resolve(), read_only=True)
    async with asgi_server(server, **app_options(parse_tokens(TOKENS))) as running:
        async with as_caller(running, "alice-1") as alice:
            assert "save_finding" not in {tool.name for tool in await alice.list_tools()}
            result = await alice.call_tool("save_finding", FINDING, raise_on_error=False)
            assert result.is_error and E13 not in [getattr(block, "text", "") for block in result.content]
    assert not reports_dir.exists() or list(reports_dir.iterdir()) == []


@pytest.mark.parametrize("headers, status", [
    ({}, 401),
    ({"Authorization": "Bearer nope"}, 401),
    ({"Authorization": "Bearer alice-1", "Origin": "https://evil.test"}, 403),
    ({"Origin": "https://evil.test"}, 403),
    ({"Authorization": "Bearer alice-1", "Origin": "http://localhost:6274"}, 200),
])
async def test_the_origin_is_checked_before_the_token_over_http(http, headers, status):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    async with http.http_client() as raw:
        reply = await raw.post(http.url, json=body, headers={
            "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25", **headers,
        })
    assert reply.status_code == status
    if status == 401:
        assert reply.headers["www-authenticate"].split()[0] == "Bearer"
