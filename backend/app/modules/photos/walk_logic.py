# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure rules of site walks: stations, ordering, view bearings, comparison and weekly counts.

Kept free of the database so the walk service, the validation rules, the KPI and
the tests share one definition.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

WALK_STATUSES: tuple[str, ...] = ("planned", "in_progress", "completed")
ISSUE_KINDS: tuple[str, ...] = ("punch", "ncr", "rfi")
#: Record kind of the photo link an issue of each kind gets.
ISSUE_LINK_KIND: dict[str, str] = {"punch": "punch_item", "ncr": "ncr", "rfi": "rfi"}
#: Records a whole walk can feed: its captured photos become evidence there.
WALK_FEED_KINDS: tuple[str, ...] = ("diary", "progress_entry", "inspection", "field_report", "schedule_activity")
MAX_POINTS_PER_WALK = 500
_STATION_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")


def clean_station(value: Any) -> str | None:
    """A station code as stored, or ``None`` when it is not a valid code."""
    text = str(value or "").strip()
    return text if _STATION_RE.match(text) else None


def next_station(existing: Iterable[str]) -> str:
    """The first free ``P<n>`` code after the highest numbered one."""
    taken = set(existing)
    numbers = [int(m.group(1)) for code in taken if (m := re.match(r"^P(\d+)$", code))]
    n = max(numbers, default=0) + 1
    while f"P{n}" in taken:
        n += 1
    return f"P{n}"


def normalise_heading(value: float | None) -> float | None:
    """A heading in ``[0, 360)``, or ``None``."""
    if value is None or not math.isfinite(value):
        return None
    return value % 360.0


def bearing_deg(x1: float, y1: float, x2: float, y2: float) -> float:
    """Bearing from one sheet point to another, degrees clockwise from sheet up.

    Sheet coordinates grow rightwards (x) and downwards (y), so "up" is -y.
    """
    return math.degrees(math.atan2(x2 - x1, -(y2 - y1))) % 360.0


def relative_yaw(bearing: float, heading: float | None) -> float:
    """Yaw inside a panorama (``-180..180``, 0 = image centre) that looks along ``bearing``."""
    yaw = bearing - (heading or 0.0)
    return (yaw + 180.0) % 360.0 - 180.0


def view_bearing(heading: float | None, yaw_deg: float) -> float | None:
    """Sheet bearing of a view direction inside a panorama; ``None`` without a heading."""
    if heading is None:
        return None
    return (heading + yaw_deg) % 360.0


def neighbours(points: list[dict[str, Any]], index: int) -> list[dict[str, Any]]:
    """Hotspots of the point at ``index``: its previous and next point with bearing and yaw."""
    here = points[index]
    out: list[dict[str, Any]] = []
    for role, j in (("previous", index - 1), ("next", index + 1)):
        if 0 <= j < len(points):
            other = points[j]
            b = bearing_deg(here["x"], here["y"], other["x"], other["y"])
            out.append(
                {
                    "role": role,
                    "point_id": str(other["id"]),
                    "station": other["station"],
                    "bearing_deg": round(b, 2),
                    "yaw_deg": round(relative_yaw(b, here.get("heading_deg")), 2),
                }
            )
    return out


def reorder(current_ids: list[str], wanted_ids: list[str]) -> list[str] | None:
    """The new order when ``wanted_ids`` is a permutation of ``current_ids``, else ``None``."""
    if (
        len(wanted_ids) != len(current_ids)
        or set(wanted_ids) != set(current_ids)
        or len(set(wanted_ids)) != len(wanted_ids)
    ):
        return None
    return list(wanted_ids)


def history(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Captures of one station across dated walks: oldest first, one per walk."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda r: (r["walk_date"], str(r.get("created_at") or ""), str(r["walk_id"]))):
        if str(row["walk_id"]) in seen:
            continue
        seen.add(str(row["walk_id"]))
        out.append(row)
    return out


def week_start(day: date) -> date:
    """Monday of the ISO week of ``day``."""
    return day - timedelta(days=day.weekday())


def walks_per_week(walk_dates: Iterable[date], start: date, end: date) -> dict[str, Any]:
    """Average walks per week over ``[start, end]`` plus a per-week breakdown (Mondays as keys)."""
    if end < start:
        start, end = end, start
    weeks: dict[str, int] = {}
    cursor = week_start(start)
    while cursor <= end:
        weeks[cursor.isoformat()] = 0
        cursor += timedelta(days=7)
    count = 0
    for d in walk_dates:
        if start <= d <= end:
            count += 1
            key = week_start(d).isoformat()
            weeks[key] = weeks.get(key, 0) + 1
    n_weeks = max(1, len(weeks))
    return {"count": count, "weeks": n_weeks, "average": round(count / n_weeks, 2), "by_week": weeks}


def on_sheet(x: Any, y: Any) -> bool:
    """True when both coordinates are finite and inside ``[0, 1]``."""
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError):
        return False
    return math.isfinite(fx) and math.isfinite(fy) and 0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0
