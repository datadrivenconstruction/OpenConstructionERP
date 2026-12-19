# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""Finite-capacity levelling engine: worked examples with numbers, cycles, bounds, runtime."""

from __future__ import annotations

import random
import time
from datetime import date, timedelta

import pytest

from app.modules.resources.capacity_core import DateSpan, ResourceCalendar
from app.modules.resources.levelling import (
    REASON_CAPACITY,
    REASON_PREDECESSOR,
    UNRESOLVED_CYCLE,
    UNRESOLVED_EXCEEDS,
    UNRESOLVED_FIXED,
    UNRESOLVED_NO_SLOT,
    LevelBooking,
    LevelLink,
    LevelTask,
    find_cycles,
    level,
)


def _mon_fri(_country):
    return lambda d: d.weekday() < 5


def D(day: int) -> date:  # noqa: N802 - reads like a calendar in the examples
    """January 2027; the 4th is a Monday."""
    return date(2027, 1, day)


def _task(tid: str, rid: str | None, start: int, end: int, pct: float = 100, **kw) -> LevelTask:
    bookings = (LevelBooking(f"a-{tid}", rid, D(start), D(end), pct),) if rid else ()
    return LevelTask(tid, D(start), D(end), bookings, **kw)


def _run(tasks, links=(), cals=None, **kw):
    cals = cals if cals is not None else {"R": ResourceCalendar(100), "S": ResourceCalendar(100)}
    return level(tasks, list(links), cals, is_working_for=_mon_fri, **kw)


def test_lower_priority_task_moves_to_the_next_free_week() -> None:
    # R works 100% Mon-Fri. A (priority 1) and B (priority 3) both need R full time 4-8 Jan.
    res = _run([_task("A", "R", 4, 8, priority=1), _task("B", "R", 4, 8, priority=3)])
    a, b = res.outcomes["A"], res.outcomes["B"]
    assert (a.new_start, a.new_end, a.delay_days) == (D(4), D(8), 0)
    assert (b.new_start, b.new_end, b.delay_days, b.reason) == (D(11), D(15), 7, REASON_CAPACITY)
    assert b.bookings == {"a-B": (D(11), D(15))}
    load = res.loads["R"]
    assert len(load.over_days("before")) == 5
    assert load.over_days("after") == []
    assert res.unresolved == []


def test_successor_waits_for_a_delayed_predecessor() -> None:
    # A holds R Mon-Wed; B (R, Mon-Tue) is squeezed to Thu-Fri; C follows B finish-to-start on S.
    tasks = [
        _task("A", "R", 4, 6, priority=1),
        _task("B", "R", 4, 5, priority=2),
        _task("C", "S", 6, 7, priority=2),
    ]
    res = _run(tasks, [LevelLink("B", "C", "FS", 0)])
    b, c = res.outcomes["B"], res.outcomes["C"]
    assert (b.new_start, b.new_end, b.delay_days) == (D(7), D(8), 3)
    # B ends Friday 8, so C starts the next working day, Monday 11, and keeps two working days.
    assert (c.new_start, c.new_end, c.delay_days, c.reason) == (D(11), D(12), 5, REASON_PREDECESSOR)


def test_lag_is_added_after_the_predecessor_finish() -> None:
    res = _run([_task("A", "S", 4, 5), _task("B", "S", 6, 6, pct=10)], [LevelLink("A", "B", "FS", 2)])
    # A ends Tue 5; +1 day +2 lag = Fri 8.
    assert res.outcomes["B"].new_start == D(8)


def test_working_days_are_kept_when_a_task_crosses_a_weekend() -> None:
    # B spans Thu 7 - Tue 12: four working days. A blocks R on Thu-Fri.
    res = _run([_task("A", "R", 7, 8, priority=1), _task("B", "R", 7, 12, priority=2)])
    b = res.outcomes["B"]
    # Moved to Mon 11 and still four working days: Mon-Thu.
    assert (b.new_start, b.new_end) == (D(11), D(14))
    assert sum(res.loads["R"].after) == sum(res.loads["R"].before)


def test_leave_week_has_no_capacity() -> None:
    cals = {"R": ResourceCalendar(100, absences=(DateSpan(D(11), D(15)),))}
    res = _run([_task("A", "R", 4, 8, priority=1), _task("B", "R", 4, 8, priority=2)], cals=cals)
    assert (res.outcomes["B"].new_start, res.outcomes["B"].delay_days) == (D(18), 14)


