"""Telemetry privacy: spans hold protocol identifiers, counts, the caller's principal and fixed error
classes, never what a caller sent, what the server answered, a raw error or a credential."""
from __future__ import annotations

import json

import pytest
import pytest_asyncio
from fastmcp import Client
from fastmcp.utilities.tests import asgi_server
from mcp import MCPError
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from logtriage import __version__, telemetry
from logtriage.auth import parse_tokens
from logtriage.http import app_options

WRITER_TOKEN = "privacy-writer-token-marker"
VIEWER_TOKEN = "privacy-viewer-token-marker"
TOKENS = f"{WRITER_TOKEN}=operator,{VIEWER_TOKEN}=observer:read-only"
ARGUMENT = "PRIVATE_ARGUMENT_MARKER"
MISSING_PATH = "MISSING_PRIVATE_PATH_MARKER"
SECRET_FAILURE = "secret-failure-detail-marker"


def dump(exporter: InMemorySpanExporter) -> str:
    """Every exported span in full: name, attributes, events, status, links and resource."""
    return "\n".join(span.to_json() for span in exporter.get_finished_spans())


def request(exporter: InMemorySpanExporter, name: str):
    found = [s for s in exporter.get_finished_spans() if s.kind is SpanKind.SERVER and s.name == name]
    assert len(found) == 1, f"{name}: {[s.name for s in exporter.get_finished_spans()]}"
    return found[0]


def assert_no_text(span) -> None:
    assert span.status.description is None
    assert list(span.events) == []


@pytest_asyncio.fixture
async def http(server):
    async with asgi_server(server, **app_options(parse_tokens(TOKENS))) as running:
        yield running


def caller(http, token: str) -> Client:
    return http.client(headers={"Authorization": f"Bearer {token}"})


# ----------------------------------------------------------------- callers over HTTP


async def test_the_writer_and_the_read_only_caller_are_named_by_principal_not_token(http, spans):
    async with caller(http, WRITER_TOKEN) as writer, caller(http, VIEWER_TOKEN) as viewer:
        await writer.call_tool("search_logs", {"pattern": ARGUMENT})
        await writer.call_tool("read_lines", {"path": MISSING_PATH, "line": 1}, raise_on_error=False)
        refused = await viewer.call_tool("save_finding", {
            "title": ARGUMENT, "severity": "low", "summary": ARGUMENT,
            "evidence": [{"file": "app.log", "line": 1, "note": ARGUMENT}],
        }, raise_on_error=False)
        await viewer.list_tools()
    assert refused.is_error
    assert request(spans, "tools/call search_logs").attributes["enduser.id"] == "operator"
    assert request(spans, "tools/call read_lines").attributes["enduser.id"] == "operator"
    by_caller = sorted((s.attributes.get("enduser.id"), s.name)
                       for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER)
    assert ("observer", "tools/list") in by_caller
    assert ("observer", "tools/call save_finding") in by_caller
    assert all(who in ("operator", "observer") for who, _ in by_caller)
    text = dump(spans)
    for secret in (WRITER_TOKEN, VIEWER_TOKEN, "Bearer", "Authorization", "authorization", ARGUMENT, MISSING_PATH,
                   "request 1 failed", "charge failed"):
        assert secret not in text, f"the export leaks {secret!r}"


async def test_a_caller_refused_by_http_authentication_has_no_span(http, spans):
    with pytest.raises(MCPError):
        async with caller(http, "not-a-known-token") as stranger:
            await stranger.list_tools()
    assert [s for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER] == []
    assert "not-a-known-token" not in dump(spans)


async def test_a_stdio_caller_has_no_enduser(client, spans):
    await client.call_tool("list_logs", {})
    assert "enduser.id" not in request(spans, "tools/call list_logs").attributes


# ----------------------------------------------------------------- unexpected failures


async def test_a_masked_tool_failure_keeps_its_answer_and_leaves_no_detail_in_the_span(client, log_root, spans):
    (log_root / "bad.log.gz").write_bytes(b"this is not gzip data\n")
    result = await client.call_tool("read_lines", {"path": "bad.log.gz", "line": 1}, raise_on_error=False)
    assert result.is_error and "bad.log.gz" not in result.content[0].text
    span = request(spans, "tools/call read_lines")
    assert span.attributes["error.type"] == "tool_error"
    assert_no_text(span)
    text = dump(spans)
    for detail in ("bad.log.gz", "gzip", "Not a gzipped file", "UnreadableFile"):
        assert detail not in text


async def test_an_unexpected_server_failure_is_classified_without_its_message(server, spans):
    @server.resource("triage://broken", name="broken")
    def broken() -> str:
        raise RuntimeError(SECRET_FAILURE)

    async with Client(server) as connected:
        with pytest.raises(MCPError) as caught:
            await connected.read_resource("triage://broken")
    assert SECRET_FAILURE not in str(caught.value), "the MCP error stays masked"
    span = request(spans, "resources/read")
    assert span.status.status_code is StatusCode.ERROR
    assert span.attributes["error.type"] == "-32603"
    assert "mcp.resource.uri" not in span.attributes
    assert_no_text(span)
    assert SECRET_FAILURE not in dump(spans) and "RuntimeError" not in dump(spans)


# ----------------------------------------------------------------- caller input that is refused


async def test_refused_resource_uris_stay_out_and_a_served_one_is_kept(client, spans):
    for uri in ("triage://reports/private-report-marker", "triage://private-uri-marker"):
        with pytest.raises(MCPError):
            await client.read_resource(uri)
    await client.read_resource("triage://formats")
    text = dump(spans)
    assert "private-report-marker" not in text and "private-uri-marker" not in text
    served = [s.attributes.get("mcp.resource.uri") for s in spans.get_finished_spans() if s.name == "resources/read"]
    assert served == [None, None, "triage://formats"]


async def test_prompt_arguments_and_results_stay_out(client, spans):
    rendered = await client.get_prompt("triage", {"symptom": ARGUMENT})
    assert ARGUMENT in json.dumps(rendered.model_dump(mode="json"))
    assert ARGUMENT not in dump(spans)
    assert "investigating" not in dump(spans)


async def test_tool_results_stay_out(client, spans):
    result = await client.call_tool("summarize_logs", {"path": "app.log", "min_level": "any"})
    scan_id = result.structured_content["scan_id"]
    text = dump(spans)
    for value in (scan_id, "app.log", "billing", "192.0.2.10"):
        assert value not in text


# ----------------------------------------------------------------- OTLP settings


def test_otlp_headers_never_reach_the_resource(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "authorization=Bearer otlp-header-marker")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "privacy-service")
    provider = telemetry.provider_for(__version__, InMemorySpanExporter())
    try:
        attributes = dict(provider.resource.attributes)
        assert attributes["service.name"] == "privacy-service"
        assert attributes["service.version"] == __version__
        assert "otlp-header-marker" not in repr(attributes)
    finally:
        provider.shutdown()
