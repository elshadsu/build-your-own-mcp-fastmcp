"""Streamable HTTP for the server: stateless, at /mcp, behind the Origin and bearer checks.

With `--http` nothing may reach stdout. FastMCP's own lines already go to stderr; uvicorn gets a
logging configuration of its own that does the same, and no access log.
"""
from __future__ import annotations

from fastmcp import FastMCP
from starlette.middleware import Middleware

from logtriage.auth import Gate, Principal

PATH = "/mcp"


def parse_address(text: str) -> tuple[str, int]:
    """Read `HOST:PORT`. Raises ValueError when the host or the port is missing or not valid."""
    host, separator, port = text.rpartition(":")
    host = host.removeprefix("[").removesuffix("]")  # [::1]:8765
    if not separator or not host or not port.isascii() or not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ValueError(f'--http needs HOST:PORT with a port from 1 to 65535, got "{text}"')
    return host, int(port)


def uvicorn_logging(level: str) -> dict:
    """A logging configuration for uvicorn that writes to stderr only."""
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"plain": {"format": "%(levelname)s %(name)s: %(message)s"}},
        "handlers": {
            "stderr": {"class": "logging.StreamHandler", "formatter": "plain", "stream": "ext://sys.stderr"},
        },
        "loggers": {
            "uvicorn": {"handlers": ["stderr"], "level": level.upper(), "propagate": False},
            "uvicorn.error": {"level": level.upper()},
            "uvicorn.access": {"handlers": [], "level": "CRITICAL", "propagate": False},
        },
    }


def app_options(tokens: dict[str, Principal]) -> dict:
    """The options of the HTTP app: the path, stateless mode and the Origin and bearer checks.

    `run_http_async` and `http_app` both take these, so the tests build the same app the server runs.
    """
    return {"path": PATH, "stateless_http": True, "middleware": [Middleware(Gate, tokens=tokens)]}


async def serve_http(
    server: FastMCP, host: str, port: int, tokens: dict[str, Principal], log_level: str = "warning"
) -> None:
    """Serve `server` as stateless streamable HTTP at /mcp until the process is stopped."""
    await server.run_http_async(
        show_banner=False,
        transport="http",
        host=host,
        port=port,
        log_level=log_level,
        **app_options(tokens),
        uvicorn_config={"log_config": uvicorn_logging(log_level), "access_log": False},
    )
