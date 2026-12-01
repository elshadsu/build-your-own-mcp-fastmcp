"""Walking the log root and reading plain and .gz files into lines."""

from __future__ import annotations

import gzip
import os
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator

from logtriage.logs.formats import Parser, detect_format


class PathOutsideRoot(ValueError):
    """The resolved location of a path is not inside the log root."""


@dataclass(frozen=True)
class LogFile:
    path: str  # relative to the root, "/"-separated
    location: Path
    size_bytes: int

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


def _inside(root: str, target: str) -> str | None:
    """The "/"-separated path of target under root, or None when it is outside."""
    try:
        rel = os.path.relpath(target, root)
    except ValueError:  # another drive
        return None
    if rel == "..":
        return None
    if rel.startswith(".." + os.sep) or os.path.isabs(rel):
        return None
    return "." if rel == "." else rel.replace(os.sep, "/")


def resolve_path(root: Path, path: str) -> tuple[Path, str]:
    """Resolve a `path` argument under the root: (absolute location, normalized relative path).

    Raises PathOutsideRoot when the resolved location is outside the root and
    FileNotFoundError when it does not exist.
    """
    root_real = os.path.realpath(root)
    joined = root_real if path in ("", ".") else os.path.join(root_real, path)
    target = os.path.realpath(joined)
    rel = _inside(root_real, target)
    if rel is None:
        raise PathOutsideRoot(f"path {path!r} is outside the log root")
    if not os.path.exists(target):
        raise FileNotFoundError(f"path {path!r} does not exist under the log root")
    return Path(target), rel


def list_files(root: Path, path: str = ".") -> list[LogFile]:
    """Every regular file at or below `path`, in byte order of the relative path.

    Names that start with "." are skipped while walking a folder.
    """
    root_real = os.path.realpath(root)
    target, rel = resolve_path(root, path)
    if target.is_file():
        return [LogFile(rel, target, target.stat().st_size)]
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [name for name in dirnames if not name.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            if not os.path.isfile(full):
                continue
            if os.path.islink(full) and _inside(root_real, os.path.realpath(full)) is None:
                continue
            found.append(_inside(root_real, full))
    found.sort(key=lambda p: p.encode("utf-8", "surrogateescape"))
    files = []
    for relative in found:
        location = Path(root_real, *relative.split("/"))
        files.append(LogFile(relative, location, location.stat().st_size))
    return files


def iter_raw_lines(location: Path) -> Iterator[str]:
    """The decoded lines of a file: UTF-8 with replacement, `\\r` before `\\n` dropped.

    A name ending in .gz is decompressed as a stream. A damaged gzip ends the lines.
    """
    opener = gzip.open if location.name.endswith(".gz") else open
    with opener(location, "rb") as handle:
        try:
            for raw in handle:
                if raw.endswith(b"\n"):
                    raw = raw[:-1]
                    if raw.endswith(b"\r"):
                        raw = raw[:-1]
                yield raw.decode("utf-8", "replace")
        except (EOFError, OSError, zlib.error):
            if not location.name.endswith(".gz"):
                raise


def file_format(location: Path) -> str:
    """The detected format of a file; `unknown` when it cannot be read."""
    try:
        return detect_format(iter_raw_lines(location))
    except OSError:
        return "unknown"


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
