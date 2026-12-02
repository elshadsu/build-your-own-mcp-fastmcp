"""The seven grouping steps and group_id of docs/log-formats.md, Message groups."""
from __future__ import annotations

import pytest

from logtriage.logs.groups import group_id, pattern_of

# The worked examples of the specification: (format, level, message, pattern, group_id).
WORKED = [
    ("app", "error", "charge failed order=A-1042 amount=19.99 client=192.0.2.10 trace=3f2a9c1e7b6d4a58",
     "charge failed order=A-<n> amount=<n> client=<ip> trace=<hex>", "6ca6f297d79f"),
    ("app", "info", "session 0b7c4f5e-2d1a-4c3b-9e8f-7a6b5c4d3e2f expired after 1800s",
     "session <uuid> expired after <n>s", "c135c047cc96"),
    ("nginx-error", "error", "upstream 192.0.2.10:8080 timed out (110: Connection timed out)",
     "upstream <ip> timed out (<n>: Connection timed out)", "e0621a880600"),
    ("app", "warning", "cache key a1b2c3d4 missed, key a1b2c3 kept",
     "cache key <hex> missed, key a<n>b<n>c<n> kept", "0878c8c9a550"),
    ("app", "info", "worker v2.10.3 started in 0.25s", "worker v<n>.<n> started in <n>s", "b44973b52fca"),
    ("nginx-access", "error", "GET /catalog/items 502", "GET /catalog/items <n>", "05b889816843"),
    ("syslog", "unknown", "sshd: Accepted publickey for deploy from 192.0.2.10 port 50122 ssh2",
     "sshd: Accepted publickey for deploy from <ip> port <n> ssh<n>", "a70ece346610"),
    ("redis", "unknown", "1:signal-handler (1768471452) Received SIGINT scheduling shutdown...",
     "<n>:signal-handler (<hex>) Received SIGINT scheduling shutdown...", "630d35dd7e9d"),
    ("gotest", "unknown", "cart_test.go:42: expected 200, got 404",
     "cart_test.go:<n>: expected <n>, got <n>", "3a2fb9037cde"),
]


@pytest.mark.parametrize("fmt, level, message, pattern, expected_id", WORKED,
                         ids=[f"{w[0]}-{w[1]}-{i}" for i, w in enumerate(WORKED)])
def test_the_worked_examples(fmt, level, message, pattern, expected_id):
    assert pattern_of(message) == pattern
    assert group_id(fmt, level, pattern) == expected_id


def test_a_uuid_is_replaced_before_its_digits_are_numbers():
    assert pattern_of("order 7f3a9c2e-1b4d-4e8a-9c3f-2d1e6b7a8c90") == "order <uuid>"


def test_an_address_takes_its_port_with_it():
    assert pattern_of("from 192.0.2.10:44321 ok") == "from <ip> ok"


def test_hex_needs_eight_characters_between_word_boundaries():
    assert pattern_of("deadbeefcafe 0xDEADBEEF abc12345") == "<hex> <n>xDEADBEEF <hex>"


def test_a_ten_digit_number_is_hex_before_it_is_a_number():
    assert pattern_of("pid 1768471452 up") == "pid <hex> up"


def test_a_version_number_becomes_two_numbers():
    assert pattern_of("v2.10.3") == "v<n>.<n>"


def test_runs_of_whitespace_become_one_space_and_the_ends_are_trimmed():
    assert pattern_of("  charge \t\n failed  ") == "charge failed"


def test_the_message_is_cut_to_1000_characters_and_the_pattern_to_200():
    assert pattern_of("a " + "x" * 2000) == ("a " + "x" * 998)[:200]
    assert len(pattern_of("x" * 5000)) == 200


def test_the_cuts_count_code_points_not_bytes():
    assert len(pattern_of("\u043c" * 500)) == 200


def test_the_group_id_depends_on_format_and_level():
    one = group_id("app", "error", "same pattern")
    assert one != group_id("app", "warning", "same pattern")
    assert one != group_id("php-fpm", "error", "same pattern")
    assert len(one) == 12 and one == one.lower()
