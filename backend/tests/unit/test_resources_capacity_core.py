# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""Daily capacity-vs-demand engine: holidays, part-time, leave, windows, overlaps."""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.modules.resources.capacity_core import (
    Booking,
    DateSpan,
    ResourceCalendar,
    booking_days,
    daily_profile,
    expand_windows,
    resource_capacity_grid,
)

MON = date(2026, 6, 1)  # Monday


def _b(start: date, end: date, pct: float, pid: str = "p") -> Booking:
    return Booking(id=f"{pid}{start}", project_id=pid, start=start, end=end, percent=pct)


def _week(cal: ResourceCalendar, bookings: list[Booking], start: date = MON):
    return resource_capacity_grid(cal, bookings, [(0, start, date.fromordinal(start.toordinal() + 7))])[0]


def test_part_time_capacity_is_exceeded_by_a_load_a_full_timer_absorbs() -> None:
    load = [_b(MON, date(2026, 6, 5), 80)]
    assert _week(ResourceCalendar(100), load).over_days == 0
    half = _week(ResourceCalendar(50), load)
    assert half.over_days == 5
    assert half.peak_demand == 80


def test_sequential_bookings_in_one_week_are_not_summed() -> None:
    load = [_b(MON, date(2026, 6, 2), 60, "a"), _b(date(2026, 6, 4), date(2026, 6, 5), 60, "b")]
    wk = _week(ResourceCalendar(100), load)
    assert wk.peak_demand == 60
    assert wk.over_days == 0


def test_concurrent_bookings_are_summed_on_the_shared_days_only() -> None:
    load = [_b(MON, date(2026, 6, 5), 80, "a"), _b(date(2026, 6, 3), date(2026, 6, 3), 60, "b")]
    wk = _week(ResourceCalendar(100), load)
    assert wk.peak_demand == 140
    assert wk.over_days == 1
    assert wk.worst_day is not None and wk.worst_day.day == date(2026, 6, 3)


def test_public_holiday_and_weekend_drop_demand_and_capacity() -> None:
    xmas = date(2026, 12, 25)  # Friday, public holiday in DE
    cal = ResourceCalendar(100, country_code="DE")
    prof = daily_profile(cal, [_b(date(2026, 12, 24), date(2026, 12, 27), 150)], date(2026, 12, 24), date(2026, 12, 28))
    by_day = {d.day: d for d in prof}
    assert by_day[xmas].working is False and by_day[xmas].capacity == 0 and by_day[xmas].demand == 0
    assert by_day[date(2026, 12, 26)].demand == 0  # Saturday
    assert by_day[date(2026, 12, 24)].over is True  # 150 on a worked day
    assert not by_day[xmas].over


def test_working_week_follows_the_country() -> None:
    fri, sun = date(2026, 1, 2), date(2026, 1, 4)
    cal_sa = ResourceCalendar(100, country_code="SA")
    cal_de = ResourceCalendar(100, country_code="DE")
    sa = {d.day: d for d in daily_profile(cal_sa, [_b(fri, sun, 100)], fri, date(2026, 1, 5))}
    de = {d.day: d for d in daily_profile(cal_de, [_b(fri, sun, 100)], fri, date(2026, 1, 5))}
    assert (sa[fri].working, sa[sun].working) == (False, True)
    assert (de[fri].working, de[sun].working) == (True, False)
    assert sa[sun].demand == 100 and de[sun].demand == 0


def test_leave_zeroes_capacity_but_keeps_the_booked_demand() -> None:
    cal = ResourceCalendar(100, absences=(DateSpan(date(2026, 6, 2), date(2026, 6, 3), "leave"),))
    wk = _week(cal, [_b(MON, date(2026, 6, 5), 50)])
    assert wk.over_days == 2
    assert wk.available_days == 3
    tue = wk.days[1]
    assert tue.capacity == 0 and tue.demand == 50 and tue.absence == "leave"


def test_unknown_capacity_is_never_overloaded() -> None:
    wk = _week(ResourceCalendar(None), [_b(MON, date(2026, 6, 5), 500)])
    assert wk.over_days == 0
    assert wk.peak_demand == 500
    assert all(d.capacity is None for d in wk.days)


def test_sick_window_blocks_days_and_available_envelope_limits_the_rest() -> None:
    start = datetime(2026, 6, 3, tzinfo=UTC)
    absences, env = expand_windows([("sick", start, datetime(2026, 6, 5, tzinfo=UTC), None)], MON, date(2026, 6, 8))
    assert absences == [DateSpan(date(2026, 6, 3), date(2026, 6, 4), "sick")]
    assert env == []
    # an "available" window of Mon-Tue only: Wed-Fri are outside the envelope
    _, env = expand_windows(
        [("available", datetime(2026, 6, 1, tzinfo=UTC), datetime(2026, 6, 3, tzinfo=UTC), None)], MON, date(2026, 6, 8)
    )
    wk = _week(ResourceCalendar(100, available_envelope=tuple(env)), [_b(MON, date(2026, 6, 5), 100)])
    assert wk.available_days == 2
    assert wk.over_days == 3


def test_recurring_unavailable_window_repeats_inside_the_horizon() -> None:
    fri = datetime(2026, 5, 29, tzinfo=UTC)  # a Friday before the horizon
    absences, _ = expand_windows(
        [("unavailable", fri, datetime(2026, 5, 30, tzinfo=UTC), "FREQ=WEEKLY;BYDAY=FR")],
        MON,
        date(2026, 6, 15),
    )
    assert [a.start for a in absences] == [date(2026, 6, 5), date(2026, 6, 12)]


def test_booking_days_treats_midnight_end_as_exclusive() -> None:
    s = datetime(2026, 6, 1, tzinfo=UTC)
    assert booking_days(s, datetime(2026, 6, 3, tzinfo=UTC)) == (date(2026, 6, 1), date(2026, 6, 2))
    assert booking_days(s, datetime(2026, 6, 3, 12, tzinfo=UTC)) == (date(2026, 6, 1), date(2026, 6, 3))
    assert booking_days(s, s) == (date(2026, 6, 1), date(2026, 6, 1))
