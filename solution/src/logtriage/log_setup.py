"""Logging for the server: every line goes to stderr, never to stdout.

Over stdio, stdout belongs to the protocol. The server's own logger (`logtriage`) and FastMCP's
logger both write to stderr, and `--log-level` sets the threshold of both.
"""
from __future__ import annotations

import logging
import sys

from fastmcp.utilities.logging import configure_logging as configure_fastmcp_logging

LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}
LOGGER_NAME = "logtriage"


def get_logger(name: str = LOGGER_NAME) -> logging.Logger:
    """A logger under the server's own `logtriage` logger."""
    return logging.getLogger(name)


def configure_logging(level: str) -> None:
    """Send the server's log lines to stderr at `level` (debug, info, warning or error)."""
    threshold = LEVELS[level]
    logger = logging.getLogger(LOGGER_NAME)
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(threshold)
    logger.propagate = False  # not to the root logger, which a library may have pointed elsewhere
    configure_fastmcp_logging(level.upper())
