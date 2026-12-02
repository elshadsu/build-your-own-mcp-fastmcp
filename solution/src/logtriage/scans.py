"""The scan store: what summarize_logs keeps so later calls can read a scan's groups."""
from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from logtriage.models import SummarizeLogsResult

LOCAL = "local"  # over stdio every call comes from this one caller
MAX_SCANS_PER_CALLER = 20
MAX_LINES_PER_GROUP = 10_000


def new_scan_id() -> str:
    """`s_` and 16 random lowercase hex characters."""
    return "s_" + secrets.token_hex(8)


@dataclass
class StoredGroup:
    pattern: str
    count: int = 0
    # (index into Scan.files, 1-based line number), first lines in scan order, at most 10,000.
    positions: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class Scan:
    scan_id: str
    caller: str
    expires_at: float  # epoch seconds
    request: dict[str, object]  # normalized path, since, until, min_level, limit
    files: list[str]  # relative paths of the files that were read, in scan order
    formats: list[str]  # the detected format of each file in files
    groups: dict[str, StoredGroup]  # group_id -> group, every group at or above min_level
    summary: SummarizeLogsResult


class ScanStore:
    """Scans per caller, each with a lifetime. Safe under concurrent calls."""

    def __init__(self, ttl_seconds: int, clock=time.time) -> None:
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._scans: dict[str, OrderedDict[str, Scan]] = {}

    def now(self) -> float:
        return self._clock()

    def add(self, scan: Scan) -> None:
        """Keep a scan; the caller's 21st scan drops the oldest."""
        with self._lock:
            held = self._scans.setdefault(scan.caller, OrderedDict())
            held[scan.scan_id] = scan
            while len(held) > MAX_SCANS_PER_CALLER:
                held.popitem(last=False)

    def get(self, caller: str, scan_id: str) -> Scan | None:
        """The caller's live scan, or None when it is unknown, expired or another caller's."""
        with self._lock:
            held = self._scans.get(caller, {})
            scan = held.get(scan_id)
            if scan is None:
                return None
            if self._clock() > scan.expires_at:
                del held[scan_id]
                return None
            return scan
