"""Lean planning: the generated chain, a second programme, a foreign one and calendars."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.schedule_advanced import CASES as WRITTEN
from generated.schedule_advanced import ROWS
from kit import Case, World, put

PREFIX = "oe_schedule_advanced_"
TABLES = [
    PREFIX + name
    for name in (
        "rnc",
        "commitment",
        "weekly_plan",
        "constraint",
        "look_ahead",
        "phase_plan",
        "calendar",
        "master_schedule",
    )
]
API = "/api/v1/schedule-advanced"
ID = "1ea00000-0000-4000-8000-0000000000{:02d}"
MASTER, PHASE, AHEAD, HELD, WEEK, PROMISE, REASON = (ID.format(i) for i in range(1, 8))
LOOSE, CALENDAR, FOREIGN_CALENDAR, ODD_CALENDAR = (ID.format(i) for i in range(8, 12))
NOW_AHEAD, LONG_WEEK = ID.format(12), ID.format(13)
UNKNOWN = ID.format(99)
TODAY = datetime.now(UTC).date()
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
LARGE = [f"{API}/commitments/?week_plan_id={LONG_WEEK}"]
CURRENT = f"{API}/look-aheads/current?master_schedule_id={MASTER}"


#: The programme of the generated chain, which ann may open.
OWN = ROWS[PREFIX + "master_schedule"][0]["id"]
QUERY = {f"{API}/look-aheads/current": f"?master_schedule_id={OWN}"}
BASE = {API + "/calendars/{cid}": f"{API}/calendars/{CALENDAR}"}


async def seed(world: World) -> None:
    await put(world, ROWS)

    async def like(table: str, **values: Any) -> None:
        """A row like the first generated one of its table."""
        first = ROWS[PREFIX + table][0]
        await put(world, {PREFIX + table: [{**first, **values}]})

    def moment(minutes: int) -> datetime:
        return START + timedelta(minutes=minutes)

    # One chain of each kind in a project ann may not open.
    foreign = world.projects["foreign"]
    await like("master_schedule", id=MASTER, project_id=foreign, name="foreign", created_at=moment(1))
    await like("phase_plan", id=PHASE, master_schedule_id=MASTER)
    await like(
        "look_ahead", id=AHEAD, master_schedule_id=MASTER, period_start=date(2020, 1, 6), period_end=date(2020, 1, 27)
    )
    await like("constraint", id=HELD, look_ahead_id=AHEAD)
    await like("weekly_plan", id=WEEK, master_schedule_id=MASTER, week_start_date=date(2020, 1, 6))
    await like("commitment", id=PROMISE, week_plan_id=WEEK)
    await like("rnc", id=REASON, commitment_id=PROMISE)
    await like("constraint", id=LOOSE, look_ahead_id=None)

    # Windows around today: the newest generation wins, one that never was generated comes last.
    for at, (before, after, generated) in enumerate(((7, 14, moment(1)), (0, 21, moment(2)), (3, 3, None))):
        await like(
            "look_ahead",
            id=NOW_AHEAD if at == 1 else ID.format(20 + at),
            master_schedule_id=MASTER,
            period_start=TODAY - timedelta(days=before),
            period_end=TODAY + timedelta(days=after),
            generated_at=generated,
        )

    # A week with many promises, to measure.
    await like("weekly_plan", id=LONG_WEEK, master_schedule_id=OWN, week_start_date=date(2031, 1, 6))
    for i in range(min(world.scale, 300)):
        await like(
            "commitment",
            id=f"1ea0{i:04d}-0000-4000-8000-000000000000",
            week_plan_id=LONG_WEEK,
            created_at=moment(i),
            actual_qty=Decimal("0") if i % 2 else None,
        )

    async def calendar(key: str | None, project: str, name: str, **values: Any) -> None:
        row = {
            "project_id": world.projects[project],
            "name": name,
            "work_days": "[0, 1, 2, 3, 4]",
            "work_hours_per_day": Decimal("8"),
            "holidays": "[]",
            "special_shifts": "{}",
            "is_default": False,
            **({"id": key} if key else {}),
            **values,
        }
        await world.add(PREFIX + "calendar", **row)

    await calendar(CALENDAR, "shared", "Baustelle", is_default=True, work_hours_per_day=Decimal("7.50"))
    await calendar(None, "shared", "zweite Schicht", holidays=json.dumps(["2026-12-25", "2027-01-01"]))
    await calendar(None, "shared", "Ärzte", special_shifts=json.dumps({"sat": {"hours": 4.5}, "n": [1]}))
    await calendar(FOREIGN_CALENDAR, "foreign", "foreign")
    await calendar(ODD_CALENDAR, "own", "stored as texts", work_days='["1", "2"]')


EMPTY = [
    Case("no programmes", f"{API}/master-schedules/?project_id={{shared}}", check=lambda body: body == []),
    Case("no calendars", f"{API}/calendars/?project_id={{shared}}", check=lambda body: body == []),
]

#: Each route by its parent or its own id, in the foreign chain.
BY_ID = {
    "master-schedules/{}": MASTER,
    "phase-plans/{}": PHASE,
    "look-aheads/{}": AHEAD,
    "constraints/{}": HELD,
    "weekly-work-plans/{}": WEEK,
    "commitments/{}": PROMISE,
    "rncs/{}": REASON,
    "calendars/{}": FOREIGN_CALENDAR,
    "phase-plans/?master_schedule_id={}": MASTER,
    "look-aheads/?master_schedule_id={}": MASTER,
    "weekly-work-plans/?master_schedule_id={}": MASTER,
    "look-aheads/current?master_schedule_id={}": MASTER,
    "constraints/?look_ahead_id={}": AHEAD,
    "commitments/?week_plan_id={}": WEEK,
    "rncs/?commitment_id={}": PROMISE,
}

CASES = [
    *WRITTEN,
    *(
        Case(f"{who}: {path}", f"{API}/{path.format(key)}", who=who, expect=expect)
        for path, key in BY_ID.items()
        for who, expect in (("admin", 200), ("clerk", 200), ("ann", 404), ("stranger", 404))
    ),
    *(Case(f"unknown: {path}", f"{API}/{path.format(UNKNOWN)}", expect=404, by="python") for path in BY_ID),
    Case("a constraint of no look-ahead", f"{API}/constraints/{LOOSE}", who="admin", expect=404, by="python"),
    Case("calendar", f"{API}/calendars/{CALENDAR}", check=lambda body: body["work_hours_per_day"] == "7.50"),
    Case("calendars, the default first", f"{API}/calendars/?project_id={{shared}}", check=lambda b: b[0]["is_default"]),
    Case("work days stored as texts", f"{API}/calendars/{ODD_CALENDAR}", who="lead", by="python"),
    Case("the window of today", CURRENT, who="admin", check=lambda body: body["id"] == NOW_AHEAD),
    Case("the window of a day", CURRENT + "&today=2020-01-06", who="admin"),
    Case("no window", CURRENT + "&today=1999-01-01", who="admin", check=lambda body: body is None),
    Case("day that is none", CURRENT + "&today=2026-02-30", who="admin", expect=422, by="python"),
    Case("programmes, a page", f"{API}/master-schedules/?project_id={{shared}}&limit=3&offset=2"),
    Case("programmes, too many", f"{API}/master-schedules/?project_id={{shared}}&limit=201", expect=422, by="python"),
    Case("programmes, empty status", f"{API}/master-schedules/?project_id={{shared}}&status="),
    Case("many promises", LARGE[0], check=lambda body: len(body) >= 100),
]
