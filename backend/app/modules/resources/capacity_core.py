# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure daily capacity-vs-demand engine for cross-project resource planning.

One function, :func:`resource_capacity_grid`, serves both the portfolio capacity
heatmap and the portfolio leveling grid, so the two never disagree.

Per resource and per calendar day it works out:

* **capacity** - the declared ``capacity_percent`` (part-time 50, full-time 100,
  a three-person crew 300) on a day the resource works, ``0`` on a day it does
  not, ``None`` when no capacity is declared (never invented);
* **demand** - the sum of ``allocation_percent`` of the bookings that are live
  *on that day*. Bookings that merely touch the same week but never overlap in
  time are not added together.

A day is not worked when it is a weekend or public holiday of the resource's
country (demand on it is dropped: nobody schedules work there). A day is an
absence when the resource is on approved leave or inside an unavailable /
holiday / sick availability window, or outside the envelope drawn by its
``available`` windows. Demand on an absence day is kept and shows up as an
overload, because the work is booked but nobody is there.

Granularity is one whole day: a window that touches a day blocks that day.
No DB, no FastAPI; only the standard library, ``dateutil`` and the shared
calendar module.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

ABSENT_WINDOW_TYPES = frozenset({"unavailable", "holiday", "sick"})
_MAX_RRULE_OCCURRENCES = 800


@dataclass(frozen=True)
class Booking:
    """One assignment, reduced to whole days. ``end`` is the last live day."""

    id: Any
    project_id: Any
    start: date
    end: date
    percent: float


@dataclass(frozen=True)
class DateSpan:
    """Inclusive day range during which the resource is away."""

    start: date
    end: date
    kind: str = "leave"


@dataclass(frozen=True)
class ResourceCalendar:
    """Everything that shapes one resource's capacity."""

    capacity_percent: float | None
    country_code: str | None = None
    absences: tuple[DateSpan, ...] = ()
    # Inclusive day ranges of ``available`` windows; when non-empty a day outside
    # every range is an absence.
    available_envelope: tuple[DateSpan, ...] = ()


@dataclass
class DayLoad:
    day: date
    working: bool
    absence: str | None
    capacity: float | None
    demand: float
    over: bool
    booking_ids: list[Any] = field(default_factory=list)


@dataclass
class BucketLoad:
    index: int
    days: list[DayLoad]

    @property
    def peak_demand(self) -> float:
        return max((d.demand for d in self.days), default=0.0)

    @property
    def over_days(self) -> int:
        return sum(1 for d in self.days if d.over)

    @property
    def worked_days(self) -> int:
        return sum(1 for d in self.days if d.working)

    @property
    def available_days(self) -> int:
        return sum(1 for d in self.days if d.working and d.absence is None)

    @property
    def worst_day(self) -> DayLoad | None:
        """Day with the largest shortfall (demand - capacity), else the peak-demand day."""
        loaded = [d for d in self.days if d.demand > 0]
        if not loaded:
            return None
        over = [d for d in loaded if d.over]
        if over:
            return max(over, key=lambda d: (d.demand - (d.capacity or 0), -d.day.toordinal()))
        return max(loaded, key=lambda d: (d.demand, -d.day.toordinal()))


def default_is_working(country_code: str | None) -> Callable[[date], bool]:
    """Working-day test from the shared calendar; Mon-Fri when it cannot answer."""
    code = (country_code or "").strip().upper()
    if not code:
        return lambda d: d.weekday() < 5
    from app.core.calendar import is_working_day

    def _check(d: date) -> bool:
        try:
            return is_working_day(d, code)
        except Exception:  # noqa: BLE001 - a broken holiday table must not take planning down
            logger.warning("holiday lookup failed for %s on %s; using Mon-Fri", code, d, exc_info=True)
            return d.weekday() < 5

    return _check


def booking_days(start_at: datetime, end_at: datetime) -> tuple[date, date]:
    """Whole-day span of a half-open ``[start_at, end_at)`` datetime interval."""
    first = _utc_date(start_at)
    last = _utc_date(end_at - timedelta(microseconds=1)) if end_at > start_at else first
    return first, max(first, last)


def _utc_date(dt: datetime) -> date:
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC)
    return dt.date()


