"""Read spans: one INTERNAL `logtriage.read` span per opened decompressed reader, with the work
counters of CONTRACT.md, Read spans, as children of the request span."""
from __future__ import annotations

import gzip
from pathlib import Path

import pytest
from opentelemetry.trace import SpanKind

from logtriage.logs.reader import _READ_SIZE, UnreadableFile, count_lines, file_format, iter_raw_lines

COUNTERS = {"logtriage.files", "logtriage.bytes", "logtriage.lines"}


def records(data: bytes) -> int:
    """Newline records in data, counting a final nonempty unterminated one."""
    return data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)


def reads(exporter) -> list:
    found = [s for s in exporter.get_finished_spans() if s.name == "logtriage.read"]
    for span in found:
        assert span.kind is SpanKind.INTERNAL
        assert set(span.attributes) == COUNTERS, "a read span carries the counters and nothing else"
        assert span.attributes["logtriage.files"] == 1
    return found


def counters(span) -> tuple[int, int]:
    return span.attributes["logtriage.bytes"], span.attributes["logtriage.lines"]


def write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(gzip.compress(data, mtime=0) if name.endswith(".gz") else data)
    return path


# ----------------------------------------------------------------- the counters of one reader


@pytest.mark.parametrize("name", ["plain.log", "packed.log.gz"])
@pytest.mark.parametrize(
    "data, lines",
    [
        (b"one\ntwo\n", 2),
        (b"one\ntwo", 2),  # a final nonempty unterminated record counts
        (b"one\r\n\r\ntwo\r\n", 3),  # an empty line is a record; \r is just a byte
        (b"", 0),
    ],
    ids=["terminated", "unterminated", "crlf-and-empty", "empty"],
)
def test_a_full_read_counts_every_decompressed_byte_and_record(tmp_path, spans, name, data, lines):
    path = write(tmp_path, name, data)
    list(iter_raw_lines(path))
    (span,) = reads(spans)
    assert counters(span) == (len(data), lines)


@pytest.mark.parametrize("name", ["plain.log", "packed.log.gz"])
def test_each_open_is_its_own_read_and_detection_counts(tmp_path, spans, name):
    data = b"2040-01-01T00:00:00.000Z INFO worker ready\n" * 3
    path = write(tmp_path, name, data)
    assert file_format(path) == "app"
    assert count_lines(path) == 3
    assert [counters(s) for s in reads(spans)] == [(len(data), 3), (len(data), 3)]


def test_a_partial_read_counts_its_read_ahead_and_the_record_it_stopped_inside(tmp_path, spans):
    # 7-byte records, so the first buffered read ends inside a record.
    data = b"".join(b"%06d\n" % i for i in range(30_000))
    assert len(data) > _READ_SIZE and _READ_SIZE % 7
    path = write(tmp_path, "big.log", data)
    file_format(path)  # detection takes 50 lines and stops
    (span,) = reads(spans)
    read, lines = counters(span)
    assert read == _READ_SIZE
    assert lines == records(data[:read]) == _READ_SIZE // 7 + 1


def test_a_partial_gzip_read_counts_what_the_decompressor_returned(tmp_path, spans):
    data = b"".join(b"%06d\n" % i for i in range(30_000))
    path = write(tmp_path, "big.log.gz", data)
    file_format(path)
    (span,) = reads(spans)
    read, lines = counters(span)
    assert 0 < read < len(data)
    assert lines == records(data[:read])


def test_a_read_that_fails_counts_up_to_the_failure(tmp_path, spans):
    data = b"".join(b"%06d\n" % i for i in range(30_000))
    packed = gzip.compress(data, mtime=0)
    path = tmp_path / "cut.log.gz"
    path.write_bytes(packed[: len(packed) // 2])  # a stream that ends early
    with pytest.raises(UnreadableFile):
        list(iter_raw_lines(path))
    (span,) = reads(spans)
    read, lines = counters(span)
    assert 0 < read < len(data)
    assert lines == records(data[:read])
    assert span.status.description is None and list(span.events) == []


# ----------------------------------------------------------------- through the tools


def children(spans, request) -> list:
    return [s for s in reads(spans) if s.parent is not None and s.parent.span_id == request.context.span_id]


def request_span(spans, name: str):
    (found,) = [s for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER and s.name == name]
    return found


@pytest.fixture
def two_files(log_root: Path) -> tuple[Path, bytes]:
    """A folder with the same small app log as plain text and as gzip."""
    data = b"2040-01-01T00:00:00.000Z ERROR worker request 1 failed\n2040-01-01T00:00:01.000Z INFO worker ready\n"
    folder = log_root / "pair"
    folder.mkdir()
    (folder / "alpha.log").write_bytes(data)
    (folder / "beta.log.gz").write_bytes(gzip.compress(data, mtime=0))
    return folder, data


async def test_a_summary_reads_each_file_for_detection_and_once_for_content(client, spans, two_files):
    _, data = two_files
    scan = (await client.call_tool("summarize_logs", {"path": "pair", "min_level": "any"})).structured_content
    assert scan["files_scanned"] == 2 and scan["lines_scanned"] == 4
    request = request_span(spans, "tools/call summarize_logs")
    found = children(spans, request)
    assert len(found) == 4
    assert all(s.context.trace_id == request.context.trace_id for s in found)
    assert sum(counters(s)[0] for s in found) == 4 * len(data)
    assert sum(counters(s)[1] for s in found) == 8


async def test_a_stored_scan_rereads_only_the_files_of_the_group(client, spans, two_files):
    other = b"2040-01-01T00:00:02.000Z WARN other thing\n"
    (two_files[0] / "gamma.log").write_bytes(other)
    scan = (await client.call_tool("summarize_logs", {"path": "pair", "min_level": "warning"})).structured_content
    warn = next(g for g in scan["groups"] if g["level"] == "warning")
    spans.clear()
    await client.call_tool("group_lines", {"scan_id": scan["scan_id"], "group_id": warn["group_id"]})
    found = children(spans, request_span(spans, "tools/call group_lines"))
    assert [counters(s) for s in found] == [(len(other), 1)], "only gamma.log, read once, holds the group"


async def test_a_refused_path_and_a_folder_listing_without_files_open_no_reader(client, spans, log_root):
    (log_root / "empty").mkdir()
    await client.call_tool("read_lines", {"path": "../outside.log", "line": 1}, raise_on_error=False)
    await client.call_tool("summarize_logs", {"path": "empty"})
    assert reads(spans) == []


async def test_saving_a_finding_reads_its_evidence(client, spans):
    finding = {
        "title": "Charges failed", "severity": "low", "summary": "A finding.",
        "evidence": [{"file": "app.log", "line": 2, "note": "a failed charge"}],
    }
    await client.call_tool("save_finding", finding)
    assert children(spans, request_span(spans, "tools/call save_finding"))


async def test_read_spans_hold_no_path_or_content(client, spans, two_files):
    await client.call_tool("search_logs", {"path": "pair", "pattern": "failed"})
    dumped = " ".join(s.to_json() for s in reads(spans))
    for text in ("pair", "alpha", "beta", "worker", "failed"):
        assert text not in dumped
