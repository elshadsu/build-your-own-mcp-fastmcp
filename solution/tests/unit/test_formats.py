"""The nine formats of docs/log-formats.md, on the edge cases of 3-testing-and-debugging/tricky-cases.md.

Each case is one small file. The lines are read in order, so an untimed line takes a neighbour's
time and a postgres follow-up line takes the level of the line before it. A row is
(time, level, message, pattern, group_id) after the untimed lines are filled in.
"""
from __future__ import annotations

import pytest

TAB = "\t"
CYRILLIC = "\u043f\u0440\u0438\u0432\u0435\u0442 42 \u043c\u0438\u0440"  # "привет 42 мир"
CYRILLIC_PATTERN = "\u043f\u0440\u0438\u0432\u0435\u0442 <n> \u043c\u0438\u0440"

CASES = {
    "app": (
        "billing.log",
        [
            "2026-01-15T10:04:12.345Z WARN billing retry 3 of 5 for order 7f3a9c2e-1b4d-4e8a-9c3f-2d1e6b7a8c90 from 192.0.2.10:44321",
            f"2026-01-15T10:04:13.999Z ERROR billing   charge   failed{TAB}for  client 0xDEADBEEF hash deadbeefcafe",
            "2026-01-15T10:04:14.500Z TRACE billing an unlisted level word",
            f"2026-01-15T10:04:15.000Z INFO greeter {CYRILLIC}",
            "2026-01-15T10:04:16.000Z INFO db slow query " + "x" * 1100,
        ],
        [
            ("2026-01-15T10:04:12Z", "warning",
             "retry 3 of 5 for order 7f3a9c2e-1b4d-4e8a-9c3f-2d1e6b7a8c90 from 192.0.2.10:44321",
             "retry <n> of <n> for order <uuid> from <ip>", "33ddc1fe54a2"),
            ("2026-01-15T10:04:13Z", "error",
             f"  charge   failed{TAB}for  client 0xDEADBEEF hash deadbeefcafe",
             "charge failed for client <n>xDEADBEEF hash <hex>", "d288f6427fda"),
            ("2026-01-15T10:04:13Z", "unknown",
             "2026-01-15T10:04:14.500Z TRACE billing an unlisted level word",
             "<n>-<n>-<n>T<n>:<n>:<n>Z TRACE billing an unlisted level word", "d0dead41d05f"),
            ("2026-01-15T10:04:15Z", "info", CYRILLIC, CYRILLIC_PATTERN, "01529d0da3e4"),
            ("2026-01-15T10:04:16Z", "info", "slow query " + "x" * 1100,
             "slow query " + "x" * 189, "d4c2c0861519"),
        ],
    ),
    "nginx-access": (
        "access.log",
        [
            '192.0.2.10 - - [15/Jan/2026:10:04:12 +0100] "GET /catalog?page=2 HTTP/1.1" 200 512 "-" "curl/8.5.0"',
            r'192.0.2.10 - - [15/Jan/2026:10:04:13 -0130] "\x16\x03" 400 150 "-" "-"',
            '192.0.2.10 - - [15/Jan/2026:10:04:14 +0000] "GET /health HTTP/1.1" 503',
        ],
        [
            ("2026-01-15T09:04:12Z", "info", "GET /catalog 200", "GET /catalog <n>", "538e4c29e569"),
            ("2026-01-15T11:34:13Z", "warning", "- - 400", "- - <n>", "bfa0a90ef849"),
            ("2026-01-15T10:04:14Z", "error", "GET /health 503", "GET /health <n>", "3c46eed710c6"),
        ],
    ),
    "nginx-error": (
        "error.log",
        [
            "2026/01/15 10:04:12 [warn] 41#41: *7 an upstream response is buffered to a temporary file",
            "2026/01/15 10:04:13 [emerg] 41#41: bind() to 0.0.0.0:80 failed (98: Address already in use)",
        ],
        [
            ("2026-01-15T10:04:12Z", "warning", "an upstream response is buffered to a temporary file",
             "an upstream response is buffered to a temporary file", "3bd48ce6310b"),
            ("2026-01-15T10:04:13Z", "critical", "bind() to 0.0.0.0:80 failed (98: Address already in use)",
             "bind() to <ip> failed (<n>: Address already in use)", "83140bb4d9a8"),
        ],
    ),
    "php-fpm": (
        "php.log",
        [
            "[15-Jan-2026 10:04:12] NOTICE: fpm is running, pid 38",
            "[31-Feb-2026 10:04:13] WARNING: [pool www] seems busy",
        ],
        [
            ("2026-01-15T10:04:12Z", "info", "fpm is running, pid 38",
             "fpm is running, pid <n>", "62b09c437369"),
            ("2026-01-15T10:04:12Z", "warning", "[pool www] seems busy",
             "[pool www] seems busy", "ceb290c77a90"),
        ],
    ),
    "postgres": (
        "postgres.log",
        [
            "2026-01-15 10:04:12.345 UTC [2231] DETAIL:  a detail line with nothing before it",
            "2026-01-15 10:04:13.000 UTC [2231] ERROR:  deadlock detected",
            "2026-01-15 10:04:13.000 UTC [2231] HINT:  See server log for query details.",
            "2026-01-15 10:04:14.000 UTC [2232] LOG:  checkpoint complete",
        ],
        [
            ("2026-01-15T10:04:12Z", "unknown", "a detail line with nothing before it",
             "a detail line with nothing before it", "2373ca066fb5"),
            ("2026-01-15T10:04:13Z", "error", "deadlock detected", "deadlock detected", "5025cead45e0"),
            ("2026-01-15T10:04:13Z", "error", "See server log for query details.",
             "See server log for query details.", "8bd7e7583a2f"),
            ("2026-01-15T10:04:14Z", "info", "checkpoint complete", "checkpoint complete", "2ccd5fdc5598"),
        ],
    ),
    "redis": (
        "redis.log",
        [
            "1:signal-handler (1768471452) Received SIGTERM scheduling shutdown...",
            "1:M 15 Jan 2026 10:04:12.345 - Accepted 192.0.2.10:50000",
            "1:M 15 Jan 2026 10:04:13.001 * Background saving started by pid 41",
        ],
        [
            ("2026-01-15T10:04:12Z", "unknown",
             "1:signal-handler (1768471452) Received SIGTERM scheduling shutdown...",
             "<n>:signal-handler (<hex>) Received SIGTERM scheduling shutdown...", "8b846eee8129"),
            ("2026-01-15T10:04:12Z", "debug", "Accepted 192.0.2.10:50000", "Accepted <ip>", "6df934109198"),
            ("2026-01-15T10:04:13Z", "info", "Background saving started by pid 41",
             "Background saving started by pid <n>", "7bfaf9d86945"),
        ],
    ),
    "syslog": (
        "syslog.log",
        [
            "2026-01-15T10:04:12.5-05:30 myhost cron[7][8]: job started",
            "2026-01-15T10:04:13.000000+00:00 myhost sshd[812]: Connection closed by 192.0.2.10 port 50122",
        ],
        [
            ("2026-01-15T15:34:12Z", "unknown", "cron[7]: job started",
             "cron[<n>]: job started", "775320fb57ef"),
            ("2026-01-15T10:04:13Z", "unknown", "sshd: Connection closed by 192.0.2.10 port 50122",
             "sshd: Connection closed by <ip> port <n>", "504577a36b8a"),
        ],
    ),
    "pytest": (
        "pytest.log",
        [
            "=== run 2026-01-15T10:00Z ===",
            "tests/test_cart.py::test_add PASSED",
            "FAILED tests/test_cart.py::test_remove PASSED",
            "   FAILED tests/test_cart.py::test_indented - not a result at the start",
            "tests/test_cart.py::test_skip SKIPPED (no network)",
        ],
        [
            ("2026-01-15T10:00:00Z", "info", "=== run 2026-01-15T10:00Z ===",
             "=== run <n>-<n>-<n>T<n>:<n>Z ===", "324d505f63ef"),
            ("2026-01-15T10:00:00Z", "info", "tests/test_cart.py::test_add PASSED",
             "tests/test_cart.py::test_add PASSED", "e71a9fe27029"),
            ("2026-01-15T10:00:00Z", "error", "FAILED tests/test_cart.py::test_remove PASSED",
             "FAILED tests/test_cart.py::test_remove PASSED", "59c0ddfa5eaa"),
            ("2026-01-15T10:00:00Z", "unknown",
             "FAILED tests/test_cart.py::test_indented - not a result at the start",
             "FAILED tests/test_cart.py::test_indented - not a result at the start", "b38cf9f35d29"),
            ("2026-01-15T10:00:00Z", "info", "tests/test_cart.py::test_skip SKIPPED (no network)",
             "tests/test_cart.py::test_skip SKIPPED (no network)", "3fda9464f343"),
        ],
    ),
    "gotest": (
        "gotest.log",
        [
            "=== run yesterday ===",
            "=== RUN   TestCart",
            "    --- FAIL: TestCart/add (0.01s)",
            "    FAIL indented is not a result",
            f"ok  {TAB}example.com/shop{TAB}0.004s",
        ],
        [
            (None, "info", "=== run yesterday ===", "=== run yesterday ===", "c8eb13dde41d"),
            (None, "debug", "=== RUN   TestCart", "=== RUN TestCart", "e35e78378e72"),
            (None, "error", "--- FAIL: TestCart/add (0.01s)", "--- FAIL: TestCart/add (<n>s)", "412f338effd7"),
            (None, "unknown", "FAIL indented is not a result", "FAIL indented is not a result", "9553fe86cc51"),
            (None, "info", f"ok  {TAB}example.com/shop{TAB}0.004s", "ok example.com/shop <n>s", "6a3746714853"),
        ],
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_the_format_is_detected_from_the_content(read_log, name):
    filename, lines, _ = CASES[name]
    assert read_log(filename, lines).format == name


@pytest.mark.parametrize("name", CASES)
def test_every_line_has_its_time_level_message_pattern_and_group_id(read_log, name):
    filename, lines, expected = CASES[name]
    rows = read_log(filename, lines).rows
    got = [(r.time, r.level, r.message, r.pattern, r.group_id) for r in rows]
    assert got == expected


def test_a_line_without_the_format_shape_is_unknown_and_borrows_the_time_before_it(read_log):
    rows = read_log("billing.log", CASES["app"][1]).rows
    assert (rows[2].level, rows[2].time) == ("unknown", rows[1].time)
    assert rows[2].message == "2026-01-15T10:04:14.500Z TRACE billing an unlisted level word"


def test_an_impossible_date_leaves_the_line_untimed_but_keeps_its_level(read_log):
    rows = read_log("php.log", CASES["php-fpm"][1]).rows
    assert (rows[1].level, rows[1].time) == ("warning", rows[0].time)


def test_a_postgres_follow_up_line_takes_the_level_of_the_line_before_it(read_log):
    rows = read_log("postgres.log", CASES["postgres"][1]).rows
    assert [r.level for r in rows] == ["unknown", "error", "error", "info"]


def test_a_file_with_no_timed_line_has_no_time_at_all(read_log):
    rows = read_log("gotest.log", CASES["gotest"][1]).rows
    assert {r.time for r in rows} == {None}
