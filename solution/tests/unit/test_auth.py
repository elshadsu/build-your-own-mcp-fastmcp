"""Tokens, the Origin rule and the HTTP address, without starting a server."""
from __future__ import annotations

import pytest

from logtriage.auth import LOCAL_ORIGIN, Gate, Principal, bearer_token, parse_tokens, principal_for
from logtriage.http import parse_address


def test_tokens_name_principals_and_may_be_read_only():
    tokens = parse_tokens("tok-a=analyst, tok-b=viewer:read-only,tok-c=analyst")
    assert tokens == {
        "tok-a": Principal("analyst"),
        "tok-b": Principal("viewer", read_only=True),
        "tok-c": Principal("analyst"),
    }


@pytest.mark.parametrize("text", ["", "SECRET", "SECRET=", "=who", "SECRET=b,SECRET=c", "SECRET=b:admin", "SECRET=b,,c=d"])
def test_a_malformed_list_is_refused_without_repeating_a_token(text):
    with pytest.raises(ValueError) as caught:
        parse_tokens(text)
    assert "SECRET" not in str(caught.value) and "LOG_TRIAGE_TOKENS" in str(caught.value)


def test_a_presented_token_finds_its_principal():
    tokens = parse_tokens("tok-a=analyst")
    assert principal_for(tokens, "tok-a") == Principal("analyst")
    assert principal_for(tokens, "tok-b") is None and principal_for(tokens, "") is None


@pytest.mark.parametrize("header, token", [
    ("Bearer abc", "abc"), ("bearer abc", "abc"), ("Bearer   abc ", "abc"),
    (None, None), ("Bearer", None), ("Bearer ", None), ("Basic YWJjOmRlZg==", None),
])
def test_the_bearer_token_of_a_header(header, token):
    assert bearer_token(header) == token


@pytest.mark.parametrize("origin, local", [
    ("http://localhost", True), ("http://localhost:6274", True), ("http://127.0.0.1", True),
    ("http://127.0.0.1:8765", True), ("https://localhost", False), ("null", False),
    ("http://localhost.evil.test", False), ("http://127.0.0.1.evil.test:80", False),
    ("http://localhost:", False), ("http://localhost:80/", False), ("http://[::1]", False),
])
def test_only_local_origins_pass(origin, local):
    assert (LOCAL_ORIGIN.fullmatch(origin) is not None) is local


@pytest.mark.parametrize("scope_headers, status", [
    ([], 401),
    ([(b"authorization", b"Bearer tok-a")], 200),
    ([(b"authorization", b"Bearer tok-a"), (b"origin", b"https://evil.test")], 403),
    ([(b"origin", b"https://evil.test")], 403),  # the Origin check comes before the token check
    ([(b"authorization", b"Bearer nope")], 401),
])
async def test_the_gate_checks_the_origin_first_and_then_the_token(scope_headers, status):
    sent = []

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def send(message):
        sent.append(message)

    gate = Gate(app, parse_tokens("tok-a=analyst"))
    await gate({"type": "http", "method": "POST", "headers": scope_headers}, None, send)
    assert sent[0]["status"] == status
    if status == 401:
        assert (b"www-authenticate", b"Bearer") in sent[0]["headers"]


async def test_a_get_is_not_checked():
    reached = []

    async def app(scope, receive, send):
        reached.append(scope["method"])

    await Gate(app, {})({"type": "http", "method": "GET", "headers": []}, None, None)
    assert reached == ["GET"]


@pytest.mark.parametrize("text, address", [("127.0.0.1:8765", ("127.0.0.1", 8765)), ("localhost:1", ("localhost", 1)), ("[::1]:80", ("::1", 80))])
def test_an_address_reads(text, address):
    assert parse_address(text) == address


@pytest.mark.parametrize("text", ["8765", ":8765", "127.0.0.1:", "127.0.0.1:0", "127.0.0.1:65536", "127.0.0.1:port", "127.0.0.1:-1"])
def test_an_address_without_a_host_or_a_valid_port_is_refused(text):
    with pytest.raises(ValueError):
        parse_address(text)
