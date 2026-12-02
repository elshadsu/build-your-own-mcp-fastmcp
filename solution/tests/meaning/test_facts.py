"""The reader and the server against 3-testing-and-debugging/facts.json, on the files of s3_logs/.

The per-line facts (counts, own and borrowed times, levels, run headers, lines before the date in
the name, the lines stamped at each window edge) come from the reader. The facts about a scan
(a window's lines, the top groups, the .gz file against its copy) come from the server's tools.

How a fact reads, where facts.json's "about" leaves room:
- `lines_with_own_time` counts lines whose own timestamp the format reads; the others borrow one.
- `first_seen` and `last_seen` are over the own times.
- `lines_before_name_date` and `lines_at_since` / `lines_at_until` count own times too.
- `lines_in_window` counts every line whose time, borrowed or not, is in the window.
"""
from __future__ import annotations

import gzip
import json
import re
import shutil
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path

import pytest
from fastmcp import Client

from logtriage.app import build_server
from logtriage.logs.formats import Parser, format_time, parse_time_text
from logtriage.logs.reader import file_format, iter_raw_lines, read_lines

REPO = Path(__file__).resolve().parents[3]
CORPUS = REPO / "s3_logs"
FACTS_FILE = REPO / "3-testing-and-debugging" / "facts.json"

if not (CORPUS.is_dir() and FACTS_FILE.is_file()):
    pytest.skip("the repository's facts.json and s3_logs/ are not here", allow_module_level=True)

FACTS = json.loads(FACTS_FILE.read_text(encoding="utf-8"))
FILES = FACTS["files"]
IDS = [fact["path"].rsplit("/", 1)[-1] for fact in FILES]
RUN_HEADER = re.compile(r"=== run \S+ ===")


@cache
def read(path: str) -> dict:
    """What the reader makes of one file: format, every line, and the own times."""
    location = CORPUS / path
    fmt = file_format(location)
    parser = Parser(fmt)
    own = [parser.parse(text).time for text in iter_raw_lines(location)]
    return {
        "format": fmt,
        "lines": list(read_lines(location, fmt)),
        "own": [t for t in own if t is not None],
        "raw": list(iter_raw_lines(location)),
    }


def name_date(path: str) -> str:
    return re.search(r"(\d{4}-\d{2}-\d{2})", path.rsplit("/", 1)[-1]).group(1)


def times(values: list[datetime]) -> list[str]:
    return [format_time(v) for v in values]


# ------------------------------------------------------------------ the reader


@pytest.mark.parametrize("fact", FILES, ids=IDS)
def test_the_reader_detects_the_format_and_counts_the_lines(fact):
    got = read(fact["path"])
    assert got["format"] == fact["format"]
    assert len(got["lines"]) == fact["lines"]


@pytest.mark.parametrize("fact", FILES, ids=IDS)
def test_lines_with_their_own_time_and_lines_that_borrow_one(fact):
    got = read(fact["path"])
    assert len(got["own"]) == fact["lines_with_own_time"]
    assert len(got["lines"]) - len(got["own"]) == fact["untimed_lines"]


@pytest.mark.parametrize("fact", FILES, ids=IDS)
def test_the_first_and_last_own_times(fact):
    own = read(fact["path"])["own"]
    assert format_time(min(own)) == fact["first_seen"]
    assert format_time(max(own)) == fact["last_seen"]


@pytest.mark.parametrize("fact", FILES, ids=IDS)
def test_the_level_counts_over_the_whole_file(fact):
    counts = {level: 0 for level in fact["by_level"]}
    for line in read(fact["path"])["lines"]:
        counts[line.level] += 1
    assert counts == fact["by_level"]


@pytest.mark.parametrize("fact", [f for f in FILES if "run_headers" in f],
                         ids=[f["path"].rsplit("/", 1)[-1] for f in FILES if "run_headers" in f])
def test_the_run_headers_of_a_test_log(fact):
    headers = [text for text in read(fact["path"])["raw"] if RUN_HEADER.fullmatch(text)]
    assert len(headers) == fact["run_headers"]
    assert len(set(headers)) == fact["distinct_run_headers"]
    # Every run header is a line with its own time: nothing else in a test log has one.
    assert len(read(fact["path"])["own"]) == fact["lines_with_own_time"]


@pytest.mark.parametrize("fact", FILES, ids=IDS)
def test_the_lines_stamped_before_the_date_in_the_file_name(fact):
    date = name_date(fact["path"])
    before = [t for t in times(read(fact["path"])["own"]) if t[:10] < date]
    assert len(before) == fact["lines_before_name_date"]


