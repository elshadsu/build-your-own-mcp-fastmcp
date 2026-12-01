"""Format detection and the nine log formats, as specified in docs/log-formats.md."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Iterable, Literal, NamedTuple

FormatName = Literal[
    "app",
    "nginx-access",
    "nginx-error",
    "php-fpm",
    "postgres",
    "redis",
    "syslog",
    "pytest",
    "gotest",
    "unknown",
]

# The order of the table in the specification; a tie in detection goes to the first.
FORMATS: tuple[str, ...] = (
    "app",
    "nginx-access",
    "nginx-error",
    "php-fpm",
    "postgres",
    "redis",
    "syslog",
    "pytest",
    "gotest",
)
UNKNOWN = "unknown"

LEVELS: tuple[str, ...] = ("unknown", "debug", "info", "warning", "error", "critical")
LEVEL_RANK: dict[str, int] = {name: rank for name, rank in zip(LEVELS, range(len(LEVELS)))}

TRIM = " \t\n\r\f\v"
SNIFF_LINES = 50
UTC = timezone.utc

MONTHS = {
    name: number
    for number, name in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1
    )
}


def _re(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.ASCII)


# ---------------------------------------------------------------- times


def make_time(
    year: int,
    month: int,
    day: int,
    hour: int = 0,
    minute: int = 0,
    second: int = 0,
    sign: int = 1,
    off_hour: int = 0,
    off_minute: int = 0,
) -> datetime | None:
    """A real UTC time from local fields and an offset, or None when it is impossible."""
    if off_hour > 23 or off_minute > 59:
        return None
    try:
        local = datetime(year, month, day, hour, minute, second)
        return (local - sign * timedelta(hours=off_hour, minutes=off_minute)).replace(tzinfo=UTC)
    except (ValueError, OverflowError):
        return None


def format_time(value: datetime) -> str:
    """The output format: YYYY-MM-DDTHH:MM:SSZ, UTC."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


_TIME_ARG = _re(
    r"(\d{4})-(\d{2})-(\d{2})"
    r"(?:T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(Z|[+-]\d{2}:\d{2})?)?"
)


def parse_time_text(text: str) -> datetime | None:
    """Read a `since`/`until` value or a run header time. None when it does not read."""
    match = _TIME_ARG.fullmatch(text)
    if not match:
        return None
    year, month, day, hour, minute, second, zone = match.groups()
    sign, off_hour, off_minute = 1, 0, 0
    if zone and zone != "Z":
        sign = -1 if zone[0] == "-" else 1
        off_hour, off_minute = int(zone[1:3]), int(zone[4:6])
    return make_time(
        int(year),
        int(month),
        int(day),
        int(hour or 0),
        int(minute or 0),
        int(second or 0),
        sign,
        off_hour,
        off_minute,
    )


# ---------------------------------------------------------------- shapes
# Each pattern is the format's sniff pattern with capture groups added; the language
# they match is the one in the specification.

APP = _re(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\.\d+Z (DEBUG|INFO|WARN|ERROR|FATAL) \S+ "
)
NGINX_ACCESS = _re(
    r"^\S+ \S+ \S+ \[(\d{2})/([A-Z][a-z]{2})/(\d{4}):(\d{2}):(\d{2}):(\d{2}) ([+-])(\d{2})(\d{2})\] \""
)
NGINX_ERROR = _re(r"^(\d{4})/(\d{2})/(\d{2}) (\d{2}):(\d{2}):(\d{2}) \[([a-z]+)\] \d+#\d+: ")
PHP_FPM = _re(r"^\[(\d{2})-([A-Z][a-z]{2})-(\d{4}) (\d{2}):(\d{2}):(\d{2})\] ([A-Z]+): ")
POSTGRES = _re(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})\.\d+ UTC \[\d+\] ([A-Z0-9]+): ")
REDIS = _re(
    r"^\d+:[XCSM] (\d{2}) ([A-Z][a-z]{2}) (\d{4}) (\d{2}):(\d{2}):(\d{2})\.\d+ ([.\-*#]) "
)
SYSLOG = _re(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\.\d+([+-])(\d{2}):(\d{2}) (\S+) ([^\s:]+): "
)
PYTEST = _re(r"^=== run \S+ ===$|::\S* (PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)")
GOTEST = _re(r"^=== run \S+ ===$|^\s*(--- (PASS|FAIL|SKIP):|=== (RUN|PAUSE|CONT) )")

