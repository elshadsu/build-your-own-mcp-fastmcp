"""Request spans: one SERVER span per request, named, classified and parented by CONTRACT.md.

The spans go to an in-memory exporter. OpenTelemetry takes one global tracer provider per process,
so it is installed once; each test only switches the server's telemetry on for its own run. The
in-process client is the MCP SDK's, which opens a CLIENT span of its own and puts it into `_meta`;
the tests silence that span, so the client sends exactly the `_meta` a test gives it, as a client
without tracing does.
"""
from __future__ import annotations

import asyncio
import logging

import mcp.shared._otel
import pytest
import pytest_asyncio
from fastmcp.utilities.tests import asgi_server
from mcp import MCPError
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from logtriage import telemetry
from logtriage.auth import parse_tokens
from logtriage.http import app_options
from logtriage.spans import error_type

PARENT_TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT_SPAN = "00f067aa0ba902b7"
SAMPLED = f"00-{PARENT_TRACE}-{PARENT_SPAN}-01"
UNSAMPLED = f"00-{PARENT_TRACE}-{PARENT_SPAN}-00"

_EXPORTER = InMemorySpanExporter()
_PROVIDER = TracerProvider()
_PROVIDER.add_span_processor(SimpleSpanProcessor(_EXPORTER))


@pytest.fixture
def spans(monkeypatch):
    """Telemetry on for this test, with every ended span kept in memory."""
    if not isinstance(trace.get_tracer_provider(), TracerProvider):
        trace.set_tracer_provider(_PROVIDER)
    assert trace.get_tracer_provider() is _PROVIDER, "another tracer provider is installed"
    monkeypatch.setattr(telemetry, "_provider", _PROVIDER)
    monkeypatch.setattr(mcp.shared._otel, "_tracer", trace.NoOpTracer())
    _EXPORTER.clear()
    yield _EXPORTER
    _EXPORTER.clear()


def server_spans(exporter: InMemorySpanExporter) -> list:
    return [s for s in exporter.get_finished_spans() if s.kind is SpanKind.SERVER]


def named(exporter: InMemorySpanExporter, name: str):
    found = [s for s in server_spans(exporter) if s.name == name]
    assert len(found) == 1, f"{name}: {len(found)} spans in {[s.name for s in server_spans(exporter)]}"
    return found[0]


def assert_clean(span) -> None:
    """No text from the request or its answer: no status description and no events."""
    assert span.status.description is None
    assert list(span.events) == []


# ----------------------------------------------------------------- names, attributes and errors


async def test_each_request_gets_one_named_server_span(client, spans):
    await client.list_tools()
    await client.call_tool("list_logs", {})
    await client.get_prompt("triage", {"symptom": "slow pages"})
    await client.read_resource("triage://reports")

    listing = named(spans, "tools/list")
    assert dict(listing.attributes) == {"mcp.method.name": "tools/list"}
    call = named(spans, "tools/call list_logs")
    assert dict(call.attributes) == {
        "mcp.method.name": "tools/call", "gen_ai.tool.name": "list_logs", "gen_ai.operation.name": "execute_tool",
    }
    assert call.status.status_code is StatusCode.UNSET
    prompt = named(spans, "prompts/get triage")
    assert dict(prompt.attributes) == {"mcp.method.name": "prompts/get", "gen_ai.prompt.name": "triage"}
    read = named(spans, "resources/read")
    assert dict(read.attributes) == {"mcp.method.name": "resources/read", "mcp.resource.uri": "triage://reports"}
    for span in (listing, call, prompt, read):
        assert span.kind is SpanKind.SERVER and "error.type" not in span.attributes
        assert_clean(span)


@pytest.mark.parametrize("arguments", [{"path": "../outside"}, {"surprise": 1}], ids=["refused", "schema"])
async def test_a_refused_tool_call_is_a_tool_error(client, spans, arguments):
    result = await client.call_tool("list_logs", arguments, raise_on_error=False)
    assert result.is_error
    span = named(spans, "tools/call list_logs")
    assert span.status.status_code is StatusCode.ERROR
    assert span.attributes["error.type"] == "tool_error"
    assert_clean(span)


async def test_a_masked_unexpected_error_is_a_tool_error_without_its_text(client, log_root, spans):
    (log_root / "bad.log.gz").write_bytes(b"this is not gzip data\n")
    result = await client.call_tool("read_lines", {"path": "bad.log.gz", "line": 1}, raise_on_error=False)
    assert result.is_error
    span = named(spans, "tools/call read_lines")
    assert span.attributes["error.type"] == "tool_error"
    assert_clean(span)


async def test_an_unknown_tool_keeps_its_name_out_of_the_span(client, spans):
    result = await client.call_tool("made_up_tool", {}, raise_on_error=False)
    assert result.is_error
    span = named(spans, "tools/call")
    assert "gen_ai.tool.name" not in span.attributes
    assert span.attributes["error.type"] == "tool_error"
    assert "made_up_tool" not in repr(span.to_json())


async def test_invalid_prompt_arguments_and_unknown_prompts_are_request_errors(client, spans):
    with pytest.raises(MCPError):
        await client.get_prompt("triage", {})
    with pytest.raises(MCPError):
        await client.get_prompt("made_up_prompt", {})
    known = named(spans, "prompts/get triage")
    unknown = named(spans, "prompts/get")
    assert "gen_ai.prompt.name" not in unknown.attributes
    assert "made_up_prompt" not in repr(unknown.to_json())
    for span in (known, unknown):
        assert span.status.status_code is not StatusCode.ERROR and "error.type" not in span.attributes
        assert_clean(span)


