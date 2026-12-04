"""One SERVER span per dispatched MCP request, named and classified by CONTRACT.md, Request spans.

FastMCP runs in its `propagation_only` telemetry mode (see `app.py`), so it opens no request spans
of its own. Before any middleware runs it still extracts `traceparent` and `tracestate` from the
request's `params._meta` and makes that context current, so the span opened here has the caller's
span as its parent, or starts a new trace when there is no valid one. The SDK's default
parent-based sampler then decides whether the span is recorded.

The span carries protocol identifiers only: the method, a registered tool or prompt name, a served
resource URI, the authenticated HTTP caller's principal name as `enduser.id` and a fixed error
classification. No argument, result, error text, token or header value reaches it.
"""
from __future__ import annotations

import asyncio
import typing
from contextvars import ContextVar
from typing import Any

import mcp_types
from fastmcp import FastMCP
from fastmcp.exceptions import DisabledError, FastMCPError, NotFoundError, PromptError, to_mcp_error
from fastmcp.server.dependencies import get_http_request
from fastmcp.server.middleware import Middleware
from mcp import MCPError
from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from pydantic import ValidationError as PydanticValidationError

from logtriage import __version__
from logtriage.auth import current_principal

TRACER_NAME = "logtriage"

# JSON-RPC codes that mean the request was wrong, not that the server failed.
REQUEST_ERRORS = frozenset({-32700, -32600, -32601, -32602, -32002})
INTERNAL_ERROR = -32603
TOOL_ERROR = "tool_error"
TIMEOUT = "timeout"
CANCELLED = "cancelled"
# A method the protocol does not define never becomes a span name.
UNKNOWN_METHOD = "unknown"


def _client_methods() -> frozenset[str]:
    """Every request method a client may send, read from the protocol's own request types."""
    methods = set()
    for request in typing.get_args(mcp_types.ClientRequest):
        field = getattr(request, "model_fields", {}).get("method")
        if field is not None:
            methods.update(m for m in typing.get_args(field.annotation) if isinstance(m, str))
    return frozenset(methods)


CLIENT_METHODS = _client_methods()

# Set while a request span is open, so FastMCP's in-request component listings open no second one.
_open: ContextVar[bool] = ContextVar("logtriage_request_span", default=False)


def _param(message: Any, key: str) -> str | None:
    """A string parameter of a typed request or of the raw params mapping, else None."""
    value = message.get(key) if isinstance(message, dict) else getattr(message, key, None)
    return value if isinstance(value, str) else None


def _sdk_side_request(method: str) -> bool:
    """Whether this is a request the MCP SDK sends itself while handling another one.

    Over HTTP the SDK lists the tools before a tools/call with arguments, to check the call's
    `Mcp-Param-*` headers. That listing runs with the call's HTTP request, whose `Mcp-Method`
    header names tools/call, not tools/list.
    """
    try:
        request = get_http_request()
    except RuntimeError:
        return False
    header = request.headers.get("mcp-method")
    return header is not None and header != method


def _jsonrpc_code(method: str, exc: BaseException) -> int:
    """The JSON-RPC error code a request that raised `exc` is answered with."""
    if isinstance(exc, MCPError):
        return exc.error.code
    if isinstance(exc, (PydanticValidationError, NotFoundError, DisabledError)):
        return -32602
    if method == "prompts/get" and isinstance(exc, PromptError) and isinstance(exc.__cause__, ValueError):
        # FastMCP answers missing or invalid prompt arguments with -32603, but the caller's
        # arguments were wrong, and the server did not fail.
        return -32602
    if isinstance(exc, FastMCPError):
        return to_mcp_error(exc).error.code
    return INTERNAL_ERROR


def error_type(method: str, exc: BaseException) -> str | None:
    """The fixed `error.type` for a request that raised `exc`, None when it is a request error."""
    if isinstance(exc, asyncio.CancelledError):
        return CANCELLED
    if isinstance(exc, TimeoutError):
        return TIMEOUT
    if method == "tools/call" and isinstance(exc, (FastMCPError, NotFoundError, DisabledError)):
        # FastMCP answers these with an `isError: true` result, not a JSON-RPC error.
        return TOOL_ERROR
    code = _jsonrpc_code(method, exc)
    return None if code in REQUEST_ERRORS else str(code)


class RequestSpans(Middleware):
    """Opens the request's SERVER span around everything else the request does.

    Add it before every other middleware, so logging and handler work happen inside the span.
    """

    def __init__(self, server: FastMCP) -> None:
        self._server = server

    async def _target(self, method: str, message: Any) -> tuple[str, dict[str, str]]:
        """The span name and attributes known before the request runs."""
        if method not in CLIENT_METHODS:
            return UNKNOWN_METHOD, {}
        attributes = {"mcp.method.name": method}
        principal = current_principal()  # set over HTTP by the bearer check, never over stdio
        if principal is not None:
            attributes["enduser.id"] = principal.name
        if method == "tools/call":
            attributes["gen_ai.operation.name"] = "execute_tool"
            name = _param(message, "name")
            if name is not None and await self._server.get_tool(name) is not None:
                attributes["gen_ai.tool.name"] = name
                return f"{method} {name}", attributes
        elif method == "prompts/get":
            name = _param(message, "name")
            if name is not None and await self._server.get_prompt(name) is not None:
                attributes["gen_ai.prompt.name"] = name
                return f"{method} {name}", attributes
        return method, attributes

    async def on_request(self, context, call_next):
        method = context.method or ""
        if _open.get() or _sdk_side_request(method):
            return await call_next(context)
        name, attributes = await self._target(method, context.message)
        tracer = trace.get_tracer(TRACER_NAME, __version__)
        token = _open.set(True)
        try:
            with tracer.start_as_current_span(
                name,
                kind=SpanKind.SERVER,
                attributes=attributes,
                record_exception=False,
                set_status_on_exception=False,
            ) as span:
                try:
                    result = await call_next(context)
                except BaseException as exc:
                    kind = error_type(method, exc)
                    if kind is not None:
                        span.set_attribute("error.type", kind)
                        span.set_status(Status(StatusCode.ERROR))
                    raise
                if method == "tools/call" and getattr(result, "is_error", False) is True:
                    span.set_attribute("error.type", TOOL_ERROR)
                    span.set_status(Status(StatusCode.ERROR))
                elif method == "resources/read":
                    uri = getattr(context.message, "uri", None)
                    if uri is not None:
                        span.set_attribute("mcp.resource.uri", str(uri))
                return result
        finally:
            _open.reset(token)