@pytest.mark.parametrize("fact", FILES, ids=IDS)
def test_the_lines_stamped_exactly_at_each_edge_of_the_window(fact):
    window = fact["window"]
    own = times(read(fact["path"])["own"])
    assert own.count(window["since"]) == window["lines_at_since"]
    assert own.count(window["until"]) == window["lines_at_until"]
    # The window is between two of the file's own times.
    assert window["since"] in own and window["until"] in own


@pytest.mark.parametrize("fact", FILES, ids=IDS)
def test_the_reader_counts_the_lines_inside_each_window(fact):
    window = fact["window"]
    since, until = parse_time_text(window["since"]), parse_time_text(window["until"])
    inside = [line for line in read(fact["path"])["lines"] if line.time is not None and since <= line.time < until]
    assert len(inside) == window["lines_in_window"]


# ------------------------------------------------------------------ the server's tools


async def scan(client: Client, path: str, **args) -> dict:
    result = await client.call_tool("summarize_logs", {"path": path, "min_level": "any", **args})
    return result.structured_content


@pytest.mark.parametrize("fact", FILES, ids=IDS)
async def test_the_server_counts_the_file_like_the_facts(corpus_client, fact):
    out = await scan(corpus_client, fact["path"])
    assert out["files_scanned"] == 1 and out["skipped"] == []
    assert out["lines_scanned"] == out["lines_in_window"] == fact["lines"]
    assert out["by_level"] == fact["by_level"]
    assert (out["first_seen"], out["last_seen"]) == (fact["first_seen"], fact["last_seen"])


@pytest.mark.parametrize("fact", FILES, ids=IDS)
async def test_the_server_finds_the_top_three_groups(corpus_client, fact):
    out = await scan(corpus_client, fact["path"], limit=3)
    got = [{"group_id": g["group_id"], "count": g["count"]} for g in out["groups"]]
    assert got == fact["top_groups"]


@pytest.mark.parametrize("fact", FILES, ids=IDS)
async def test_the_server_counts_the_lines_in_each_window(corpus_client, fact):
    window = fact["window"]
    out = await scan(corpus_client, fact["path"], since=window["since"], until=window["until"])
    assert out["lines_in_window"] == window["lines_in_window"]
    assert out["lines_scanned"] == fact["lines"]


def plus_one_second(stamp: str) -> str:
    return format_time(parse_time_text(stamp) + timedelta(seconds=1))


def lines_stamped(fact: dict, stamp: str) -> int:
    """The lines of a file whose time, borrowed or not, is exactly `stamp`."""
    at = parse_time_text(stamp)
    return sum(1 for line in read(fact["path"])["lines"] if line.time == at)


@pytest.mark.parametrize("fact", FILES, ids=IDS)
async def test_a_window_keeps_its_since_edge_and_leaves_out_its_until_edge(corpus_client, fact):
    window = fact["window"]
    inside = await scan(corpus_client, fact["path"], since=window["since"], until=window["until"])
    # Moving `until` one second later takes in exactly the lines stamped at `until`.
    later_until = await scan(corpus_client, fact["path"], since=window["since"], until=plus_one_second(window["until"]))
    assert later_until["lines_in_window"] - inside["lines_in_window"] == lines_stamped(fact, window["until"])
    # Moving `since` one second later drops exactly the lines stamped at `since`.
    later_since = await scan(corpus_client, fact["path"], since=plus_one_second(window["since"]), until=window["until"])
    assert inside["lines_in_window"] - later_since["lines_in_window"] == lines_stamped(fact, window["since"])
    assert lines_stamped(fact, window["until"]) >= window["lines_at_until"] >= 1

@pytest.mark.parametrize("path", FACTS["gz_vs_plain"])
async def test_a_gz_file_reads_like_its_decompressed_copy(tmp_path, path):
    root = tmp_path / "logs"
    (root / "gz").mkdir(parents=True)
    (root / "plain").mkdir()
    name = path.rsplit("/", 1)[-1]
    shutil.copyfile(CORPUS / path, root / "gz" / name)
    (root / "plain" / name[: -len(".gz")]).write_bytes(gzip.decompress((CORPUS / path).read_bytes()))
    async with Client(build_server(root.resolve(), (tmp_path / "reports").resolve())) as client:
        results = {}
        for side in ("gz", "plain"):
            out = await scan(client, side, limit=100)
            for group in out["groups"]:
                group.pop("files")
                group["example"].pop("file")
            results[side] = {k: v for k, v in out.items() if k not in {"scan_id", "expires_at", "path"}}
    assert results["gz"] == results["plain"]
    assert results["gz"]["groups"], "the copy must have message groups to compare"