SNIFF: dict[str, re.Pattern[str]] = {
    "app": APP,
    "nginx-access": NGINX_ACCESS,
    "nginx-error": NGINX_ERROR,
    "php-fpm": PHP_FPM,
    "postgres": POSTGRES,
    "redis": REDIS,
    "syslog": SYSLOG,
    "pytest": PYTEST,
    "gotest": GOTEST,
}


def detect_format(lines: Iterable[str]) -> str:
    """The format of a file from its lines: the first 50 non-empty ones decide."""
    sample: list[str] = []
    for line in lines:
        if line:
            sample.append(line)
            if len(sample) == SNIFF_LINES:
                break
    best, best_count = UNKNOWN, 0
    for name in FORMATS:
        pattern = SNIFF[name]
        count = sum(1 for line in sample if pattern.search(line))
        if count > best_count:
            best, best_count = name, count
    return best


# ---------------------------------------------------------------- parsing


class Parsed(NamedTuple):
    time: datetime | None
    level: str
    message: str


_APP_LEVELS = {"FATAL": "critical", "ERROR": "error", "WARN": "warning", "INFO": "info", "DEBUG": "debug"}
_NGINX_ERROR_LEVELS = {
    "emerg": "critical",
    "alert": "critical",
    "crit": "critical",
    "error": "error",
    "warn": "warning",
    "notice": "info",
    "info": "info",
    "debug": "debug",
}
_PHP_LEVELS = {
    "ALERT": "critical",
    "ERROR": "error",
    "WARNING": "warning",
    "NOTICE": "info",
    "DEBUG": "debug",
}
_POSTGRES_LEVELS = {
    "PANIC": "critical",
    "FATAL": "critical",
    "ERROR": "error",
    "WARNING": "warning",
    "LOG": "info",
    "INFO": "info",
    "NOTICE": "info",
    **{f"DEBUG{n}": "debug" for n in range(1, 6)},
}
_POSTGRES_FOLLOW_UP = {"DETAIL", "HINT", "STATEMENT", "CONTEXT", "QUERY", "LOCATION"}
_REDIS_LEVELS = {"#": "warning", "*": "info", "-": "debug", ".": "debug"}

_RUN_HEADER = _re(r"=== run (\S+) ===")
_NGINX_STATUS = _re(r" (\d{3})(?= |$)")
_NGINX_CONNECTION = _re(r"^\*\d+ ")
_SYSLOG_PID = _re(r"\[\d+\]$")
_PYTEST_RESULT = _re(r"::\S* (PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)")
_GO_FAIL = _re(r"^\s*--- FAIL:")
_GO_OK = _re(r"^\s*--- (PASS|SKIP):")
_GO_DEBUG = _re(r"^\s*=== (RUN|PAUSE|CONT) ")


def _plain(line: str) -> Parsed:
    """A line without its format's shape: unknown level, no time, the trimmed line."""
    return Parsed(None, "unknown", line.strip(TRIM))


