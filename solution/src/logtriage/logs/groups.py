"""Message patterns and group ids, as specified in docs/log-formats.md."""

from __future__ import annotations

import hashlib
import re

_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", re.ASCII
)
_IP = re.compile(r"\b\d{1,3}(\.\d{1,3}){3}(:\d+)?\b", re.ASCII)
_HEX = re.compile(r"\b[0-9a-fA-F]{8,}\b", re.ASCII)
_NUMBER = re.compile(r"\d+(\.\d+)?", re.ASCII)
_SPACE = re.compile(r"[ \t\n\r\f\v]+", re.ASCII)


def pattern_of(message: str) -> str:
    """The message after the seven steps of the specification."""
    text = message[:1000]
    text = _UUID.sub("<uuid>", text)
    text = _IP.sub("<ip>", text)
    text = _HEX.sub("<hex>", text)
    text = _NUMBER.sub("<n>", text)
    text = _SPACE.sub(" ", text).strip(" ")
    return text[:200]


def group_id(format_name: str, level: str, pattern: str) -> str:
    """The first 12 hex characters of SHA-256 over format, level and pattern."""
    digest = hashlib.sha256(f"{format_name}\n{level}\n{pattern}".encode("utf-8"))
    return digest.hexdigest()[:12]
