"""Process-local cache of parsed import files and commit progress.

A 50k-row workbook takes seconds to read and parse; the wizard asks for a
preview, re-previews on every mapping tweak, and then commits the same bytes.
Parsing once per (user, project, file hash) and once per mapping keeps each
step to the work that actually changed.

The cache is only an accelerator: a miss (another worker, expiry, eviction)
re-parses the uploaded bytes, so results never depend on it. Keys include the
user and project so one user's upload is never served to another, and the file
hash is computed from the bytes of the current request, so a hit proves the
bytes are identical.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from app.modules.takeoff import table_import as ti

TTL_SECONDS = 600.0
MAX_ENTRIES = 3
MAX_PARSES_PER_ENTRY = 4
# Cells above this are not worth pinning in memory; such a file just re-parses.
MAX_CACHED_ROWS = 150_000


@dataclass
class _Entry:
    tables: list[ti.SheetTable]
    stamp: float
    parses: dict[str, tuple[ti.ParseResult, str]] = field(default_factory=dict)


_lock = threading.Lock()
_entries: dict[tuple[str, str, str], _Entry] = {}


def mapping_signature(mapping: ti.ImportMapping) -> str:
    return json.dumps(mapping.to_dict(), sort_keys=True, separators=(",", ":"))


def _evict(now: float) -> None:
    for key in [k for k, e in _entries.items() if now - e.stamp > TTL_SECONDS]:
        del _entries[key]
    while len(_entries) > MAX_ENTRIES:
        del _entries[min(_entries, key=lambda k: _entries[k].stamp)]


def get_tables(user: str, project: str, file_sha: str) -> list[ti.SheetTable] | None:
    with _lock:
        entry = _entries.get((user, project, file_sha))
        if entry is None or time.monotonic() - entry.stamp > TTL_SECONDS:
            return None
        entry.stamp = time.monotonic()
        return entry.tables


def put_tables(user: str, project: str, file_sha: str, tables: list[ti.SheetTable]) -> None:
    if sum(len(t.rows) for t in tables) > MAX_CACHED_ROWS:
        return
    now = time.monotonic()
    with _lock:
        _entries[(user, project, file_sha)] = _Entry(tables=tables, stamp=now)
        _evict(now)


def get_parse(user: str, project: str, file_sha: str, sheet: str, signature: str) -> tuple[ti.ParseResult, str] | None:
    with _lock:
        entry = _entries.get((user, project, file_sha))
        if entry is None:
            return None
        return entry.parses.get(f"{sheet}|{signature}")


def put_parse(
    user: str, project: str, file_sha: str, sheet: str, signature: str, result: ti.ParseResult, digest: str
) -> None:
    with _lock:
        entry = _entries.get((user, project, file_sha))
        if entry is None:
            return
        entry.parses[f"{sheet}|{signature}"] = (result, digest)
        while len(entry.parses) > MAX_PARSES_PER_ENTRY:
            del entry.parses[next(iter(entry.parses))]


def clear() -> None:
    with _lock:
        _entries.clear()
    with _progress_lock:
        _progress.clear()


# ── commit progress ──────────────────────────────────────────────────────

_progress_lock = threading.Lock()
_progress: dict[tuple[str, str], dict[str, Any]] = {}
_MAX_PROGRESS = 64


def set_progress(user: str, job: str, done: int, total: int, state: str = "running") -> None:
    with _progress_lock:
        _progress[(user, job)] = {"done": done, "total": total, "state": state, "at": time.monotonic()}
        if len(_progress) > _MAX_PROGRESS:
            oldest = min(_progress, key=lambda k: _progress[k]["at"])
            del _progress[oldest]


def get_progress(user: str, job: str) -> dict[str, Any] | None:
    with _progress_lock:
        p = _progress.get((user, job))
        return None if p is None else {k: v for k, v in p.items() if k != "at"}
