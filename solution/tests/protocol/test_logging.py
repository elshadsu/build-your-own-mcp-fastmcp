"""The server's logging: one debug line per tool call, the detail of a masked error at error."""
from __future__ import annotations

import logging

import pytest

from fastmcp.utilities.logging import configure_logging as configure_fastmcp_logging

from logtriage.log_setup import LEVELS, configure_logging


def call_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "logtriage" and "tool=" in r.getMessage()]


async def test_debug_writes_exactly_one_line_per_call_even_when_the_schema_refuses_it(client, caplog):
    caplog.set_level(logging.DEBUG, logger="logtriage")
    await client.call_tool("list_logs", {})
    await client.call_tool("summarize_logs", {"path": "app.log"})
    await client.call_tool("list_logs", {"surprise": 1}, raise_on_error=False)  # refused before the tool runs
    await client.call_tool("read_lines", {"path": "../outside.log", "line": 1}, raise_on_error=False)
    assert call_lines(caplog) == [
        "tools/call tool=list_logs",
        "tools/call tool=summarize_logs",
        "tools/call tool=list_logs",
        "tools/call tool=read_lines",
    ]


@pytest.mark.parametrize("level", ["info", "warning", "error"])
async def test_no_call_line_above_debug(client, caplog, level):
    caplog.set_level(LEVELS[level], logger="logtriage")
    await client.call_tool("list_logs", {})
    assert call_lines(caplog) == []


async def test_a_masked_unexpected_error_writes_its_detail_at_error(client, log_root, caplog):
    (log_root / "bad.log.gz").write_bytes(b"this is not gzip data\n")
    caplog.set_level(logging.WARNING, logger="logtriage")
    result = await client.call_tool("read_lines", {"path": "bad.log.gz", "line": 1}, raise_on_error=False)
    assert result.is_error and "bad.log.gz" not in result.content[0].text  # the caller sees nothing of it
    errors = [r for r in caplog.records if r.name == "logtriage" and r.levelno == logging.ERROR]
    assert len(errors) == 1 and "read_lines" in errors[0].getMessage() and errors[0].exc_info is not None


async def test_an_error_the_contract_names_is_not_logged_as_an_unexpected_error(client, caplog):
    caplog.set_level(logging.WARNING, logger="logtriage")
    await client.call_tool("read_lines", {"path": "app.log", "line": 99}, raise_on_error=False)
    await client.call_tool("search_logs", {"pattern": "quota("}, raise_on_error=False)
    # FastMCP writes its own "Error calling tool" line for any tool error; the server's logger stays silent.
    assert [r for r in caplog.records if r.name == "logtriage" and r.levelno >= logging.ERROR] == []


def test_logging_goes_to_stderr_and_not_to_stdout(capsys):
    logger = logging.getLogger("logtriage")
    try:
        configure_logging("debug")
        logger.debug("tools/call tool=probe")
        captured = capsys.readouterr()
        assert captured.out == "" and "tool=probe" in captured.err
    finally:  # put the shared logger back as the other tests expect it
        for handler in logger.handlers[:]:
            logger.removeHandler(handler)
        logger.setLevel(logging.NOTSET)
        logger.propagate = True
        configure_fastmcp_logging("WARNING")
