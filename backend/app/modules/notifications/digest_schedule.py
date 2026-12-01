# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""When a digest is due: timezone, send hour, quiet hours.

Pure functions, no database and no clock of their own, so the schedule is
testable with a fixed ``now``. Quiet hours are local clock hours; a window
may wrap midnight (22 -> 7). A digest that falls due inside the window is not
dropped: it stays pending and the next tick after the window ends sends it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FREQUENCIES = ("hourly", "daily")


def resolve_tz(name: str | None) -> ZoneInfo:
    """The named zone, UTC when empty or unknown."""
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return ZoneInfo("UTC")


def in_quiet_hours(hour: int, start: int | None, end: int | None) -> bool:
    """True when local ``hour`` falls in ``[start, end)``; a missing bound means no quiet hours."""
    if start is None or end is None or start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def is_due(
    *,
    now: datetime,
    last_sent_at: datetime | None,
    frequency: str,
    send_hour: int,
    tz_name: str | None,
    quiet_start: int | None,
    quiet_end: int | None,
) -> bool:
    """Whether a digest with this schedule should go out at ``now``."""
    tz = resolve_tz(tz_name)
    local = now.astimezone(tz)
    if in_quiet_hours(local.hour, quiet_start, quiet_end):
        return False
    if last_sent_at is None:
        return frequency == "hourly" or local.hour >= send_hour or in_quiet_hours(send_hour, quiet_start, quiet_end)
    last = last_sent_at if last_sent_at.tzinfo else last_sent_at.replace(tzinfo=UTC)
    if frequency == "hourly":
        return now - last >= timedelta(hours=1)
    # The most recent send slot, so a slot that fell inside quiet hours is still owed afterwards.
    slot = local.replace(hour=send_hour, minute=0, second=0, microsecond=0)
    if slot > local:
        slot -= timedelta(days=1)
    return last < slot
