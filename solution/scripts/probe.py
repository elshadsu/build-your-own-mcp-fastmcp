"""A scripted client for the Log Triage server: five requests in an order a careless host might send.

It starts the server over stdio with FastMCP's client, sends the five steps of
3-testing-and-debugging/probe-expected.md, and prints one line per step:

    step <k> <name>: <tool> -> <outcome>

It exits 0 when every step got the answer the page names, and 1 otherwise.

    uv run --project solution python solution/scripts/probe.py --root s3_logs
"""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
import tempfile
from pathlib import Path

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from mcp import MCPError

SCAN_ID = r"s_[0-9a-f]{16}"
UNKNOWN_SCAN = "s_0000000000000000"  # well-formed, and no scan made it
ANY_GROUP = "000000000000"
WAIT_SECONDS = 2.5  # the server runs with --scan-ttl 1, so a scan is gone after this

# The texts of the contract's errors E1 to E12, each with its placeholders as wildcards.
_PLACEHOLDER = "\0"
CONTRACT_TEXTS = [
    re.compile(
        re.escape(template).replace(re.escape(_PLACEHOLDER), "(.+?)"), re.DOTALL
    )
    for template in (
        f'path "{_PLACEHOLDER}" is outside the log root. Pass a path relative to the log root; list_logs with path "." shows what is there.',
        f'path "{_PLACEHOLDER}" does not exist under the log root. Call list_logs to see what is there.',
        f"{_PLACEHOLDER} must be a date like 2026-01-31 or a time like 2026-01-31T14:00:00Z.",
        "until must be later than since.",
        f"{_PLACEHOLDER} is not a valid regular expression. Escape special characters such as ( [ . * with a backslash, or search for a plain word.",
        f'scan "{_PLACEHOLDER}" is unknown or has expired. Call summarize_logs again for a new scan_id.',
        f'group "{_PLACEHOLDER}" is not in scan "{_PLACEHOLDER}". Use a group_id from that scan\'s groups.',
        f'line {_PLACEHOLDER} is past the end of "{_PLACEHOLDER}", which has {_PLACEHOLDER} lines.',
        f'a finding named "{_PLACEHOLDER}" already exists. Choose a different title.',
        f'"{_PLACEHOLDER}" is a folder. This needs one file; call list_logs to pick one.',
        'value_pattern must contain exactly one capture group, for example "size=(\\d+)".',
        f"the window needs {_PLACEHOLDER} buckets and the limit is 500. Pass a larger bucket_minutes.",
    )
]


def e1(path: str) -> str:
    return (
        f'path "{path}" is outside the log root. '
        'Pass a path relative to the log root; list_logs with path "." shows what is there.'
    )


def e6(scan_id: str) -> str:
    return f'scan "{scan_id}" is unknown or has expired. Call summarize_logs again for a new scan_id.'


def is_contract_text(text: str) -> bool:
    return any(pattern.fullmatch(text) for pattern in CONTRACT_TEXTS)


async def send(client: Client, tool: str, arguments: dict) -> str:
    """Call a tool and describe the answer in the page's outcome format."""
    try:
        result = await client.call_tool(tool, arguments, raise_on_error=False)
    except MCPError:
        return "refused"  # a JSON-RPC error
    if result.is_error:
        text = " ".join(getattr(block, "text", "") for block in result.content)
        # A contract error and an SDK refusal can look alike; the text decides.
        return f"tool error: {text}" if is_contract_text(text) else "refused"
    scan_id = (result.structured_content or {}).get("scan_id")
    return f"ok scan_id={scan_id}" if scan_id else "ok"


def first_file(listing: dict) -> str:
    return listing["files"][0]["path"]


async def probe(root: Path) -> bool:
    with tempfile.TemporaryDirectory(prefix="log-triage-probe-") as reports:
        transport = StdioTransport(
            command=sys.executable,
            args=["-m", "logtriage", "--root", str(root), "--reports", reports, "--scan-ttl", "1"],
        )
        passed = True
        async with Client(transport) as client:

            def report(step: int, name: str, tool: str, outcome: str, ok: bool) -> None:
                nonlocal passed
                passed = passed and ok
                print(f"step {step} {name}: {tool} -> {outcome}", flush=True)
                if not ok:
                    print(f"  step {step} did not get the expected answer", file=sys.stderr, flush=True)

            # 1. A scan that no one made.
            outcome = await send(client, "group_lines", {"scan_id": UNKNOWN_SCAN, "group_id": ANY_GROUP})
            report(1, "out-of-order", "group_lines", outcome, outcome == f"tool error: {e6(UNKNOWN_SCAN)}")

            # 2. A real scan, of the first file the root lists.
            listing = (await client.call_tool("list_logs", {"limit": 1})).structured_content
            scan_outcome = await send(client, "summarize_logs", {"path": first_file(listing), "min_level": "any"})
            match = re.fullmatch(f"ok scan_id=({SCAN_ID})", scan_outcome)
            report(2, "scan", "summarize_logs", scan_outcome, match is not None)
            scan_id = match.group(1) if match else UNKNOWN_SCAN

            # 3. The same scan, after it has expired.
            await asyncio.sleep(WAIT_SECONDS)
            outcome = await send(client, "group_lines", {"scan_id": scan_id, "group_id": ANY_GROUP})
            report(3, "expired", "group_lines", outcome, outcome == f"tool error: {e6(scan_id)}")

            # 4. An argument the tool does not have.
            outcome = await send(client, "list_logs", {"surprise": 1})
            report(4, "unknown-argument", "list_logs", outcome, outcome == "refused")

            # 5. A path that climbs out of the log root.
            outcome = await send(client, "read_lines", {"path": "../outside.log", "line": 1})
            report(5, "hostile-path", "read_lines", outcome, outcome == f"tool error: {e1('../outside.log')}")
    return passed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scripted client for the Log Triage server.")
    parser.add_argument("--root", required=True, metavar="DIR", help="the log root the server reads")
    args = parser.parse_args(argv)
    try:
        return 0 if asyncio.run(probe(Path(args.root).resolve())) else 1
    except Exception as exc:  # the server did not start, or the connection broke
        print(f"probe failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