def test_part_time_resource_shares_its_day() -> None:
    # Half-time R (50%): two 25% tasks fit together, a third 25% task moves a week.
    cals = {"R": ResourceCalendar(50)}
    tasks = [_task(t, "R", 4, 8, pct=25, priority=p) for t, p in (("A", 1), ("B", 2), ("C", 3))]
    res = _run(tasks, cals=cals)
    assert [res.outcomes[t].delay_days for t in "ABC"] == [0, 0, 7]


def test_booking_above_capacity_can_never_fit_and_is_reported() -> None:
    cals = {"R": ResourceCalendar(50)}
    res = _run([_task("A", "R", 4, 8, pct=80)], cals=cals)
    assert res.outcomes["A"].delay_days == 0
    assert [(u.task_id, u.reason, u.resource_id) for u in res.unresolved] == [("A", UNRESOLVED_EXCEEDS, "R")]


def test_no_slot_inside_the_horizon_leaves_the_task_and_reports_it() -> None:
    res = _run([_task("A", "R", 4, 8, priority=1), _task("B", "R", 4, 8, priority=2)], max_delay_days=3)
    assert res.outcomes["B"].delay_days == 0
    assert [(u.task_id, u.reason) for u in res.unresolved] == [("B", UNRESOLVED_NO_SLOT)]
    assert len(res.loads["R"].over_days("after")) == 5


def test_cycle_is_reported_and_its_tasks_stay() -> None:
    tasks = [_task("X", "S", 4, 5), _task("Y", "S", 6, 7, pct=10), _task("Z", "S", 4, 4, pct=10)]
    links = [LevelLink("X", "Y"), LevelLink("Y", "X"), LevelLink("Y", "Z")]
    res = _run(tasks, links)
    assert res.cycles == [["X", "Y"]]
    assert {(u.task_id, u.reason) for u in res.unresolved} == {("X", UNRESOLVED_CYCLE), ("Y", UNRESOLVED_CYCLE)}
    assert res.outcomes["X"].delay_days == 0
    # Z still follows Y, which stays at 6-7.
    assert res.outcomes["Z"].new_start == D(8)


def test_find_cycles_self_loop_and_chain() -> None:
    assert find_cycles(["A", "B", "C"], [LevelLink("A", "A"), LevelLink("B", "C")]) == [["A"]]


def test_fixed_tasks_are_never_moved_but_their_overload_is_reported() -> None:
    tasks = [_task("A", "R", 4, 8, movable=False), _task("B", "R", 4, 8, movable=False)]
    res = _run(tasks)
    assert all(o.delay_days == 0 for o in res.outcomes.values())
    assert {(u.task_id, u.reason) for u in res.unresolved} == {("A", UNRESOLVED_FIXED), ("B", UNRESOLVED_FIXED)}


def test_unknown_capacity_never_invents_a_ceiling() -> None:
    res = _run([_task("A", "R", 4, 8), _task("B", "R", 4, 8)], cals={})
    assert [o.delay_days for o in res.outcomes.values()] == [0, 0]
    assert res.unresolved == []


def test_critical_task_goes_first_at_equal_priority() -> None:
    res = _run([_task("A", "R", 4, 8, total_float=10), _task("B", "R", 4, 8, total_float=0)])
    assert (res.outcomes["A"].delay_days, res.outcomes["B"].delay_days) == (7, 0)


def test_same_input_same_plan() -> None:
    tasks = [_task(f"T{i}", "R", 4 + i % 3, 8 + i % 3, pct=40) for i in range(12)]
    a, b = _run(tasks), _run(list(reversed(tasks)))
    assert {k: (v.new_start, v.new_end) for k, v in a.outcomes.items()} == {
        k: (v.new_start, v.new_end) for k, v in b.outcomes.items()
    }


def test_five_thousand_activities_level_within_a_time_bound() -> None:
    rng = random.Random(594)
    start = date(2027, 1, 4)
    resources = [f"R{i}" for i in range(150)]
    cals = {r: ResourceCalendar(100 if i % 4 else 50) for i, r in enumerate(resources)}
    tasks = []
    for i in range(5000):
        s = start + timedelta(days=rng.randrange(0, 300))
        e = s + timedelta(days=rng.randrange(0, 14))
        picks = rng.sample(resources, rng.choice((1, 1, 2)))
        bookings = tuple(LevelBooking(f"a{i}-{r}", r, s, e, rng.choice((25, 50, 50, 100))) for r in picks)
        tasks.append(LevelTask(f"T{i:05d}", s, e, bookings, priority=rng.randint(1, 5)))
    links = [LevelLink(f"T{i:05d}", f"T{rng.randrange(i + 1, 5000):05d}") for i in range(0, 4999, 2)]
    t0 = time.perf_counter()
    res = level(tasks, links, cals, max_delay_days=180, is_working_for=_mon_fri)
    elapsed = time.perf_counter() - t0
    assert len(res.outcomes) == 5000
    assert elapsed < 30, f"levelling 5000 tasks took {elapsed:.1f}s"
    # Every link still holds on the new dates.
    for ln in links:
        assert res.outcomes[ln.successor].new_start > res.outcomes[ln.predecessor].new_end