class Parser:
    """Reads the lines of one file in order. Postgres follow-up lines need the previous level."""

    def __init__(self, format_name: str) -> None:
        self.format = format_name
        self._previous_level = "unknown"
        self._read = getattr(self, "_" + format_name.replace("-", "_"), None) or _plain_reader

    def parse(self, line: str) -> Parsed:
        parsed = self._read(line)
        self._previous_level = parsed.level
        return parsed

    # -- the formats

    def _app(self, line: str) -> Parsed:
        m = APP.search(line)
        if not m:
            return _plain(line)
        y, mo, d, h, mi, s, word = m.groups()
        time = make_time(int(y), int(mo), int(d), int(h), int(mi), int(s))
        return Parsed(time, _APP_LEVELS[word], line[m.end() :])

    def _nginx_access(self, line: str) -> Parsed:
        m = NGINX_ACCESS.search(line)
        if not m:
            return _plain(line)
        start = line.index('"')
        end = line.find('"', start + 1)
        if end < 0:
            return _plain(line)
        status_match = _NGINX_STATUS.match(line, end + 1)
        if not status_match:
            return _plain(line)
        status = status_match.group(1)
        dd, mon, yyyy, h, mi, s, sign, oh, om = m.groups()
        time = None
        if mon in MONTHS:
            time = make_time(
                int(yyyy), MONTHS[mon], int(dd), int(h), int(mi), int(s),
                -1 if sign == "-" else 1, int(oh), int(om),
            )
        code = int(status)
        level = "error" if code >= 500 else "warning" if code >= 400 else "info"
        parts = line[start + 1 : end].split(" ")
        if len(parts) == 3:
            message = f"{parts[0]} {parts[1].split('?', 1)[0]} {status}"
        else:
            message = f"- - {status}"
        return Parsed(time, level, message)

    def _nginx_error(self, line: str) -> Parsed:
        m = NGINX_ERROR.search(line)
        if not m:
            return _plain(line)
        y, mo, d, h, mi, s, word = m.groups()
        time = make_time(int(y), int(mo), int(d), int(h), int(mi), int(s))
        message = _NGINX_CONNECTION.sub("", line[m.end() :])
        return Parsed(time, _NGINX_ERROR_LEVELS.get(word, "unknown"), message)

    def _php_fpm(self, line: str) -> Parsed:
        m = PHP_FPM.search(line)
        if not m:
            return _plain(line)
        d, mon, y, h, mi, s, word = m.groups()
        time = make_time(int(y), MONTHS[mon], int(d), int(h), int(mi), int(s)) if mon in MONTHS else None
        return Parsed(time, _PHP_LEVELS.get(word, "unknown"), line[m.end() :])

    def _postgres(self, line: str) -> Parsed:
        m = POSTGRES.search(line)
        if not m:
            return _plain(line)
        y, mo, d, h, mi, s, word = m.groups()
        time = make_time(int(y), int(mo), int(d), int(h), int(mi), int(s))
        if word in _POSTGRES_FOLLOW_UP:
            level = self._previous_level
        else:
            level = _POSTGRES_LEVELS.get(word, "unknown")
        return Parsed(time, level, line[m.end() :].lstrip(" "))

    def _redis(self, line: str) -> Parsed:
        m = REDIS.search(line)
        if not m:
            return _plain(line)
        d, mon, y, h, mi, s, mark = m.groups()
        time = make_time(int(y), MONTHS[mon], int(d), int(h), int(mi), int(s)) if mon in MONTHS else None
        return Parsed(time, _REDIS_LEVELS[mark], line[m.end() :])

    def _syslog(self, line: str) -> Parsed:
        m = SYSLOG.search(line)
        if not m:
            return _plain(line)
        y, mo, d, h, mi, s, sign, oh, om, _host, program = m.groups()
        time = make_time(
            int(y), int(mo), int(d), int(h), int(mi), int(s), -1 if sign == "-" else 1, int(oh), int(om)
        )
        program = _SYSLOG_PID.sub("", program)
        return Parsed(time, "unknown", f"{program}: {line[m.end():]}")

    def _pytest(self, line: str) -> Parsed:
        header = self._run_header(line)
        if header is not None:
            return header
        message = line.strip(TRIM)
        result = _PYTEST_RESULT.search(line)
        word = result.group(1) if result else None
        if word in ("FAILED", "ERROR") or line.startswith(("FAILED ", "ERROR ")):
            return Parsed(None, "error", message)
        if word in ("PASSED", "SKIPPED", "XFAIL", "XPASS"):
            return Parsed(None, "info", message)
        return Parsed(None, "unknown", message)

    def _gotest(self, line: str) -> Parsed:
        header = self._run_header(line)
        if header is not None:
            return header
        message = line.strip(TRIM)
        if _GO_FAIL.search(line) or line.startswith("FAIL"):
            return Parsed(None, "error", message)
        if _GO_OK.search(line) or line.startswith("ok "):
            return Parsed(None, "info", message)
        if _GO_DEBUG.search(line):
            return Parsed(None, "debug", message)
        return Parsed(None, "unknown", message)

    @staticmethod
    def _run_header(line: str) -> Parsed | None:
        m = _RUN_HEADER.fullmatch(line)
        if not m:
            return None
        return Parsed(parse_time_text(m.group(1)), "info", line.strip(TRIM))


def _plain_reader(line: str) -> Parsed:
    return _plain(line)
