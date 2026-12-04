"""Fixtures shared by the server's own tests."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import mcp.shared._otel
import pytest
import pytest_asyncio
from fastmcp import Client, FastMCP
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from logtriage import telemetry
from logtriage.app import build_server
from logtriage.logs.formats import format_time
from logtriage.logs.groups import group_id, pattern_of
from logtriage.logs.reader import file_format, read_lines


@dataclass(frozen=True)
class Row:
    """One line as the reader sees it, with the grouping of its message."""

    number: int
    time: str | None
    level: str
    message: str
    pattern: str
    group_id: str


@dataclass(frozen=True)
class ReadFile:
    format: str
    rows: list[Row]


@pytest.fixture
def read_log(tmp_path: Path) -> Callable[[str, list[str]], ReadFile]:
    """Write `lines` to a small log file and read it back through the reader.

    The file is UTF-8 with `\\n` line ends and no byte order mark. The result holds the detected
    format and, for every line, its time (output format or None), level, message, pattern and
    group_id.
    """

    def _read(name: str, lines: list[str]) -> ReadFile:
        path = tmp_path / name
        path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        fmt = file_format(path)
        rows = [
            Row(
                number=line.number,
                time=format_time(line.time) if line.time else None,
                level=line.level,
                message=line.message,
                pattern=pattern_of(line.message),
                group_id=group_id(fmt, line.level, pattern_of(line.message)),
            )
            for line in read_lines(path, fmt)
        ]
        return ReadFile(format=fmt, rows=rows)

    return _read

# ----------------------------------------------------------------- an in-process server

APP_LINES = [
    "2026-01-15T10:00:00.000Z INFO billing service started",
    "2026-01-15T10:01:00.000Z ERROR billing charge failed order=A-1001 client=192.0.2.10",
    "2026-01-15T10:02:00.000Z WARN billing retry 1 of 3",
    "2026-01-15T10:03:00.000Z ERROR billing charge failed order=A-1002 client=192.0.2.11",
    "2026-01-15T10:04:00.000Z ERROR billing charge failed order=A-1003 client=192.0.2.12",
    "2026-01-15T10:05:00.000Z INFO billing service stopped",
]
WORKER_JOBS = 60  # more matches than a search page holds


@pytest.fixture
def log_root(tmp_path: Path) -> Path:
    """A small log root: one app log, one folder with a postgres log, and a 60-line worker log."""
    root = tmp_path / "logs"
    (root / "db").mkdir(parents=True)
    (root / "app.log").write_text("\n".join(APP_LINES) + "\n", encoding="utf-8", newline="\n")
    (root / "db" / "postgres.log").write_text(
        "2026-01-15 10:00:00.000 UTC [10] LOG:  checkpoint complete\n"
        "2026-01-15 10:00:05.000 UTC [10] ERROR:  deadlock detected\n",
        encoding="utf-8",
        newline="\n",
    )
    (root / "worker.log").write_text(
        "".join(
            f"2026-01-15T11:{n // 60:02d}:{n % 60:02d}.000Z INFO worker job {n} done\n"
            for n in range(WORKER_JOBS)
        ),
        encoding="utf-8",
        newline="\n",
    )
    return root.resolve()


@pytest.fixture
def reports_dir(tmp_path: Path) -> Path:
    return tmp_path / "reports"


@pytest.fixture
def server(log_root: Path, reports_dir: Path) -> FastMCP:
    """The server as `log-triage --root <log_root> --reports <reports_dir>` builds it."""
    return build_server(log_root, reports_dir.resolve())


@pytest_asyncio.fixture
async def client(server: FastMCP):
    """An in-process MCP client connected to `server`."""
    async with Client(server) as connected:
        yield connected

# ----------------------------------------------------------------- the s3_logs corpus

REPO = Path(__file__).resolve().parents[2]
S3_LOGS = REPO / "s3_logs"


@pytest.fixture(scope="session")
def corpus() -> Path:
    if not S3_LOGS.is_dir():
        pytest.skip("s3_logs/ is not here")
    return S3_LOGS


@pytest_asyncio.fixture
async def corpus_client(corpus: Path, tmp_path: Path):
    """An in-process client on a server whose log root is s3_logs/."""
    async with Client(build_server(corpus.resolve(), (tmp_path / "reports").resolve())) as connected:
        yield connected


# ----------------------------------------------------------------- telemetry

_EXPORTER = InMemorySpanExporter()
_PROVIDER = TracerProvider()
_PROVIDER.add_span_processor(SimpleSpanProcessor(_EXPORTER))


@pytest.fixture
def spans(monkeypatch) -> InMemorySpanExporter:
    """Telemetry on for this test, with every ended span kept in memory.

    OpenTelemetry takes one global tracer provider per process, so it is installed once; each test
    only switches the server's telemetry on for its own run. The in-process client is the MCP
    SDK's, which opens a CLIENT span of its own and puts it into `_meta`. That span is silenced,
    so the client sends exactly the `_meta` a test gives it, as a client without tracing does.
    """
    if not isinstance(trace.get_tracer_provider(), TracerProvider):
        trace.set_tracer_provider(_PROVIDER)
    assert trace.get_tracer_provider() is _PROVIDER, "another tracer provider is installed"
    monkeypatch.setattr(telemetry, "_provider", _PROVIDER)
    monkeypatch.setattr(mcp.shared._otel, "_tracer", trace.NoOpTracer())
    _EXPORTER.clear()
    yield _EXPORTER
    _EXPORTER.clear()