async def _rule_failures(rule_cls, data) -> list:
    from app.core.validation.engine import ValidationContext

    return [r for r in await rule_cls().validate(ValidationContext(data={"levelling": data})) if not r.passed]


@pytest.mark.asyncio
async def test_validation_rules_report_negative_capacity_cycles_and_oversized_bookings() -> None:
    from app.modules.resources.validators import (
        LevellingBookingExceedsCapacity,
        LevellingDependencyCycle,
        LevellingNegativeCapacity,
    )

    tasks = [_task("A", "R", 4, 8, pct=80), _task("B", "S", 4, 8, pct=20)]
    data = {
        "tasks": tasks,
        "links": [LevelLink("A", "B"), LevelLink("B", "A")],
        "calendars": {"R": ResourceCalendar(50), "S": ResourceCalendar(-10)},
    }
    neg = await _rule_failures(LevellingNegativeCapacity, data)
    assert [r.element_ref for r in neg] == ["S"]
    cyc = await _rule_failures(LevellingDependencyCycle, data)
    assert [r.details["task_ids"] for r in cyc] == [["A", "B"]]
    big = await _rule_failures(LevellingBookingExceedsCapacity, data)
    # 80% on a 50% resource, and 20% on a resource whose capacity counts as zero.
    assert sorted(r.details["task_id"] for r in big) == ["A", "B"]
    assert await _rule_failures(LevellingDependencyCycle, {"tasks": [], "links": [], "calendars": {}}) == []


# ── project priority: two projects, one tower crane ────────────────────────


def _crane_job(tid: str, project: str, priority: int = 3) -> LevelTask:
    # Both projects need the one tower crane full time for the week of 4-8 Jan.
    return _task(tid, "CRANE", 4, 8, project_id=project, priority=priority)


def _crane_run(tasks, **kw):
    return _run(tasks, cals={"CRANE": ResourceCalendar(100)}, **kw)


def test_without_project_ranking_the_crane_goes_to_the_usual_order() -> None:
    res = _crane_run([_crane_job("north-lift", "north"), _crane_job("south-lift", "south")])
    assert res.outcomes["north-lift"].delay_days == 0
    assert (res.outcomes["south-lift"].new_start, res.outcomes["south-lift"].new_end) == (D(11), D(15))


def test_ranked_project_keeps_the_crane_and_the_other_waits_a_week() -> None:
    tasks = [_crane_job("north-lift", "north"), _crane_job("south-lift", "south")]
    res = _crane_run(tasks, project_rank={"south": 0, "north": 1})
    south, north = res.outcomes["south-lift"], res.outcomes["north-lift"]
    assert (south.new_start, south.new_end, south.delay_days) == (D(4), D(8), 0)
    assert (north.new_start, north.new_end, north.delay_days, north.reason) == (D(11), D(15), 7, REASON_CAPACITY)
    assert res.loads["CRANE"].over_days("after") == []


def test_project_rank_outweighs_activity_priority() -> None:
    tasks = [_crane_job("north-lift", "north", priority=1), _crane_job("south-lift", "south", priority=5)]
    res = _crane_run(tasks, project_rank={"south": 0})
    assert res.outcomes["south-lift"].delay_days == 0
    assert res.outcomes["north-lift"].delay_days == 7


def test_unranked_project_and_unassigned_booking_wait_behind_ranked_ones() -> None:
    tasks = [_task("loose", "CRANE", 4, 8, priority=1), _crane_job("east-lift", "east", priority=1)]
    tasks.append(_crane_job("west-lift", "west", priority=5))
    res = _crane_run(tasks, project_rank={"west": 0})
    assert res.outcomes["west-lift"].delay_days == 0
    # The unranked two keep their usual order among themselves (same priority, then id).
    assert res.outcomes["east-lift"].delay_days == 7
    assert res.outcomes["loose"].delay_days == 14


def test_equal_rank_falls_back_to_activity_priority() -> None:
    tasks = [_crane_job("a-lift", "north", priority=4), _crane_job("b-lift", "north", priority=2)]
    res = _crane_run(tasks, project_rank={"north": 0})
    assert res.outcomes["b-lift"].delay_days == 0
    assert res.outcomes["a-lift"].delay_days == 7
