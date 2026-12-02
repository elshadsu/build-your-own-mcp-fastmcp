"""Who may call the server over HTTP: the Origin check and the bearer tokens.

Every request is checked in this order, and the first failure is the answer:

1. `Origin`: anything but http://localhost or http://127.0.0.1, with or without a port, is 403.
   A request without `Origin` passes.
2. The bearer token: a request without an `Authorization: Bearer <token>` header that names a
   token of `LOG_TRIAGE_TOKENS` is 401 with a `WWW-Authenticate: Bearer` header.

A `GET` is not checked. The tokens are read from the environment once, at startup, and are never
logged or written anywhere.
"""
from __future__ import annotations

import hmac
import re
from contextvars import ContextVar
from dataclasses import dataclass

from logtriage.scans import LOCAL

ENV_NAME = "LOG_TRIAGE_TOKENS"
READ_ONLY = ":read-only"
# Compared whole, scheme included: https://localhost and null are not local origins.
LOCAL_ORIGIN = re.compile(r"http://(?:localhost|127\.0\.0\.1)(?::[0-9]+)?", re.ASCII)


@dataclass(frozen=True)
class Principal:
    """The caller a token names. Two tokens may name the same principal."""

    name: str
    read_only: bool = False


# The principal of the request being answered. Over stdio nothing sets it and the caller is `local`.
_principal: ContextVar[Principal | None] = ContextVar("logtriage_principal", default=None)


def current_principal() -> Principal | None:
    """The principal the current HTTP request's token names, or None over stdio."""
    return _principal.get()


def current_caller() -> str:
    """The caller that owns scans: the token's principal over HTTP, `local` over stdio."""
    principal = _principal.get()
    return principal.name if principal is not None else LOCAL


def parse_tokens(text: str) -> dict[str, Principal]:
    """Read `token=principal` or `token=principal:read-only`, separated by commas.

    Raises ValueError, with a message that never repeats a token, when an entry is malformed.
    """
    tokens: dict[str, Principal] = {}
    for position, entry in enumerate(text.split(","), 1):
        token, separator, who = entry.strip().partition("=")
        read_only = who.endswith(READ_ONLY)
        name = who[: -len(READ_ONLY)] if read_only else who
        if not separator or not token or not name or ":" in name or token in tokens:
            raise ValueError(f"{ENV_NAME} entry {position} is not token=principal or token=principal:read-only")
        tokens[token] = Principal(name, read_only)
    return tokens


def principal_for(tokens: dict[str, Principal], presented: str) -> Principal | None:
    """The principal of a presented token, compared in constant time against every known token."""
    found: Principal | None = None
    for token, principal in tokens.items():
        if hmac.compare_digest(token.encode("utf-8"), presented.encode("utf-8")):
            found = principal
    return found


def bearer_token(authorization: str | None) -> str | None:
    """The token of an `Authorization: Bearer <token>` header, None for anything else."""
    if authorization is None:
        return None
    scheme, _, rest = authorization.partition(" ")
    token = rest.strip()
    return token if scheme.lower() == "bearer" and token else None


class Gate:
    """ASGI middleware: the Origin check, then the bearer token, before the app sees a request."""

    def __init__(self, app, tokens: dict[str, Principal]) -> None:
        self.app = app
        self.tokens = tokens

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["method"] == "GET":
            await self.app(scope, receive, send)
            return
        headers: dict[str, list[str]] = {}
        for name, value in scope["headers"]:
            headers.setdefault(name.decode("latin-1").lower(), []).append(value.decode("latin-1"))
        if any(LOCAL_ORIGIN.fullmatch(origin) is None for origin in headers.get("origin", [])):
            await self._refuse(send, 403, b"Forbidden origin", [])
            return
        authorization = headers.get("authorization", [None])[0]
        token = bearer_token(authorization)
        principal = principal_for(self.tokens, token) if token is not None else None
        if principal is None:
            await self._refuse(send, 401, b"Unauthorized", [(b"www-authenticate", b"Bearer")])
            return
        reset = _principal.set(principal)
        try:
            await self.app(scope, receive, send)
        finally:
            _principal.reset(reset)

    @staticmethod
    async def _refuse(send, status: int, body: bytes, extra: list[tuple[bytes, bytes]]) -> None:
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode()), *extra],
        })
        await send({"type": "http.response.body", "body": body})