def expand_windows(
    windows: Iterable[tuple[str, datetime, datetime, str | None]],
    horizon_start: date,
    horizon_end: date,
) -> tuple[list[DateSpan], list[DateSpan]]:
    """Turn availability windows into ``(absences, available_envelope)`` day spans.

    ``windows`` are ``(window_type, start_at, end_at, recurrence_rule)``. A window
    with an RFC-5545 rule repeats with its own length inside the horizon; a rule
    that does not parse is treated as a single occurrence.
    """
    absences: list[DateSpan] = []
    envelope: list[DateSpan] = []
    for wtype, start_at, end_at, rule in windows:
        first, last = booking_days(start_at, end_at)
        length = (last - first).days
        starts = [first]
        if rule:
            starts = _recurrence_starts(rule, start_at, horizon_start, horizon_end) or [first]
        for s in starts:
            if s > horizon_end or s + timedelta(days=length) < horizon_start:
                continue
            span = DateSpan(s, s + timedelta(days=length), wtype if wtype in ABSENT_WINDOW_TYPES else "available")
            (absences if wtype in ABSENT_WINDOW_TYPES else envelope).append(span)
    return absences, envelope


def _recurrence_starts(rule: str, anchor: datetime, lo: date, hi: date) -> list[date]:
    try:
        from dateutil.rrule import rrulestr

        naive = anchor.astimezone(UTC).replace(tzinfo=None) if anchor.tzinfo else anchor
        parsed = rrulestr(rule, dtstart=naive)
        out: list[date] = []
        # Start a little early so a multi-day occurrence that began before ``lo`` still counts.
        begin = datetime.combine(lo - timedelta(days=60), datetime.min.time())
        end = datetime.combine(hi, datetime.max.time())
        for occ in parsed.xafter(begin, count=_MAX_RRULE_OCCURRENCES, inc=True):
            if occ > end:
                break
            out.append(occ.date())
        return out
    except Exception:  # noqa: BLE001 - malformed rule: caller falls back to the single occurrence
        logger.warning("unparseable recurrence rule %r", rule, exc_info=True)
        return []


def _absence_on(cal: ResourceCalendar, day: date) -> str | None:
    for span in cal.absences:
        if span.start <= day <= span.end:
            return span.kind
    if cal.available_envelope and not any(s.start <= day <= s.end for s in cal.available_envelope):
        return "unavailable"
    return None


def daily_profile(
    cal: ResourceCalendar,
    bookings: Sequence[Booking],
    start: date,
    end: date,
    *,
    is_working: Callable[[date], bool] | None = None,
) -> list[DayLoad]:
    """Capacity and demand for every day of ``[start, end)``."""
    working_fn = is_working or default_is_working(cal.country_code)
    out: list[DayLoad] = []
    day = start
    while day < end:
        working = working_fn(day)
        absence = _absence_on(cal, day) if working else None
        if cal.capacity_percent is None:
            capacity: float | None = None
        else:
            capacity = 0.0 if (not working or absence) else float(cal.capacity_percent)
        demand = 0.0
        ids: list[Any] = []
        if working:
            for b in bookings:
                if b.start <= day <= b.end:
                    demand += b.percent
                    ids.append(b.id)
        over = capacity is not None and demand > capacity + 1e-9
        out.append(DayLoad(day, working, absence, capacity, demand, over, ids))
        day += timedelta(days=1)
    return out


def resource_capacity_grid(
    cal: ResourceCalendar,
    bookings: Sequence[Booking],
    buckets: Sequence[tuple[int, date, date]],
    *,
    is_working: Callable[[date], bool] | None = None,
) -> list[BucketLoad]:
    """Per-bucket daily loads. ``buckets`` are ``(index, first_day, end_exclusive)``."""
    if not buckets:
        return []
    lo = min(b[1] for b in buckets)
    hi = max(b[2] for b in buckets)
    profile = {d.day: d for d in daily_profile(cal, bookings, lo, hi, is_working=is_working)}
    out: list[BucketLoad] = []
    for index, b_start, b_end in buckets:
        days = [profile[b_start + timedelta(days=i)] for i in range((b_end - b_start).days)]
        out.append(BucketLoad(index, days))
    return out


def merge_spans(spans: Iterable[Mapping[str, Any] | DateSpan]) -> tuple[DateSpan, ...]:
    """Normalise leave rows (``from_date`` / ``to_date``) into :class:`DateSpan`."""
    out: list[DateSpan] = []
    for s in spans:
        if isinstance(s, DateSpan):
            out.append(s)
        else:
            out.append(DateSpan(s["from_date"], s["to_date"], str(s.get("kind", "leave"))))
    return tuple(out)
