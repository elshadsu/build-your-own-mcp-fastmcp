"""Screening of `path` arguments, as CONTRACT.md, section 2 (Paths) says.

A path is checked where it is built, below the log root. The root itself is resolved once at
startup and may sit under symlinks; only what lies below it is screened here.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from fastmcp.exceptions import ToolError

from logtriage.errors import e1_outside_root, e2_missing


def _is_absolute(path: str) -> bool:
    # "/etc" has no drive on Windows, so os.path.isabs is not enough there.
    return os.path.isabs(path) or path.startswith(("/", "\\")) or bool(os.path.splitdrive(path)[0])


def _parts_below(root: str, path: str) -> list[str] | None:
    """The components of `path` below `root`, with "." and ".." applied; None when it leaves the root."""
    if _is_absolute(path):
        try:
            rel = os.path.relpath(os.path.normpath(path), root)
        except ValueError:  # another drive
            return None
        if rel == ".":
            return []
        parts = rel.split(os.sep)
        return None if parts[0] == ".." else parts
    separators = "/\\" if os.sep == "\\" else "/"
    for separator in separators[1:]:
        path = path.replace(separator, "/")
    parts: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(part)
    return parts


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0))


def screen(root: Path | str, path: str) -> tuple[Path, str]:
    """Resolve a `path` argument under the root: (location, normalized relative path).

    Refused with E1 when the path holds a NUL byte, is absolute and outside the root, has a
    `..` that leaves the root, or passes through a symlink (the file or any folder on the way).
    Refused with E2 when it passes screening and does not exist. Both texts quote `path` as given.
    """
    if "\x00" in path:
        raise ToolError(e1_outside_root(path))
    root_dir = str(root)
    parts = _parts_below(root_dir, path)
    if parts is None:
        raise ToolError(e1_outside_root(path))
    current = root_dir
    for part in parts:
        current = os.path.join(current, part)
        try:
            info = os.lstat(current)
        except OSError:  # missing, not a folder, or a name this system cannot hold
            raise ToolError(e2_missing(path)) from None
        if _is_link(info):
            raise ToolError(e1_outside_root(path))
    return Path(current), "/".join(parts) or "."


def reopen(root: Path | str, relative: str) -> Path:
    """The location of a file found by an earlier scan, screened again now.

    The file and every folder on the way must still be real entries below the root, so a
    replacement symlink is refused (E1) and a file that is gone is E2. The error texts quote the
    relative path the scan stored.
    """
    location, _ = screen(root, relative)
    if not os.path.isfile(location):
        raise ToolError(e1_outside_root(relative))
    return location
