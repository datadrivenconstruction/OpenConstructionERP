"""Sheet series and numbered versions from uploaded drawing files (pure).

Uploading a new issue of a drawing should land on the timeline of the earlier
ones without anybody filing it. A *series* is the file name with its revision,
date and copy markers stripped; versions of a series are numbered in issue
order. A byte-identical re-upload (same content hash) is flagged as a
duplicate of the first copy and gets no version number of its own.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

_DATE = re.compile(r"(?:(?<=\D)|^)(?:\d{4}[-_.]\d{2}[-_.]\d{2}|\d{2}[-_.]\d{2}[-_.]\d{4}|\d{8})(?=\D|$)")
_REV = re.compile(
    r"[\s_\-.(]*(?<![0-9A-Za-z])(?:rev(?:ision)?|ver(?:sion)?|issue|r|v|ed)[\s_\-.]*([0-9]{1,3}|[a-z])(?![0-9A-Za-z])[\s_\-.)]*$",
    re.IGNORECASE,
)
_COPY = re.compile(r"\s*(?:\(\d+\)|copy(?:\s*\d+)?|- copy)\s*$", re.IGNORECASE)
_NOISE = re.compile(r"[\s_\-.()]+(?:final|latest|new|updated|draft|issued|ifc)$", re.IGNORECASE)


def _stem(filename: str) -> str:
    name = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", str(filename or "").strip())
    return name


def series_key(filename: str) -> str:
    """Name of the drawing a file belongs to, without revision/date/copy decorations."""
    s = _stem(filename)
    for _ in range(4):  # decorations stack: "plan A-101 rev C (2)"
        before = s
        s = _COPY.sub("", s)
        s = _NOISE.sub("", s)
        s = _REV.sub("", s)
        s = _DATE.sub(" ", s)
        if s == before:
            break
    return re.sub(r"[^0-9a-z]+", "", s.lower())


def revision_token(filename: str) -> str | None:
    """The revision marker in a file name (``C``, ``07``), if there is one."""
    s = _COPY.sub("", _stem(filename))
    s = _NOISE.sub("", s)
    m = _REV.search(s)
    return m.group(1).upper() if m else None


def _rank(token: str) -> tuple[int, int]:
    return (0, int(token)) if token.isdigit() else (1, ord(token[0]) - 64 if len(token) == 1 else 0)


def _when(doc: dict[str, Any]) -> datetime:
    v = doc.get("created_at")
    if isinstance(v, datetime):
        return v.replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(v)).replace(tzinfo=None)
    except (TypeError, ValueError):
        return datetime.min


def build_timeline(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group documents into series and number their versions.

    ``docs``: ``{id, filename, created_at, pages, sha256?, sheet_numbers?}``. A
    series is returned newest-activity first; its ``versions`` are oldest first
    with ``version`` 1..n, ``previous_id``, ``duplicate_of`` and ``revision``
    (the marker read from the file name). Documents are ordered by issue
    marker when every one has one, otherwise by upload time.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for d in docs:
        key = series_key(d.get("filename", "")) or f"doc:{d['id']}"
        groups.setdefault(key, []).append(d)

    series: list[dict[str, Any]] = []
    for key, items in groups.items():
        tokens = [revision_token(d.get("filename", "")) for d in items]
        if len(items) > 1 and all(tokens):
            order = sorted(zip(items, tokens, strict=True), key=lambda p: (_rank(p[1]), _when(p[0])))
        else:
            order = sorted(zip(items, tokens, strict=True), key=lambda p: _when(p[0]))
        versions: list[dict[str, Any]] = []
        first_by_hash: dict[str, str] = {}
        previous: str | None = None
        n = 0
        for d, tok in order:
            sha = d.get("sha256")
            dup = first_by_hash.get(sha) if sha else None
            if sha and sha not in first_by_hash:
                first_by_hash[sha] = d["id"]
            entry = {
                "id": d["id"],
                "filename": d.get("filename"),
                "created_at": d.get("created_at"),
                "pages": d.get("pages"),
                "sha256": sha,
                "revision": tok,
                "duplicate_of": dup,
                "version": None,
                "previous_id": None,
            }
            if dup is None:
                n += 1
                entry["version"] = n
                entry["previous_id"] = previous
                previous = d["id"]
            versions.append(entry)
        series.append(
            {
                "key": key,
                "title": _stem(order[-1][0].get("filename", "")),
                "versions": versions,
                "latest_id": previous,
                "version_count": n,
            }
        )
    series.sort(
        key=lambda s: max((_when({"created_at": v["created_at"]}) for v in s["versions"]), default=datetime.min),
        reverse=True,
    )
    return series


def predecessor_for(filename: str, sha256: str | None, docs: list[dict[str, Any]]) -> dict[str, Any]:
    """Where a new upload belongs: ``{previous_id, duplicate_of, series_key, version}`` (all optional)."""
    probe = {"id": "__new__", "filename": filename, "created_at": datetime.max.isoformat(), "sha256": sha256}
    for s in build_timeline([*docs, probe]):
        for v in s["versions"]:
            if v["id"] == "__new__":
                return {
                    "series_key": s["key"],
                    "previous_id": v["previous_id"],
                    "duplicate_of": v["duplicate_of"],
                    "version": v["version"],
                }
    return {}