async def test_a_refused_resource_has_no_uri_and_is_a_request_error(client, spans):
    with pytest.raises(MCPError):
        await client.read_resource("triage://reports/missing")
    span = named(spans, "resources/read")
    assert "mcp.resource.uri" not in span.attributes
    assert span.status.status_code is not StatusCode.ERROR and "error.type" not in span.attributes
    assert "missing" not in repr(span.to_json())


@pytest.mark.parametrize(
    "method, exc, expected",
    [
        ("resources/read", RuntimeError("boom"), "-32603"),
        ("tools/list", MCPError(code=-32603, message="x"), "-32603"),
        ("tools/list", MCPError(code=-32000, message="x"), "-32000"),
        ("resources/read", MCPError(code=-32002, message="x"), None),
        ("ping", MCPError(code=-32601, message="x"), None),
        ("tools/call", MCPError(code=-32602, message="x"), None),
        ("tools/call", asyncio.CancelledError(), "cancelled"),
        ("tools/call", TimeoutError(), "timeout"),
    ],
)
def test_error_types_separate_server_failures_from_request_errors(method, exc, expected):
    assert error_type(method, exc) == expected


async def test_debug_call_line_names_the_trace(client, spans, caplog):
    caplog.set_level(logging.DEBUG, logger="logtriage")
    await client.call_tool("list_logs", {})
    span = named(spans, "tools/call list_logs")
    lines = [r.getMessage() for r in caplog.records if r.name == "logtriage" and "tool=" in r.getMessage()]
    assert lines == [f"tools/call tool=list_logs trace_id={span.context.trace_id:032x}"]


# ----------------------------------------------------------------- caller context and sampling


async def test_a_sampled_parent_in_meta_is_the_parent(client, spans):
    await client.call_tool("list_logs", {}, meta={"traceparent": SAMPLED, "tracestate": "vendor=value"})
    span = named(spans, "tools/call list_logs")
    assert f"{span.context.trace_id:032x}" == PARENT_TRACE
    assert f"{span.parent.span_id:016x}" == PARENT_SPAN and span.parent.is_remote
    assert span.context.trace_state.to_header() == "vendor=value"


async def test_an_unsampled_parent_exports_nothing_and_a_later_call_starts_its_own_trace(client, spans):
    await client.call_tool("list_logs", {}, meta={"traceparent": UNSAMPLED})
    assert not [s for s in spans.get_finished_spans() if f"{s.context.trace_id:032x}" == PARENT_TRACE]
    assert not [s for s in server_spans(spans) if s.name == "tools/call list_logs"]
    spans.clear()
    await client.call_tool("list_logs", {})
    span = named(spans, "tools/call list_logs")
    assert f"{span.context.trace_id:032x}" != PARENT_TRACE and span.parent is None


@pytest.mark.parametrize("meta", [{"traceparent": "00-not-a-trace-01"}, {"traceparent": 7}, {"tracestate": "a=b"}])
async def test_missing_or_invalid_context_starts_a_new_trace(client, spans, meta):
    await client.call_tool("list_logs", {}, meta=meta)
    span = named(spans, "tools/call list_logs")
    assert span.parent is None and span.context.is_valid


async def test_a_reused_scan_never_reuses_a_trace(client, spans):
    made = (await client.call_tool("summarize_logs", {"path": "app.log", "min_level": "any"})).structured_content
    arguments = {"scan_id": made["scan_id"], "group_id": made["groups"][0]["group_id"]}
    await client.call_tool("group_lines", arguments)
    await client.call_tool("group_lines", arguments)
    calls = [s for s in server_spans(spans) if s.name.startswith("tools/call")]
    assert [s.name for s in calls] == ["tools/call summarize_logs"] + ["tools/call group_lines"] * 2
    assert len({s.context.trace_id for s in calls}) == 3
    assert all(s.parent is None for s in calls)


async def test_notifications_have_no_span(client, spans):
    await client.send_roots_list_changed()
    await client.call_tool("list_logs", {})
    assert not [s.name for s in spans.get_finished_spans() if s.name.startswith("notifications/")]
    assert len([s for s in server_spans(spans) if s.name == "tools/call list_logs"]) == 1


# ----------------------------------------------------------------- over HTTP


@pytest_asyncio.fixture
async def http(server):
    async with asgi_server(server, **app_options(parse_tokens("http-token=tester"))) as running:
        yield running


async def test_over_http_one_call_with_arguments_is_one_span_with_its_parent(http, spans):
    async with http.client(headers={"Authorization": "Bearer http-token"}) as caller:
        await caller.list_tools()
        spans.clear()
        await caller.call_tool("list_logs", {"path": "."}, meta={"traceparent": SAMPLED})
    calls = server_spans(spans)
    assert [s.name for s in calls] == ["tools/call list_logs"], "the SDK's own tools/list has no span"
    assert f"{calls[0].context.trace_id:032x}" == PARENT_TRACE
    assert f"{calls[0].parent.span_id:016x}" == PARENT_SPAN
