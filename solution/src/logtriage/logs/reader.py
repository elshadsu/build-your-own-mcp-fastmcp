"""Walking the log root and reading plain and .gz files into lines."""

from __future__ import annotations

import gzip
import os
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator

from logtriage.logs.formats import UNKNOWN, Parser, detect_format
from logtriage.paths import screen

MAX_FILE_BYTES = 67_108_864  # 64 MiB, decompressed
MAX_LINE_CHARS = 65_536
_CHUNK = 1 << 20


class UnreadableFile(Exception):
    """A file that cannot be opened or decoded."""


class FileTooLarge(Exception):
    """A file over 64 MiB decompressed."""


@dataclass(frozen=True)
class LogFile:
    path: str  # relative to the root, "/"-separated
    location: Path
    size_bytes: int
    symlink: bool = False  # a symlinked entry met while walking; never followed

    @property
    def compressed(self) -> bool:
        return self.path.endswith(".gz")


@dataclass(frozen=True)
class Line:
    number: int
    text: str
    time: datetime | None
    level: str
    message: str


def resolve_path(root: Path, path: str) -> tuple[Path, str]:
    """Screen a `path` argument under the root: (location, normalized relative path)."""
    return screen(root, path)


def _walk(directory: str, prefix: str, found: list[LogFile]) -> None:
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name.startswith("."):
                continue
            relative = prefix + entry.name
            try:
                if entry.is_symlink() or entry.is_junction():
                    found.append(LogFile(relative, Path(entry.path), 0, symlink=True))
                elif entry.is_dir(follow_symlinks=False):
                    _walk(entry.path, relative + "/", found)
                elif entry.is_file(follow_symlinks=False):
                    size = entry.stat(follow_symlinks=False).st_size
                    found.append(LogFile(relative, Path(entry.path), size))
            except OSError:
                continue


def walk_files(root: Path, path: str = ".") -> list[LogFile]:
    """Every regular file at or below `path`, and every symlinked entry, in byte order of the path.

    A folder is walked without following symlinks: a symlinked file or folder is returned with
    `symlink` set and never entered. Names that start with "." are skipped while walking.
    """
    target, relative = screen(root, path)
    if not target.is_dir():
        return [LogFile(relative, target, target.stat().st_size)]
    found: list[LogFile] = []
    _walk(str(target), "" if relative == "." else relative + "/", found)
    found.sort(key=lambda f: f.path.encode("utf-8", "surrogateescape"))
    return found


def list_files(root: Path, path: str = ".") -> list[LogFile]:
    """The regular files of walk_files; symlinked entries are left out."""
    return [f for f in walk_files(root, path) if not f.symlink]


def iter_raw_lines(location: Path, *, capped: bool = True) -> Iterator[str]:
    """The decoded lines of a file: UTF-8 with replacement, `\\r` before `\\n` dropped, each cut at 65,536.

    A name ending in .gz is decompressed as a stream. Raises UnreadableFile when the file cannot
    be opened or decoded, and FileTooLarge when it holds more than 64 MiB (unless `capped` is
    false, which format detection uses: it reads only the first lines, so no cap applies).
    """
    gz = location.name.endswith(".gz")
    try:
        if capped and not gz and os.stat(location).st_size > MAX_FILE_BYTES:
            raise FileTooLarge
        total = 0
        with (gzip.open if gz else open)(location, "rb") as handle:
            for raw in handle:
                total += len(raw)
                if capped and total > MAX_FILE_BYTES:
                    raise FileTooLarge
                if raw.endswith(b"\n"):
                    raw = raw[:-1]
                    if raw.endswith(b"\r"):
                        raw = raw[:-1]
                yield raw.decode("utf-8", "replace")[:MAX_LINE_CHARS]
    except FileTooLarge:
        raise
    except (EOFError, OSError, zlib.error) as exc:
        raise UnreadableFile from exc


def count_lines(location: Path) -> int:
    """The number of lines of a file, counted the way lines are numbered everywhere."""
    return sum(1 for _ in iter_raw_lines(location))


def ensure_readable(location: Path) -> None:
    """Read a file through without parsing it. Raises UnreadableFile or FileTooLarge.

    A scan calls this first, so a skipped file adds nothing to any count, even one that fails
    halfway through.
    """
    gz = location.name.endswith(".gz")
    try:
        if not gz and os.stat(location).st_size > MAX_FILE_BYTES:
            raise FileTooLarge
        total = 0
        with (gzip.open if gz else open)(location, "rb") as handle:
            while chunk := handle.read(_CHUNK):
                total += len(chunk)
                if total > MAX_FILE_BYTES:
                    raise FileTooLarge
    except FileTooLarge:
        raise
    except (EOFError, OSError, zlib.error) as exc:
        raise UnreadableFile from exc


def detect(location: Path) -> tuple[str, bool]:
    """(format, failed): the detected format, and whether decoding failed within the lines read.

    A failure makes the format `unknown`, as in list_logs; a scan calls it `unreadable`.
    """
    try:
        return detect_format(iter_raw_lines(location, capped=False)), False
    except (UnreadableFile, FileTooLarge, OSError):
        return UNKNOWN, True


def file_format(location: Path) -> str:
    """The detected format of a file; `unknown` when it cannot be read."""
    return detect(location)[0]


def skip_reason(log: LogFile) -> tuple[str, str | None]:
    """(format, reason): the reason a scan skips a file, None when it reads it.

    The order is the contract's: a symlinked entry, then detection (a failure there is
    `unreadable`, an unknown format is `unknown format`), then what is met while reading.
    """
    if log.symlink:
        return UNKNOWN, "symlink"
    fmt, failed = detect(log.location)
    if failed:
        return UNKNOWN, "unreadable"
    if fmt == UNKNOWN:
        return fmt, "unknown format"
    try:
        ensure_readable(log.location)
    except FileTooLarge:
        return fmt, "too large"
    except UnreadableFile:
        return fmt, "unreadable"
    return fmt, None


def read_lines(location: Path, format_name: str) -> Iterator[Line]:
    """The lines of a file with time, level and message.

    A line without a time takes the time of the nearest earlier timed line; lines
    before the first timed line take that line's time. A file with no timed line has none.
    """
    parser = Parser(format_name)
    pending: list[tuple[int, str, str, str]] = []
    current: datetime | None = None
    for number, text in enumerate(iter_raw_lines(location), 1):
        parsed = parser.parse(text)
        if parsed.time is not None:
            current = parsed.time
            for n, t, level, message in pending:
                yield Line(n, t, current, level, message)
            pending.clear()
            yield Line(number, text, current, parsed.level, parsed.message)
        elif current is not None:
            yield Line(number, text, current, parsed.level, parsed.message)
        else:
            pending.append((number, text, parsed.level, parsed.message))
    for n, t, level, message in pending:
        yield Line(n, t, None, level, message)
