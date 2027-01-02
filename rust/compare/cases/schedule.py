"""The programme: the generated rows, activities in every shape, and a schedule long enough to measure."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.schedule import CASES as WRITTEN
from generated.schedule import ROWS
from kit import (
    Case,
    Reader,
    World,
    as_sent,
    put,
)

TABLES = [
    "oe_activity_log",
    "oe_schedule_progress_entry",
    "oe_schedule_eac_link",
    "oe_schedule_layout",
    "oe_schedule_evm_snapshot",
    "oe_schedule_scheduling_profile",
    "oe_schedule_relationship",
    "oe_schedule_udf_value",
    "oe_schedule_activity_step",
    "oe_schedule_code_assignment",
    "oe_schedule_code_value",
    "oe_schedule_code_dictionary",
    "oe_schedule_udf",
    "oe_schedule_work_order",
    "oe_schedule_activity",
    "oe_schedule_progress",
    "oe_schedule_baseline",
    "oe_schedule_schedule",
]
API = "/api/v1/schedule"
ID = "5c4ed000-0000-4000-8000-0000000000{:02d}"
MAIN, FOREIGN, ARCHIVED, BARE, LONG, OLD, MINE, LATE = (ID.format(i) for i in range(1, 9))
UNKNOWN = ID.format(99)
TODAY = datetime.now(UTC).date()
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
DICTIONARY, FOREIGN_DICTIONARY, LIBRARY, CODED, FOREIGN_CODED = (ID.format(i) for i in range(90, 95))
WIDE = "5c4ed000-0000-4000-8000-0000000020{:02d}"
RING, IMPORTED, BILL, CONTRACT, LINK, FOREIGN_LINK, PROFILE = (WIDE.format(i) for i in range(1, 8))
PLAN, PLAN_LINKED = WIDE.format(79), WIDE.format(80)
# A small outline to change, and a draft to empty.
NEAR = "5c4ed000-0000-4000-8000-0000000030{:02d}"
OUTLINE, DRAFTED, FOREIGN_DRAFT = (NEAR.format(i) for i in range(1, 4))
_NODES = ("phase", "walls", "slab", "sub", "roof", "tiles", "handover", "reached", "silent", "paused", "waiting")
POSITION, ORDER = ID.format(70), NEAR.format(31)
OWN_ASSEMBLY, OTHER_ASSEMBLY, CONTACT, GONE_CONTACT, THEIRS, CALENDAR = (NEAR.format(i) for i in range(32, 38))
NODE = {name: NEAR.format(10 + at) for at, name in enumerate(_NODES)}
PATHS = {
    "schedule": f"{API}/schedules/{{}}",
    "activities": f"{API}/schedules/{{}}/activities/",
    "critical": f"{API}/critical-path/?schedule_id={{}}",
    "work orders": f"{API}/work-orders/?schedule_id={{}}",
}
BY_ELEMENT = f"{API}/activities/by-bim-element/"
VALUES = [f"5c4ed000-0000-4000-8000-000000000{i}" for i in range(110, 114)]
LIBRARY_VALUES = [ID.format(i) for i in range(60, 63)]
# Records of the project "mine", which no list case counts, and the layouts.
DRAFT, SENT, DONE, FROZEN, PIECE = (ID.format(i) for i in range(70, 75))
LAYOUT, THEIRS, LOOSE, ELSEWHERE = (ID.format(i) for i in range(75, 79))
BENS = ID.format(98)
QUERY = {BY_ELEMENT: "&element_id=wall-1"}
LARGE = [PATHS["activities"].format(LONG), f"{API}/stats/?project_id={{shared}}"]

_MANY = """
    INSERT INTO oe_schedule_activity (id, created_at, updated_at, schedule_id, name, description, wbs_code, start_date,
                                      end_date, duration_days, progress_pct, status, activity_type, color, sort_order,
                                      early_start, is_critical, total_float, dependencies)
    SELECT gen_random_uuid()::text, $1, $1, $2, 'compare ' || i, repeat('x', 100), (i % 40) || '.' || i,
           '2026-03-02', '2026-03-13', 10, (i % 101)::text, 'in_progress', 'task', '#0071e3', 0, i::text,
           i % 7 = 0, i % 5, '[{"activity_id": "a", "type": "FS", "lag_days": 0}]'
      FROM generate_series(1, $3::int) AS i"""


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


async def seed(world: World) -> None:
    await put(world, ROWS)

    async def schedule(key: str, project: str, at: int, **values: Any) -> None:
        row = {
            "id": key,
            "project_id": world.projects[project],
            "name": f"programme {at}",
            "schedule_type": "master",
            "description": "",
            "status": "active",
            "metadata": "{}",
            "created_at": START + timedelta(hours=at, microseconds=at * 7),
            **values,
        }
        await world.add("oe_schedule_schedule", **row)

    await schedule(MAIN, "shared", 1, name="Rohbau Süd", start_date="2026-03-02", data_date="2026-05-01")
    await schedule(FOREIGN, "foreign", 2)
    await schedule(ARCHIVED, "archived", 3)
    await schedule(BARE, "shared", 4)
    await schedule(LONG, "shared", 5)
    await schedule(OLD, "shared", 6, status="archived")
    await schedule(MINE, "mine", 7)
    await schedule(LATE, "company", 8)

    number = 0

    async def activity(of: str = MAIN, **values: Any) -> str:
        nonlocal number
        number += 1
        row = {
            "id": ID.format(20 + number),
            "schedule_id": of,
            "name": f"activity {number}",
            "description": "",
            "wbs_code": "",
            "start_date": "2026-03-02",
            "end_date": "2026-03-13",
            "duration_days": 10,
            "progress_pct": "0",
            "status": "not_started",
            "activity_type": "task",
            "color": "#0071e3",
            "sort_order": 0,
            "created_at": START + timedelta(minutes=number),
            **values,
        }
        return await world.add("oe_schedule_activity", **row)

    # Codes that only sort rightly when their numbers are read as numbers.
    for code in ("10", "2", "02.1", "2.10", "2.9", "F1", "34A", "", "1234567890123456", "3", "3"):
        await activity(wbs_code=code)
    first = await activity(
        name="Tür Süd \u2013 prüfen",
        description='Смета «Б» "quoted"\n',
        wbs_code="4",
        progress_pct="33.3",
        status="in_progress",
        dependencies=json.dumps(["plain-id", {"activity_id": "x", "type": "SS", "lag_days": -2}]),
        resources=json.dumps([{"name": "Kran", "allocation_pct": 100.0, "rate": 12.5, "n": 3}]),
        boq_position_ids=json.dumps(["p1", "p2"]),
        metadata=json.dumps({"b": 1, "a": {"z": None, "f": 2.5}}),
        bim_element_ids=json.dumps(["wall-1", "wall-2"]),
        early_start="10",
        early_finish="20",
        late_start="12",
        late_finish="22",
        total_float=-3,
        free_float=0,
        is_critical=True,
        client_visible=True,
        task_type=" Demolish ",
        constraint_type="start_no_earlier",
        constraint_date="2026-03-02",
        activity_code="ACT-001",
        calendar_id=UNKNOWN,
        assignee_text="Polier",
        cost_planned=Decimal("1200.5"),
        cost_actual=Decimal("0"),
        percent_complete_type="units",
        remaining_duration=4,
        budgeted_units=Decimal("120"),
        installed_units=Decimal("40.1234"),
        actual_start="2026-03-03",
        actual_end="2026-03-20",
    )
    for at, start in enumerate(("2", "0", "1", "2", None, "2026-01-01", "", " 3 ")):
        await activity(wbs_code=f"5.{at}", is_critical=True, early_start=start, sort_order=8 - at, total_float=0)
    for text in ("", "abc", "nan", "100", "50.50", " 7 "):
        # Long past: a text that is no number also breaks look-ahead boards of this project that reach it.
        await activity(
            wbs_code="6", progress_pct=text, task_type="unheard of", percent_complete_type="",
            start_date="2025-01-06", end_date="2025-01-17",
        )  # fmt: skip
    await activity(wbs_code="7", dependencies="null", resources="null", boq_position_ids="null", bim_element_ids="null")
    await activity(wbs_code="8", bim_element_ids=json.dumps(["wall-1"]), parent_id=first, sort_order=-1)
    # The milestones the totals choose from, and every status they count.
    for at, (offset, status) in enumerate(((-30, "in_progress"), (15, "not_started"), (40, "not_started"))):
        await activity(
            activity_type="milestone", name=f"milestone {at}", end_date=day(offset), status=status, duration_days=0
        )
    await activity(activity_type="milestone", end_date=day(1), status="completed", duration_days=0)
    await activity(end_date=day(0), status="in_progress", progress_pct="12.5", duration_days=3)
    await activity(end_date=day(-1), status="on_hold", progress_pct="99.9")
    await activity(end_date="", status="delayed")
    for offset in (-10, -40):
        await activity(of=LATE, activity_type="milestone", name=f"overdue {offset}", end_date=day(offset))
    theirs = await activity(of=FOREIGN, id=FOREIGN_CODED, bim_element_ids=json.dumps(["wall-1"]), is_critical=True)
    ours = await activity(id=CODED, wbs_code="9")
    await coded(world, ours, theirs)
    await around(world, schedule, activity)
    await activity(of=ARCHIVED, is_critical=True, early_start="1")
    await world.db.execute(_MANY, START, LONG, min(world.scale, 1000))

    async def order(of: str, at: int, **values: Any) -> None:
        row = {
            "id": ID.format(80 + at),
            "activity_id": of,
            "code": f"WO-{at}",
            "description": "Pour the slab",
            "assigned_to": "crew A",
            "planned_cost": "0",
            "actual_cost": "0",
            "status": "planned",
            "metadata": "{}",
            "created_at": START + timedelta(minutes=at),
            **values,
        }
        await world.add("oe_schedule_work_order", **row)

    await order(first, 1, planned_cost="1234.50", actual_cost="abc", planned_start="2026-03-02")
    await order(first, 2, planned_cost="0.1", actual_cost="100000", metadata=json.dumps({"k": [1, "ü"]}))
    await order(first, 3)
    await to_write(world)
    await outlined(schedule, activity)
    await held(world)


async def coded(world: World, activity: str, foreign: str) -> None:
    """Dictionaries with values that tie in depth and order, fields, and steps of one activity."""
    for key, project, name, at in (
        (DICTIONARY, "shared", "Gewerk", 1),
        (ID.format(95), "shared", "Bauteil", 1),
        (ID.format(96), "shared", "area", 0),
        (FOREIGN_DICTIONARY, "foreign", "Gewerk", 0),
        (LIBRARY, None, "Zonen", 0),
        (ID.format(97), None, "Äcker", 0),
    ):
        await world.add(
            "oe_schedule_code_dictionary", id=key, project_id=None if project is None else world.projects[project],
            is_library=project is None, name=name, description="", color_band=at == 1, sort_order=at, metadata="{}",
        )  # fmt: skip
    values = VALUES
    for at, (code, depth, under) in enumerate((("B", 0, None), ("A", 0, None), ("a.1", 1, 1), ("Ü", 0, None))):
        await world.add(
            "oe_schedule_code_value", id=values[at], dictionary_id=DICTIONARY,
            parent_id=None if under is None else values[under], code=code, label=f"label {at}", color="#ff0000",
            depth=depth, sort_order=0,
        )  # fmt: skip
    await world.add(
        "oe_schedule_code_assignment", activity_id=activity, dictionary_id=DICTIONARY, value_id=values[2]
    )  # fmt: skip
    for key, at, options in (("zone", 1, '["north", "süd"]'), ("crew", 1, "[]"), ("note", 0, "[]")):
        world.objects[f"udf_{key}"] = await world.add(
            "oe_schedule_udf", project_id=world.projects["shared"], key=key, label=key.title(), value_type="enum",
            enum_values=options, sort_order=at, metadata="{}",
        )  # fmt: skip
    for at, (weight, share) in enumerate(((Decimal("1"), Decimal("0")), (Decimal("2.3456"), Decimal("33.333")))):
        for of in (activity, foreign):
            await world.add(
                "oe_schedule_activity_step", activity_id=of, name=f"step {at}", weight=weight,
                percent_complete=share, sort_order=1 - at, is_milestone=bool(at), metadata="{}",
            )  # fmt: skip


async def around(world: World, schedule: Any, activity: Any) -> None:
    """Schedules with broken links and with a file they came from, and rows that hang on them."""
    ann, ben, shared = world.people["ann"], world.people["ben"], world.projects["shared"]
    source = {
        "format": "xer", "filename": "Süd.xer", "sha256": "ab", "size_bytes": 1200, "imported_at": "2026-02-01T08:00:00",
        "activity_count": 3, "extra": 1,
    }  # fmt: skip
    await schedule(RING, "shared", 9)
    await schedule(
        IMPORTED, "shared", 10, metadata=json.dumps({"import_source": source, "scheduling_profile_id": PROFILE})
    )
    past = {"start_date": "2025-02-03", "end_date": "2025-02-14"}
    links = json.dumps(["not an id", str(ID.format(70))])
    under = []
    for at, (parent, progress, days, code, limit) in enumerate(
        (
            (1, "150", 5, "A", "must_start_on"),
            (0, "-3", -2, "A.1", None),
            (None, "12.50", 0, "A.x", "as_late_as_possible"),
            (2, "a'b", 3, "", None),
            (None, "0", 4, "", "finish_no_later"),
        )
    ):
        await activity(
            of=RING, id=WIDE.format(20 + at), progress_pct=progress, duration_days=days, wbs_code=code,
            constraint_type=limit, sort_order=at, boq_position_ids=links if at == 0 else "[]", **past,
        )  # fmt: skip
        if parent is not None:
            under.append((WIDE.format(20 + parent), WIDE.format(20 + at)))
    await world.db.executemany("UPDATE oe_schedule_activity SET parent_id = $1 WHERE id = $2", under)
    await world.db.execute("UPDATE oe_schedule_activity SET parent_id = $1 WHERE id = $2", CODED, WIDE.format(24))
    for at, (before, after, kind, lag) in enumerate(
        (
            (20, 21, "FS", 0),
            (21, 22, "ss", -2),
            (22, 22, "FS", 1),
            (23, 20, "XY", 0),
            (None, 23, "FS", 0),
            (22, 20, "", 3),
        )
    ):
        await world.add(
            "oe_schedule_relationship", id=WIDE.format(40 + at), schedule_id=RING, metadata="{}", lag_days=lag,
            predecessor_id=CODED if before is None else WIDE.format(before), successor_id=WIDE.format(after),
            relationship_type=kind,
        )  # fmt: skip
    dates = (
        {"source_dates": {"start": "2025-02-03", "finish": "2025-02-10", "duration_days": 5}, "msp_uid": 7},
        {"source_dates": {"start": "2025-02-03T08:00", "finish": "2025-02-14"}, "msp_uid": "", "xer_task_id": "T-1"},
        {"source_dates": {"start": None, "finish": "2025-13-01"}, "import_row": "12"},
        {"source_dates": "none"},
        {},
    )
    parents = (None, 50, 50, None, 53)
    for at, (known, code) in enumerate(zip(dates, ("01", "01.009", "01.010", "", ""), strict=True)):
        await activity(
            of=IMPORTED, id=WIDE.format(50 + at), wbs_code=code, sort_order=at, metadata=json.dumps(known),
            parent_id=None if parents[at] is None else WIDE.format(parents[at]), revision=at,
            activity_type=" " if at == 3 else "task",
            resources=json.dumps(
                [
                    {"type": "labor", "total_cost": "120.505"},
                    {"type": "labor", "total_cost": 0, "units": "3", "rate": 12.5},
                    {"type": "material", "total_cost": 9},
                    {"type": "labor", "units": "x"},
                ]
            ), **past,
        )  # fmt: skip
    for at, (owner, scope, project, name, first) in enumerate(
        (
            (ann, "private", None, "mine", False),
            (ben, "private", None, "bens own", True),
            (ben, "workspace", None, "for all", False),
            (ben, "project", shared, "a team one", False),
            (ben, "project", None, "of no project", False),
            (ann, "private", None, "Übersicht", True),
        )
    ):
        await world.add(
            "oe_schedule_layout", id=WIDE.format(60 + at), owner_id=owner, schedule_id=MAIN, project_id=project,
            name=name, share_scope=scope, is_default=first, spec=json.dumps({"b": 1, "a": [None, 2.5]}), metadata="{}",
        )  # fmt: skip
    for at, spi in enumerate((None, Decimal("0.987"), Decimal("1"))):
        for of, project in ((MAIN, "shared"), (FOREIGN, "foreign")):
            await world.add(
                "oe_schedule_evm_snapshot", schedule_id=of, project_id=world.projects[project],
                data_date=f"2026-0{4 - at}-01", pv=Decimal("1000.5") * at, ev=Decimal("0.0001"), bac=Decimal("99999"),
                spi=spi, recorded_at=START + timedelta(days=at, microseconds=at),
            )  # fmt: skip
    for key, project, name, first, rule in (
        (PROFILE, "shared", "Baustelle", False, "longest_path"),
        (WIDE.format(8), "mine", "Vorgabe", True, "total_float"),
    ):
        await world.add(
            "oe_schedule_scheduling_profile", id=key, project_id=world.projects[project], name=name, description="",
            is_default=first, progress_mode="progress_override", lag_calendar="predecessor", open_ends="own_finish",
            critical_rule=rule, critical_float_threshold=2, metadata="{}",
        )  # fmt: skip
    # A profile of another project does not count.
    await world.db.execute(
        "UPDATE oe_schedule_schedule SET metadata = $1 WHERE id = $2",
        json.dumps({"scheduling_profile_id": PROFILE}),
        FOREIGN,
    )
    for of in (CODED, FOREIGN_CODED):
        for at, share in enumerate((Decimal("33.333"), Decimal("0"), Decimal("100"))):
            await world.add(
                "oe_schedule_progress_entry", task_id=of, recorded_at=START - timedelta(days=at), progress_percent=share,
                notes="Decke über EG" if at else None, photo_attachment_ids="[]", device="mobile",
                actual_start_date="2026-03-02" if at == 1 else None,
            )  # fmt: skip
        for at, (kind, value) in enumerate(
            (("number", Decimal("12.5")), ("date", "2026-03-02"), ("bool", False), ("text", "Süd"), ("enum", None))
        ):
            field = await world.add(
                "oe_schedule_udf", project_id=world.projects["mine"], key=f"{kind}{of[-2:]}", label=kind, value_type=kind,
                enum_values="[]", sort_order=at, metadata="{}",
            )  # fmt: skip
            column = f"value_{kind}" if at < 4 else "value_text"
            await world.add("oe_schedule_udf_value", activity_id=of, udf_id=field, **{column: value})
    for key, of, rule, predicate in (
        (LINK, CODED, None, json.dumps({"kind": "eq", "a": [1, None]})),
        (FOREIGN_LINK, FOREIGN_CODED, UNKNOWN, None),
    ):
        await world.add(
            "oe_schedule_eac_link", id=key, task_id=of, rule_id=rule, predicate_json=predicate, mode="exact_match",
            matched_element_count=3, last_resolved_at=None if predicate else START,
        )  # fmt: skip
    await world.add(
        "oe_schedule_baseline", id=WIDE.format(9), schedule_id=LATE, project_id=world.projects["company"], name="first",
        baseline_date="2026-03-02", snapshot_data="{}", is_active=True, metadata="{}",
    )  # fmt: skip
    await schedule(PLAN, "company", 11)
    await schedule(PLAN_LINKED, "company", 12)
    for at, (start, end, pct, actual, floating) in enumerate(
        (
            ("2026-03-02", "2026-03-13", "33.3", None, None),
            ("2026-03-02T00:00:00", "2026-03-31", "0", "2026-03-20", 0),
            ("2026-02-02", "2026-02-13", "100", None, -2),
            ("2026-04-01", "2026-03-01", "", None, None),
        )
    ):
        planned = WIDE.format(81 + at)
        await activity(
            of=PLAN, id=planned, wbs_code=f"P{at}", start_date=start, end_date=end, progress_pct=pct,
            actual_start=actual, actual_end="2026-02-13" if at == 2 else None, total_float=floating, sort_order=at % 2,
            is_critical=floating == 0,
        )  # fmt: skip
    for day, share in ((1, "10.5"), (6, "45.125"), (20, "90")):
        await world.add(
            "oe_schedule_progress_entry", task_id=WIDE.format(81), recorded_at=START.replace(month=3, day=day),
            progress_percent=Decimal(share), photo_attachment_ids="[]", device="mobile",
        )  # fmt: skip
    for key, of, mode in ((WIDE.format(85), WIDE.format(82), "excluded"), (WIDE.format(86), None, "exact_match")):
        task = of or await activity(of=PLAN_LINKED, id=WIDE.format(87))
        await world.add(
            "oe_schedule_eac_link", id=key, task_id=task, predicate_json="{}", mode=mode, matched_element_count=0,
        )  # fmt: skip


async def outlined(schedule: Any, activity: Any) -> None:
    """Programmes that are no record of progress, so that a change leaves no snapshot: one in use, one a draft."""
    await schedule(OUTLINE, "shared", 11, schedule_type="what_if", end_date="2025-06-30")
    await schedule(DRAFTED, "shared", 12, schedule_type="what_if", status="draft")
    await schedule(FOREIGN_DRAFT, "foreign", 13, schedule_type="what_if", status="draft")
    first = {"activity_id": NODE["sub"], "type": "FS", "lag_days": 2}
    rows: tuple[tuple[str, str | None, str, dict[str, Any]], ...] = (
        ("phase", None, "1", {"activity_type": "summary"}),
        ("walls", "phase", "1.1", {"progress_pct": "50", "duration_days": 4}),
        ("slab", "phase", "1.2", {"activity_type": "summary", "duration_days": 3}),
        ("sub", "slab", "1.2.1", {"end_date": "2025-05-30", "duration_days": 0}),
        ("roof", None, "2", {"dependencies": json.dumps([first, "plain", {"activity_id": "x"}])}),
        ("tiles", "roof", "2.1", {"dependencies": json.dumps([{**first, "activity_id": NODE["walls"]}])}),
        ("handover", None, "x", {"activity_type": "milestone", "metadata": json.dumps({"milestone_event": "Übergabe"})}),
        (
            "reached", None, "", {
                "activity_type": "finish_milestone", "status": "completed", "progress_pct": "100",
                "metadata": json.dumps({"a": 1, "milestone_reached_at": "2025-03-01", "b": 2.5}),
            },
        ),
        ("silent", None, "", {"activity_type": "milestone", "status": "completed", "progress_pct": "100"}),
        (
            "paused", None, "", {
                "status": "suspended", "progress_pct": "40", "remaining_duration": 5, "calendar_id": CALENDAR,
                "boq_position_ids": json.dumps([POSITION]), "bim_element_ids": json.dumps(["wall-9", "wall-8"]),
            },
        ),
        ("waiting", None, "", {"calendar_id": CALENDAR, "progress_pct": "33.3335", "activity_code": "ACT-041"}),
    )  # fmt: skip
    for at, (key, parent, code, more) in enumerate(rows):
        row = {"start_date": "2025-02-03", "end_date": "2025-02-14", "name": f"{key} ü", "sort_order": at, **more}
        await activity(of=OUTLINE, id=NODE[key], parent_id=parent and NODE[parent], wbs_code=code, **row)
    for at in range(3):
        await activity(of=DRAFTED, id=NEAR.format(40 + at), start_date="2025-02-03", end_date="2025-02-14")


async def held(world: World) -> None:
    """The roof waits for the walls, and the slab has an order."""
    await world.add(
        "oe_schedule_work_order", id=ORDER, activity_id=NODE["slab"], code="WO-1", description="", assigned_to="",
        planned_cost="100.50", actual_cost="0", status="planned", metadata=json.dumps({"a": 1, "b": {"c": 2}}),
    )  # fmt: skip
    await world.add(
        "oe_schedule_relationship", id=NEAR.format(30), schedule_id=OUTLINE, metadata="{}", lag_days=0,
        predecessor_id=NODE["walls"], successor_id=NODE["roof"], relationship_type="FS",
    )  # fmt: skip


async def arrive(world: World) -> None:
    """A priced position behind a linked activity, and an instalment that waits for it."""
    shared = world.projects["shared"]
    await world.fill("oe_boq_boq", id=BILL, project_id=shared, name="linked", status="draft")
    await world.fill("oe_boq_position", id=ID.format(70), boq_id=BILL, ordinal="1", total="1000.10")
    await world.fill("oe_contracts_contract", id=CONTRACT, project_id=shared, code="SCHEDULE-1", title="linked")
    await world.fill("oe_contracts_milestone", contract_id=CONTRACT, code="M-1", name="slab", schedule_id=RING)
    for assembly, owner in ((OWN_ASSEMBLY, "ann"), (OTHER_ASSEMBLY, "stranger")):
        await world.fill("oe_assemblies_assembly", id=assembly, owner_id=world.people[owner], code=assembly[-4:])
    for contact, owner, active in ((CONTACT, "ann", True), (GONE_CONTACT, "ann", False), (THEIRS, "stranger", True)):
        keeper = world.people[owner]
        await world.fill(
            "oe_contacts_contact", id=contact, tenant_id=keeper, created_by=keeper, is_active=active,
            company_name=contact[-4:],
        )  # fmt: skip
    await world.fill(
        "oe_schedule_advanced_calendar", id=CALENDAR, project_id=shared, name="six days",
        work_days="[0, 1, 2, 3, 4, 5]", holidays='["2025-02-10"]',
    )  # fmt: skip


async def leave(world: World) -> None:
    for table, column, key in (
        ("oe_schedule_advanced_calendar", "id", CALENDAR),
        ("oe_contacts_contact", "id", CONTACT),
        ("oe_contacts_contact", "id", GONE_CONTACT),
        ("oe_contacts_contact", "id", THEIRS),
        ("oe_assemblies_assembly", "id", OWN_ASSEMBLY),
        ("oe_assemblies_assembly", "id", OTHER_ASSEMBLY),
        ("oe_contracts_milestone", "contract_id", CONTRACT),
        ("oe_contracts_contract", "id", CONTRACT),
        ("oe_boq_position", "boq_id", BILL),
        ("oe_boq_boq", "id", BILL),
    ):
        await world.db.execute(f"DELETE FROM {table} WHERE {column} = $1", key)


#: The baseline and the progress update the generated rows file under each project.
GENERATED = {
    "baseline_id": {
        "shared": "055046d4-8775-5e92-ba9a-13d228d79f28",
        "own": "9bcf0817-e4ad-5e87-ad76-5cb4d56ef26d",
        "foreign": "d23908e3-82e2-5391-997f-dd392309c3c6",
        "archived": "2c77835e-02e8-5e7e-b6d6-d0c8e76a4f55",
    },
    "update_id": {
        "shared": "82254705-18a5-5ace-9cdc-66bfdef5868b",
        "own": "21a757f8-8695-5b3e-afb2-eafd3cc65077",
        "foreign": "80ac63b0-2f73-5ea7-9401-25da60e07e61",
        "archived": "bc7767d2-04f4-58ab-b5bd-edd6318ad291",
    },
}


async def to_write(world: World) -> None:
    """A record of every kind in every project, records of "mine" in every state, and layouts."""
    for name, projects in GENERATED.items():
        world.objects |= {f"{name}_{project}": id for project, id in projects.items()}

    async def baseline(id: str, project: str) -> None:
        await world.add(
            "oe_schedule_baseline", id=id, project_id=world.projects[project], name="frozen", baseline_date="2026-03-01",
            snapshot_data="{}", is_active=True, metadata="{}",
        )  # fmt: skip

    async def progress(id: str, project: str, status: str, **values: Any) -> None:
        await world.add(
            "oe_schedule_progress", id=id, project_id=world.projects[project], update_date="2026-03-05",
            status=status, metadata="{}", **values,
        )  # fmt: skip

    world.objects["baseline_id_company"], world.objects["update_id_company"] = ID.format(68), ID.format(69)
    await baseline(ID.format(68), "company")
    await progress(ID.format(69), "company", "draft")
    await baseline(FROZEN, "mine")
    dates = {"actual_start": "2026-03-05", "actual_finish": "2026-03-09"}
    await progress(DRAFT, "mine", "draft", progress_pct="10", notes="as filed", remaining_duration="3", **dates)
    await progress(SENT, "mine", "submitted", actual_start="2026-03-05")
    await progress(DONE, "mine", "approved", notes="signed")
    await world.add(
        "oe_schedule_activity", id=PIECE, schedule_id=MINE, name="piece", description="", wbs_code="1",
        start_date="2026-03-02", end_date="2026-03-13", duration_days=10, progress_pct="0", status="not_started",
        activity_type="task", color="#0071e3", sort_order=0,
    )  # fmt: skip

    world.objects["dict_id_shared"], world.objects["value_id_shared"] = DICTIONARY, VALUES[3]
    world.objects["udf_id_shared"] = world.objects["udf_zone"]
    world.objects["dict_id_foreign"] = FOREIGN_DICTIONARY
    for at, project in enumerate(("own", "company", "foreign", "archived")):
        if project != "foreign":
            world.objects[f"dict_id_{project}"] = await world.add(
                "oe_schedule_code_dictionary", project_id=world.projects[project], is_library=False, name=f"Kind {at}",
                description="", color_band=True, sort_order=0, metadata="{}",
            )  # fmt: skip
        world.objects[f"value_id_{project}"] = await world.add(
            "oe_schedule_code_value", dictionary_id=world.objects[f"dict_id_{project}"], code="1", label="one",
            color="", depth=0, sort_order=0,
        )  # fmt: skip
        world.objects[f"udf_id_{project}"] = await world.add(
            "oe_schedule_udf", project_id=world.projects[project], key="zone", label="Zone", value_type="text",
            enum_values="[]", sort_order=0, metadata="{}",
        )  # fmt: skip
    for at, (code, under) in enumerate((("L1", None), ("L2", 0), ("L3", 1))):
        await world.add(
            "oe_schedule_code_value", id=LIBRARY_VALUES[at], dictionary_id=LIBRARY, code=code, label=f"level {at}",
            parent_id=None if under is None else LIBRARY_VALUES[under], color="#00ff00", depth=at, sort_order=at,
        )  # fmt: skip

    world.objects["layout_id_shared"] = LAYOUT
    for id, owner, project, schedule in (
        (LAYOUT, "ann", "shared", LONG),
        (THEIRS, "ben", "shared", LONG),
        (LOOSE, "ann", None, LONG),
        (ELSEWHERE, "ann", "foreign", FOREIGN),
    ):
        await world.add(
            "oe_schedule_layout", id=id, owner_id=world.people[owner], schedule_id=schedule,
            project_id=None if project is None else world.projects[project], name=f"layout {id[-2:]}",
            share_scope="project", is_default=False, spec="{}", metadata="{}",
        )  # fmt: skip

    await per_project(world)
    await w11_seed(world)


async def per_project(world: World) -> None:
    """The records the project cases of a route name: "schedule_id_own" and its like, one of each per project."""
    shared = {
        "schedule_id": RING, "activity_id": CODED, "from_id": WIDE.format(20), "to_id": WIDE.format(21),
        "draft_id": DRAFTED, "bound_id": NODE["paused"], "pred_id": WIDE.format(23),
        "succ_id": WIDE.format(24), "relationship_id": WIDE.format(40), "work_order_id": ORDER,
        "paused_id": NODE["paused"], "imported_id": IMPORTED, "profile_id": PROFILE, "boq_position_id": POSITION,
    }  # fmt: skip
    world.objects |= {f"{name}_shared": id for name, id in shared.items()}
    imported = await world.db.fetchval("SELECT metadata::text FROM oe_schedule_schedule WHERE id = $1", IMPORTED)
    for project in ("own", "company", "foreign", "archived"):
        under = world.projects[project]
        schedule = await world.fill(
            "oe_schedule_schedule", project_id=under, name="per project", schedule_type="master", status="active",
            metadata=imported,
        )  # fmt: skip
        draft = await world.fill(
            "oe_schedule_schedule", project_id=under, name="per project, a draft", schedule_type="what_if",
            status="draft", metadata="{}",
        )  # fmt: skip
        activities = {}
        for name, status in (("activity_id", "not_started"), ("pred_id", "not_started"), ("succ_id", "suspended")):
            activities[name] = await world.fill(
                "oe_schedule_activity", schedule_id=schedule, name=name, start_date="2026-03-02",
                end_date="2026-03-13", duration_days=10, progress_pct="0", status=status, activity_type="task",
            )  # fmt: skip
        first, second = activities["activity_id"], activities["pred_id"]
        bill = await world.fill("oe_boq_boq", project_id=under, name="per project", status="draft")
        position = await world.fill("oe_boq_position", boq_id=bill, ordinal="1")
        bound = await world.fill(
            "oe_schedule_activity", schedule_id=draft, name="with a position", start_date="2026-03-02",
            end_date="2026-03-13", duration_days=10, progress_pct="0", status="not_started", activity_type="task",
            boq_position_ids=json.dumps([position]),
        )  # fmt: skip
        named = activities | {
            "schedule_id": schedule, "imported_id": schedule, "paused_id": activities["succ_id"],
            "from_id": first, "to_id": second, "draft_id": draft, "bound_id": bound,
            "relationship_id": await world.fill(
                "oe_schedule_relationship", schedule_id=schedule, predecessor_id=first, successor_id=second,
                relationship_type="FS",
            ),
            "work_order_id": await world.fill("oe_schedule_work_order", activity_id=first, code="WO-P"),
            "profile_id": await world.fill(
                "oe_schedule_scheduling_profile", project_id=under, name="per project",
                progress_mode="progress_override", lag_calendar="predecessor", open_ends="own_finish",
                critical_rule="total_float",
            ),
            "boq_position_id": position,
        }  # fmt: skip
        world.objects |= {f"{name}_{project}": id for name, id in named.items()}


IN_PROJECT = f"{API}/projects/{{project_id}}"
NEW_DICTIONARY = f"{IN_PROJECT}/code-dictionaries/"
IMPORT = f"{IN_PROJECT}/code-dictionaries/import-library"
ONE_DICTIONARY = f"{API}/code-dictionaries/{{dict_id}}"
NEW_VALUE = f"{ONE_DICTIONARY}/values/"
ONE_VALUE = f"{API}/code-values/{{value_id}}"
NEW_UDF = f"{IN_PROJECT}/udfs/"
ONE_UDF = f"{API}/udfs/{{udf_id}}"
BASELINES = f"{API}/baselines/"
ONE_BASELINE = f"{API}/baselines/{{baseline_id}}"
UPDATES = f"{API}/progress-updates/"
ONE_UPDATE = f"{API}/progress-updates/{{update_id}}"
ONE_LAYOUT = f"{API}/layouts/{{layout_id}}"

NEW_BASELINE = {"name": "Vertrag", "baseline_date": "2026-03-05", "snapshot_data": {"activities": []}}
BODY = {
    "POST " + NEW_DICTIONARY: {"name": "Abschnitt"},
    "POST " + IMPORT: {"library_dictionary_id": LIBRARY},
    "PATCH " + ONE_DICTIONARY: {"description": "changed"},
    "POST " + NEW_VALUE: {"code": "N1"},
    "PATCH " + ONE_VALUE: {"label": "changed"},
    "POST " + NEW_UDF: {"key": "fresh"},
    "PATCH " + ONE_UDF: {"label": "changed"},
    "POST " + BASELINES: {"project_id": "{project_id}", **NEW_BASELINE},
    "PATCH " + ONE_BASELINE: {"is_active": False},
    "POST " + UPDATES: {"project_id": "{shared}", "update_date": "2026-03-05"},
    "PATCH " + ONE_UPDATE: {"notes": "seen", "actual_start": "2026-03-02", "actual_finish": "2026-03-09"},
}
RECORDS = dict.fromkeys(
    (
        "PATCH " + ONE_DICTIONARY,
        "POST " + NEW_VALUE,
        "PATCH " + ONE_VALUE,
        "PATCH " + ONE_UDF,
        "PATCH " + ONE_BASELINE,
        "PATCH " + ONE_UPDATE,
        "DELETE " + ONE_UPDATE,
    ),
    True,
)
BASE = {
    "DELETE " + ONE_BASELINE: ONE_BASELINE.replace("{baseline_id}", "{baseline_id_shared}"),
    "DELETE " + ONE_UPDATE: ONE_UPDATE.replace("{update_id}", "{update_id_shared}"),
    "DELETE " + ONE_LAYOUT: ONE_LAYOUT.replace("{layout_id}", "{layout_id_shared}"),
}
READERS = {
    # A layout only its owner writes.
    "DELETE " + ONE_LAYOUT: Reader(("ann",), refused=404, by="rust", admin=False),
}


def write(method: str, table: str, name: str, path: str, body: Any = None, expect: int = 0, **how: Any) -> Case:
    """A write of one row, unless `leaves` says otherwise. A refusal leaves nothing."""
    kind = {"POST": "INSERT", "PATCH": "UPDATE", "DELETE": "DELETE"}[method]
    expect = expect or {"POST": 201, "PATCH": 200, "DELETE": 204}[method]
    how.setdefault("leaves", {f"{kind} oe_schedule_{table}": 1} if expect < 300 else {})
    return Case(f"{table} {method}: {name}", path, method=method, body=body, expect=expect, **how)


def dictionaries() -> list[Case]:
    def post(name: str, body: Any, expect: int = 0, project: str = "{shared}", **how: Any) -> Case:
        return write("POST", "code_dictionary", name, NEW_DICTIONARY.format(project_id=project), body, expect, **how)

    def patch(name: str, body: Any, expect: int = 0, id: str = DICTIONARY, **how: Any) -> Case:
        return write("PATCH", "code_dictionary", name, f"{API}/code-dictionaries/{id}", body, expect, **how)

    def copy(name: str, library: str = LIBRARY, expect: int = 0, project: str = "{shared}", **how: Any) -> Case:
        both = {"INSERT oe_schedule_code_dictionary": 1, "INSERT oe_schedule_code_value": 3}
        how.setdefault("leaves", both if expect == 0 else {})
        body = {"library_dictionary_id": library}
        return write("POST", "code_dictionary", name, IMPORT.format(project_id=project), body, expect, **how)

    every = {"name": "Los", "description": 'Ein "Los"\n', "color_band": False, "sort_order": 100000}
    return [
        post("every field", every),
        post("a name with blanks", {"name": " Gewerk "}),
        post("the name is taken", {"name": "Gewerk"}, 409, by="python"),
        post("the name of another project", {"name": "Kind 0"}),
        post("no name", {}, 422, by="python"),
        post("a long name", {"name": "x" * 256}, 422, by="python"),
        post("a null", {"name": "a", "description": None}, 422, by="python"),
        post("an unknown field", {"name": "a", "colour": 1}, 422, by="python"),
        post("an order as text", {"name": "a", "sort_order": "1"}, by="python"),
        post("a foreign project", {"name": "a"}, 404, "{foreign}"),
        post("sent twice", {"name": "Los"}, again=409),
        post("at once", {"name": "Los"}, together=4, statuses=(201, 409)),
        patch("every field", every),
        patch("its own name", {"name": "Gewerk"}, leaves={}),
        patch("nothing", {}, leaves={}),
        patch("a name that is taken", {"name": "Bauteil"}, 409, by="python"),
        patch("a null", {"name": None}, 500, by="python", leaves={}),
        patch("of a library", {"name": "x"}, 404, LIBRARY),
        patch("unknown", {"name": "x"}, 404, UNKNOWN),
        patch("unknown, German", {"name": "x"}, 404, UNKNOWN, headers={"Accept-Language": "de"}),
        patch("someone else's", {"name": "x"}, 404, FOREIGN_DICTIONARY),
        patch("twice", {"sort_order": 9}, again=200),
        patch("at once", {"description": "d"}, together=4),
        copy("a tree into a project of one's own", project="{mine}"),
        copy("a whole tree"),
        copy("not a library", DICTIONARY, 404),
        copy("unknown", UNKNOWN, 404),
        copy("unknown, German", UNKNOWN, 404, headers={"Accept-Language": "de"}),
        copy("into a foreign project", expect=404, project="{foreign}"),
        copy("twice", again=409),
        copy("at once", together=4, statuses=(201, 409)),
    ]


def code_values() -> list[Case]:
    def post(name: str, body: Any, expect: int = 0, id: str = DICTIONARY, **how: Any) -> Case:
        return write("POST", "code_value", name, NEW_VALUE.format(dict_id=id), body, expect, **how)

    def patch(name: str, body: Any, expect: int = 0, id: str = VALUES[3], **how: Any) -> Case:
        return write("PATCH", "code_value", name, ONE_VALUE.format(value_id=id), body, expect, **how)

    every = {"code": "C.1", "label": "Ü ß", "color": "#123456", "sort_order": 7}
    return [
        post("every field", {**every, "parent_id": VALUES[2]}, check=lambda body: body["depth"] == 2),
        post("at the root", every),
        post("a null parent", {"code": "n", "parent_id": None}),
        post("a parent of elsewhere", {"code": "n", "parent_id": LIBRARY_VALUES[0]}, 422),
        post("an unknown parent, German", {"code": "n", "parent_id": UNKNOWN}, 422, headers={"Accept-Language": "de"}),
        post("the code of a sibling", {"code": "A"}, 409, by="python"),
        post("the code of a child at the root", {"code": "a.1"}),
        post("no code", {"code": ""}, 422, by="python"),
        post("into a library", {"code": "n"}, 404, LIBRARY),
        post("into someone else's", {"code": "n"}, 404, FOREIGN_DICTIONARY),
        post("into nothing", {"code": "n"}, 404, UNKNOWN),
        post("twice", {"code": "n"}, again=409),
        post("at once", {"code": "n", "parent_id": VALUES[1]}, together=4, statuses=(201, 409)),
        patch("every field", every),
        patch("the same", {"code": "Ü", "sort_order": 0}, leaves={}),
        patch("nothing", {}, leaves={}),
        patch("the code of a sibling", {"code": "A"}, 409, by="python"),
        patch("a null", {"label": None}, 500, by="python", leaves={}),
        patch("unknown", {"label": "x"}, 404, UNKNOWN),
        patch("unknown, German", {"label": "x"}, 404, UNKNOWN, headers={"Accept-Language": "de"}),
        patch("of a library", {"label": "x"}, 404, LIBRARY_VALUES[0]),
        patch("twice", {"label": "x"}, again=200),
        patch("at once", {"label": "x"}, together=4),
    ]


def fields_of_users() -> list[Case]:
    def post(name: str, body: Any, expect: int = 0, project: str = "{shared}", **how: Any) -> Case:
        return write("POST", "udf", name, NEW_UDF.format(project_id=project), body, expect, **how)

    def patch(name: str, body: Any, expect: int = 0, id: str = "{udf_id_shared}", **how: Any) -> Case:
        return write("PATCH", "udf", name, ONE_UDF.format(udf_id=id), body, expect, **how)

    every = {"key": "crane_2", "label": "Kran", "value_type": "enum", "enum_values": ["a", "ü", ""], "sort_order": 3}
    return [
        post("every field", every),
        post("the key is taken", {"key": "zone"}, 409, by="python"),
        post("a key with a capital", {"key": "Zone"}, 422, by="python"),
        post("a key from a digit", {"key": "1a"}, 422, by="python"),
        post("no such type", {"key": "a", "value_type": "list"}, 422, by="python"),
        post("too many choices", {"key": "a", "enum_values": ["x"] * 501}, 422, by="python"),
        post("a number for a choice", {"key": "a", "enum_values": [1]}, 422, by="python"),
        post("a foreign project", {"key": "a"}, 404, "{foreign}"),
        post("twice", {"key": "a"}, again=409),
        post("at once", {"key": "a"}, together=4, statuses=(201, 409)),
        patch("every field", {"label": "Zone ß", "enum_values": ["süd", "north"], "sort_order": 9}),
        patch("the same", {"label": "Zone", "enum_values": ["north", "süd"], "sort_order": 1}, leaves={}),
        patch("no choices", {"enum_values": []}),
        patch("nothing", {}, leaves={}),
        patch("its key", {"key": "other"}, 422, by="python"),
        patch("a null", {"enum_values": None}, 500, by="python", leaves={}),
        patch("unknown", {"label": "x"}, 404, UNKNOWN),
        patch("unknown, German", {"label": "x"}, 404, UNKNOWN, headers={"Accept-Language": "de"}),
        patch("someone else's", {"label": "x"}, 404, "{udf_id_foreign}"),
        patch("twice", {"label": "x"}, again=200),
        patch("at once", {"label": "x"}, together=4),
    ]


def baselines() -> list[Case]:
    def post(what: str, expect: int = 0, project: str = "{mine}", **values: Any) -> Case:
        how = {key: values.pop(key) for key in ("by", "who", "again", "together", "leaves", "headers") if key in values}
        body = {"project_id": project, **NEW_BASELINE, **values}
        return write("POST", "baseline", what, BASELINES, body, expect, **how)

    def patch(name: str, body: Any, expect: int = 0, id: str = FROZEN, **how: Any) -> Case:
        return write("PATCH", "baseline", name, ONE_BASELINE.format(baseline_id=id), body, expect, **how)

    def delete(name: str, expect: int = 0, id: str = FROZEN, **how: Any) -> Case:
        how.setdefault("who", "admin")
        return write("DELETE", "baseline", name, ONE_BASELINE.format(baseline_id=id), None, expect, **how)

    snapshot = {"b": [1, 2.5, None, True], "a": {" deep ": " kept "}, "ü": "ß"}
    return [
        post(
            "every field",
            schedule_id=MINE,
            name="  Vertrag  ",
            baseline_date=" 2026-03-05 ",
            snapshot_data=snapshot,
            is_active=False,
            created_by=UNKNOWN,
            metadata={"k": "v"},
        ),  # fmt: skip
        post("no schedule", schedule_id=None, snapshot_data={}),
        post("a schedule of another project", 404, schedule_id=MAIN),
        post("an unknown schedule, German", 404, schedule_id=UNKNOWN, headers={"Accept-Language": "de"}),
        post("a key with blanks", snapshot_data={" a ": 1}, by="python"),
        post("a blank name", 422, name="   ", by="python"),
        post("no snapshot", 422, snapshot_data=None, by="python"),
        post("a null flag", 422, is_active=None, by="python"),
        post("an author that is none", 422, created_by="me", by="python"),
        post("a foreign project", 404, "{foreign}"),
        post("twice", again=201, leaves={"INSERT oe_schedule_baseline": 2}),
        post("at once", together=4, leaves={"INSERT oe_schedule_baseline": 4}),
        patch("off", {"is_active": False}),
        patch("as it is", {"is_active": True}),
        patch("nothing", {}, leaves={}),
        patch("a name is not taken", {"name": "x"}, leaves={}),
        patch("a null", {"is_active": None}, 500, by="python", leaves={}),
        patch("unknown", {}, 404, UNKNOWN, by="python"),
        patch("unknown, German", {}, 404, UNKNOWN, by="python", headers={"Accept-Language": "de"}),
        patch("someone else's", {"is_active": False}, 404, "{baseline_id_foreign}"),
        patch("twice", {"is_active": False}, again=200),
        patch("at once", {"is_active": False}, together=4),
        delete("by an administrator"),
        delete("by the owner of the project", 403, who="ann"),
        delete("unknown", 404, UNKNOWN, by="python"),
        delete("twice", again=404),
        delete("at once", together=4, statuses=(204, 404)),
    ]


def progress_updates() -> list[Case]:
    def post(what: str, expect: int = 0, project: str = "{mine}", **values: Any) -> Case:
        how = {key: values.pop(key) for key in ("by", "who", "again", "together", "leaves", "headers") if key in values}
        body = {"project_id": project, "update_date": "2026-03-05", **values}
        return write("POST", "progress", what, UPDATES, body, expect, **how)

    def patch(name: str, body: Any, expect: int = 0, id: str = DRAFT, **how: Any) -> Case:
        return write("PATCH", "progress", name, ONE_UPDATE.format(update_id=id), body, expect, **how)

    def delete(name: str, expect: int = 0, id: str = DRAFT, **how: Any) -> Case:
        return write("DELETE", "progress", name, ONE_UPDATE.format(update_id=id), None, expect, **how)

    every = {
        "progress_pct": "12.345", "actual_start": " 2026-03-02 ", "actual_finish": "2026-03-09",
        "remaining_duration": 5, "notes": "  Büro \n", "status": "submitted", "metadata": {"k": [1, "ü"]},
    }  # fmt: skip
    return [
        post("every field", activity_id=PIECE, **every, submitted_by=UNKNOWN, approved_by=UNKNOWN),
        post(
            "nulls",
            activity_id=None,
            progress_pct=None,
            actual_start=None,
            actual_finish=None,
            remaining_duration=None,
            notes=None,
        ),  # fmt: skip
        *(post(f"progress {value}", progress_pct=value) for value in (0, 100, 50.5, "0.005", "99.995", "7.10")),
        post("more than all", 422, progress_pct="100.1", by="python"),
        post("less than nothing", 422, progress_pct=-1, by="python"),
        post("an exponent", progress_pct="1e1", by="python"),
        post("a finish before the start", 422, actual_start="2026-03-09", actual_finish="2026-03-02", by="python"),
        post("a day that is none", 422, actual_start="2026-02-30", by="python"),
        post("a moment for a day", actual_start="2026-03-02T10:00:00Z", by="python"),
        post("a day far ahead", 422, update_date="2999-01-01", by="python"),
        post("a null status", 422, status=None, by="python"),
        post("an activity of another project", 404, activity_id=CODED),
        post("an unknown activity, German", 404, activity_id=UNKNOWN, headers={"Accept-Language": "de"}),
        post("approved without the right", 403, status="approved", by="python"),
        post("approved by an administrator", status="approved", who="admin"),
        post("a foreign project", 404, "{foreign}"),
        post("approved and foreign, without the right", 403, "{foreign}", status="approved", by="python"),
        post("twice", again=201, leaves={"INSERT oe_schedule_progress": 2}),
        post("at once", together=4, leaves={"INSERT oe_schedule_progress": 4}),
        patch("every field", every),
        patch(
            "cleared", dict.fromkeys(("progress_pct", "actual_start", "actual_finish", "remaining_duration", "notes"))
        ),
        patch("as it is", {"notes": "as filed"}),
        patch("nothing", {}, leaves={}),
        patch("unknown fields only", {"colour": "red"}, leaves={}),
        patch("moved", {"project_id": UNKNOWN}, 422, by="python"),
        patch("a null status", {"status": None}, 500, by="python", leaves={}),
        patch("a finish before the stored start", {"actual_finish": "2026-03-01"}, 422),
        patch("a start after the stored finish", {"actual_start": "2026-03-10"}, 422),
        patch("approved without the right", {"status": "approved"}, 403, SENT, by="python"),
        patch("approved by an administrator", {"status": "approved"}, id=SENT, who="admin"),
        patch("notes of an approved one", {"notes": "later"}, id=DONE),
        patch("an approved one", {"progress_pct": 1}, 409, DONE),
        patch("an approved one, German", {"status": "approved"}, 409, DONE, headers={"Accept-Language": "de"}),
        patch("unknown", {}, 404, UNKNOWN),
        patch("someone else's", {"notes": "x"}, 404, "{update_id_foreign}"),
        patch("twice", {"notes": "x"}, again=200),
        patch("at once", {"notes": "x"}, together=4),
        delete("a draft"),
        delete("an approved one", id=DONE),
        delete("unknown", 404, UNKNOWN),
        delete("unknown, German", 404, UNKNOWN, headers={"Accept-Language": "de"}),
        delete("someone else's", 404, "{update_id_foreign}"),
        delete("twice", again=404),
        delete("at once", together=4, statuses=(204, 404)),
    ]


def layouts() -> list[Case]:
    def delete(name: str, expect: int = 0, id: str = LAYOUT, **how: Any) -> Case:
        return write("DELETE", "layout", name, ONE_LAYOUT.format(layout_id=id), None, expect, **how)

    return [
        delete("of the owner"),
        delete("of no project", id=LOOSE),
        delete("of another person", 404, THEIRS),
        delete("by an administrator", 404, who="admin"),
        delete("in a project now closed to the owner", 404, ELSEWHERE),
        delete("unknown", 404, UNKNOWN),
        delete("unknown, German", 404, UNKNOWN, headers={"Accept-Language": "de"}),
        delete("twice", again=404),
        delete("at once", together=4, statuses=(204, 404)),
    ]


WRITES = [*dictionaries(), *code_values(), *fields_of_users(), *baselines(), *progress_updates(), *layouts()]


LINKS = f"{API}/schedules/{{}}/relationships/"
ONE_LINK = f"{API}/relationships/{{}}"
STEPS_OF = f"{API}/activities/{{}}/percent-type/"
CODES_OF = f"{API}/activities/{{}}/codes/"
FIELDS_OF = f"{API}/activities/{{}}/udf-values/"
BULK = f"{API}/schedules/{{}}/codes/bulk-assign/"
PROFILES = f"{API}/scheduling-profiles/"
ASSIGNED = f"{API}/schedules/{{}}/scheduling-profile"
RESTORE = f"{API}/schedules/{{}}/import-source/restore"
ONE_PROFILE = f"{API}/scheduling-profiles/{{profile_id}}"
NEW_LINK = f"{API}/schedules/{{schedule_id}}/relationships/"
THE_LINK = f"{API}/relationships/{{relationship_id}}"
MEASURED = f"{API}/activities/{{activity_id}}/percent-type/"
BODY |= {
    "POST " + NEW_LINK: {"predecessor_id": "{pred_id}", "successor_id": "{succ_id}"},
    "PATCH " + THE_LINK: {"lag_days": 3},
    "PUT " + MEASURED: {"percent_complete_type": "physical"},
    "POST " + MEASURED + "preview/": {"percent_complete_type": "units"},
    "PUT " + API + "/activities/{activity_id}/codes/": {"assignments": []},
    "PUT " + API + "/activities/{activity_id}/udf-values/": {"values": []},
    "POST " + API + "/schedules/{schedule_id}/codes/bulk-assign/": {
        "dictionary_id": "{dict_id}", "value_id": "{value_id}", "activity_ids": ["{activity_id}"],
    },
    "POST " + PROFILES: {"project_id": "{project_id}", "name": "Neu"},
    "PUT " + API + "/schedules/{schedule_id}/scheduling-profile": {"profile_id": None},
}  # fmt: skip
BASE |= {
    "DELETE " + NEW_LINK: f"{API}/schedules/{RING}/relationships/"
    f"?predecessor_id={WIDE.format(20)}&successor_id={WIDE.format(21)}",
}
RECORDS |= dict.fromkeys(
    (
        "POST " + NEW_LINK,
        "DELETE " + NEW_LINK,
        "PATCH " + THE_LINK,
        "DELETE " + THE_LINK,
        "PUT " + MEASURED,
        "POST " + MEASURED + "preview/",
        "PUT " + API + "/activities/{activity_id}/codes/",
        "PUT " + API + "/activities/{activity_id}/udf-values/",
        "POST " + API + "/schedules/{schedule_id}/codes/bulk-assign/",
        "POST " + API + "/schedules/{schedule_id}/import-source/restore",
        "PUT " + API + "/schedules/{schedule_id}/scheduling-profile",
        "DELETE " + ONE_PROFILE,
        "DELETE " + ONE_DICTIONARY,
        "DELETE " + ONE_VALUE,
        "DELETE " + ONE_UDF,
    ),
    True,
)
LINKED = {"INSERT oe_schedule_relationship": 1, "UPDATE oe_schedule_activity": 1}
UNLINKED = {"DELETE oe_schedule_relationship": 1, "UPDATE oe_schedule_activity": 1}
LOGGED = {"INSERT oe_activity_log": 1}


def act(name: str, method: str, path: str, expect: int = 200, body: Any = None, **how: Any) -> Case:
    """A change that names what it leaves; a refusal leaves nothing."""
    how.setdefault("leaves", {})
    return Case(name, path, method=method, body=body, expect=expect, **how)


def ends(before: int | str, after: int) -> dict[str, str]:
    first = before if isinstance(before, str) else WIDE.format(before)
    return {"predecessor_id": first, "successor_id": WIDE.format(after)}


def links() -> list[Case]:
    ring = LINKS.format(RING)
    between = ring + "?predecessor_id={}&successor_id={}"
    one = ONE_LINK.format(WIDE.format(40))
    return [
        act("link: new", "POST", ring, 201, ends(23, 24), leaves=LINKED),
        act(
            "link: the same ends again", "POST", ring, 201, ends(23, 20),
            leaves={"UPDATE oe_schedule_relationship": 1, "UPDATE oe_schedule_activity": 1},
        ),
        act("link: to itself", "POST", ring, 400, ends(23, 23)),
        act("link: closing a circle", "POST", ring, 400, ends(20, 21)),
        act("link: an activity of another programme", "POST", ring, 404, ends(CODED, 24)),
        act("link: lag too large", "POST", ring, 422, {**ends(23, 24), "lag_days": 10**7}, by="python"),
        act("link: foreign schedule", "POST", LINKS.format(FOREIGN), 404, ends(23, 24)),
        act("link: by a viewer", "POST", ring, 403, ends(23, 24), who="viewer"),
        act("link changed: lag", "PATCH", one, 200, {"lag_days": 3},
            leaves={"UPDATE oe_schedule_relationship": 1, "UPDATE oe_schedule_activity": 1}),
        act("link changed: unknown", "PATCH", ONE_LINK.format(UNKNOWN), 404, {"lag_days": 3}),
        act("link removed", "DELETE", one, 204, leaves=UNLINKED),
        act("link removed: unknown", "DELETE", ONE_LINK.format(UNKNOWN), 404),
        act("link between removed", "DELETE", between.format(WIDE.format(20), WIDE.format(21)), 204, leaves=UNLINKED),
        act("link between: none", "DELETE", between.format(WIDE.format(21), WIDE.format(20)), 404),
        act("link between: foreign", "DELETE", LINKS.format(FOREIGN) + f"?predecessor_id={UNKNOWN}&successor_id={BENS}",
            404),
        act("link changed: nothing sent", "PATCH", one, 200, {},
            leaves={"UPDATE oe_schedule_relationship": 1, "UPDATE oe_schedule_activity": 1}),
        act("link changed: by a viewer", "PATCH", one, 403, {"lag_days": 3}, who="viewer"),
        act("link removed: by a viewer", "DELETE", one, 403, who="viewer"),
        act("link between: by a viewer", "DELETE", between.format(WIDE.format(20), WIDE.format(21)), 403,
            who="viewer"),
    ]  # fmt: skip


def imported() -> list[Case]:
    moved = {"UPDATE oe_schedule_activity": 2, "UPDATE oe_schedule_schedule": 1, **LOGGED}
    return [
        act("source dates restored", "POST", RESTORE.format(IMPORTED), 200, leaves=moved),
        act("source dates: not imported", "POST", RESTORE.format(MAIN), 404),
        act("source dates: foreign", "POST", RESTORE.format(FOREIGN), 404),
        act("source dates: by a viewer", "POST", RESTORE.format(IMPORTED), 403, who="viewer"),
    ]


def measured() -> list[Case]:
    written = {"UPDATE oe_schedule_activity": 1}
    path = STEPS_OF.format(CODED)
    return [
        act("percent type set", "PUT", path, 200, {"percent_complete_type": "physical"}, leaves=written),
        act("percent type by units without a budget", "POST", path + "preview/", 200,
            {"percent_complete_type": "units"}, check=lambda body: len(body["evm_warnings"]) == 1),
        act("percent type of nothing", "PUT", STEPS_OF.format(UNKNOWN), 404, {"percent_complete_type": "units"}),
        act("percent type: foreign", "PUT", STEPS_OF.format(FOREIGN_CODED), 404, {"percent_complete_type": "units"}),
        act("percent type: unheard of", "PUT", path, 422, {"percent_complete_type": "cost"}, by="python"),
        act("percent type: by a viewer", "PUT", path, 403, {"percent_complete_type": "units"}, who="viewer"),
        act("percent type preview: by a viewer", "POST", path + "preview/", 403, {"percent_complete_type": "units"},
            who="viewer"),
    ]  # fmt: skip


def given() -> list[Case]:
    def codes(name: str, expect: int, *pairs: tuple[str, str], at: str = CODED, **how: Any) -> Case:
        body = {"assignments": [{"dictionary_id": d, "value_id": v} for d, v in pairs]}
        return act(f"codes given: {name}", "PUT", CODES_OF.format(at), expect, body, **how)

    def bulk(
        name: str, expect: int, *activities: str, value: str = VALUES[1], of: str = DICTIONARY, **how: Any
    ) -> Case:
        body = {"dictionary_id": of, "value_id": value, "activity_ids": list(activities)}
        return act(f"codes in bulk: {name}", "POST", BULK.format(MAIN), expect, body, **how)

    def fields(name: str, expect: int, value: Any, at: str = CODED, **how: Any) -> Case:
        body = {"values": [{"udf_id": "{udf_id_shared}", "value": value}]}
        return act(f"own value: {name}", "PUT", FIELDS_OF.format(at), expect, body, **how)

    other = ID.format(21)
    swapped = {"DELETE oe_schedule_code_assignment": 1, "INSERT oe_schedule_code_assignment": 1}
    return [
        codes("another value", 200, (DICTIONARY, VALUES[0]), leaves=swapped),
        codes("none", 200),
        codes("one dictionary twice", 422, (DICTIONARY, VALUES[0]), (DICTIONARY, VALUES[1])),
        codes("a foreign dictionary", 422, (FOREIGN_DICTIONARY, VALUES[0])),
        codes("a value of elsewhere", 422, (DICTIONARY, LIBRARY_VALUES[0])),
        codes("of a foreign activity", 404, at=FOREIGN_CODED),
        bulk("two activities", 200, CODED, other, CODED, leaves={
            "DELETE oe_schedule_code_assignment": 1, "INSERT oe_schedule_code_assignment": 2}),
        bulk("a foreign activity", 422, CODED, FOREIGN_CODED),
        bulk("a foreign dictionary", 404, CODED, of=FOREIGN_DICTIONARY),
        bulk("a value of elsewhere", 422, CODED, value=LIBRARY_VALUES[0]),
        fields("a choice", 200, "süd", leaves={"INSERT oe_schedule_udf_value": 1}),
        fields("none", 200, None, leaves={"INSERT oe_schedule_udf_value": 1}),
        fields("no such choice", 422, "west", by="python"),
        fields("of a foreign activity", 404, "süd", at=FOREIGN_CODED),
        codes("by a viewer", 403, who="viewer"),
        bulk("by a viewer", 403, CODED, who="viewer"),
        fields("by a viewer", 403, "süd", who="viewer"),
    ]  # fmt: skip


def removed() -> list[Case]:
    whole = {
        "DELETE oe_schedule_code_dictionary": 1,
        "DELETE oe_schedule_code_value": 4,
        "DELETE oe_schedule_code_assignment": 1,
    }
    branch = {"DELETE oe_schedule_code_value": 2, "DELETE oe_schedule_code_assignment": 1}

    def gone(what: str, path: str, expect: int = 204, **how: Any) -> Case:
        return act(f"removed: {what}", "DELETE", f"{API}/{path}", expect, **how)

    return [
        gone("a dictionary", f"code-dictionaries/{DICTIONARY}", leaves=whole),
        gone("a library", f"code-dictionaries/{LIBRARY}", 404),
        gone("a foreign dictionary", f"code-dictionaries/{FOREIGN_DICTIONARY}", 404),
        gone("a value and what is under it", f"code-values/{VALUES[1]}", leaves=branch),
        gone("a value of a library", f"code-values/{LIBRARY_VALUES[0]}", 404),
        gone("a field", "udfs/{udf_id_shared}", leaves={"DELETE oe_schedule_udf": 1}),
        gone("a foreign field", "udfs/{udf_id_foreign}", 404),
        gone("a field by a viewer", "udfs/{udf_id_shared}", 403, who="viewer"),
        gone("a dictionary by a viewer", f"code-dictionaries/{DICTIONARY}", 403, who="viewer"),
        gone("a value by a viewer", f"code-values/{VALUES[1]}", 403, who="viewer"),
    ]


def profiles() -> list[Case]:
    added = {"INSERT oe_schedule_scheduling_profile": 1, **LOGGED}
    assigned = {"UPDATE oe_schedule_schedule": 1, **LOGGED}

    def new(name: str, expect: int, project: str = "{shared}", **how: Any) -> Case:
        body = {"project_id": project, "name": name, "is_default": True, "critical_float_threshold": 3}
        return act(f"profile added: {name}", "POST", PROFILES, expect, body, **how)

    def assign(what: str, schedule: str, profile: str | None, expect: int = 200, **how: Any) -> Case:
        return act(
            f"profile assigned: {what}", "PUT", ASSIGNED.format(schedule), expect, {"profile_id": profile}, **how
        )

    return [
        new("Neu", 201, leaves=added),
        new("Neue Vorgabe", 201, "{mine}", leaves={"UPDATE oe_schedule_scheduling_profile": 1, **added}),
        new("Baustelle", 409),
        new("Fremd", 404, "{foreign}"),
        act("profile removed", "DELETE", PROFILES + PROFILE, 204,
            leaves={"DELETE oe_schedule_scheduling_profile": 1, **LOGGED}),
        act("profile removed: unknown", "DELETE", PROFILES + UNKNOWN, 404),
        assign("one of the project", MAIN, PROFILE, leaves=assigned),
        assign("taken away", IMPORTED, None, leaves=assigned),
        assign("of another project", MAIN, WIDE.format(8), 404),
        assign("to a foreign schedule", FOREIGN, PROFILE, 404),
        new("Gast", 403, who="viewer"),
        act("profile removed: by a viewer", "DELETE", PROFILES + PROFILE, 403, who="viewer"),
        assign("by a viewer", MAIN, PROFILE, 403, who="viewer"),
    ]  # fmt: skip


ONE_ACTIVITY = f"{API}/activities/{{}}"
MOVED, SHARE = ONE_ACTIVITY + "/move/", ONE_ACTIVITY + "/progress/"
OF_ACTIVITY = f"{API}/activities/{{activity_id}}"
BODY |= {
    "POST " + OF_ACTIVITY + "/move/": {"to_top_level": True},
    "PATCH " + OF_ACTIVITY + "/progress/": {"progress_pct": 40},
}
RECORDS |= dict.fromkeys(
    (
        "DELETE " + OF_ACTIVITY,
        "DELETE " + API + "/schedules/{schedule_id}/activities/",
        "POST " + OF_ACTIVITY + "/move/",
        "PATCH " + OF_ACTIVITY + "/progress/",
    ),
    True,
)
GERMAN = {"Accept-Language": "de"}


def heard(events: int) -> dict[str, int]:
    """The deliveries of the webhook that the events of a change leave."""
    return {"INSERT oe_integrations_delivery": events, "UPDATE oe_integrations_delivery": events}


def refused(name: str, method: str, path: str, expect: int, body: Any = None, by: str = "python") -> list[Case]:
    """What Python words, in both languages."""
    return [
        act(name, method, path, expect, body, by=by),
        act(f"{name}, German", method, path, expect, body, by=by, headers=GERMAN),
    ]


def taken_out() -> list[Case]:
    def gone(what: str, node: str, expect: int = 204, tail: str = "", **how: Any) -> Case:
        path = ONE_ACTIVITY.format(NODE.get(node, node)) + tail
        return act(f"activity removed: {what}", "DELETE", path, expect, **{"who": "manager", **how})

    deleted, updated = "DELETE oe_schedule_activity", "UPDATE oe_schedule_activity"
    ended = {"UPDATE oe_schedule_schedule": 1}
    empty = f"{API}/schedules/{{}}/activities/"
    return [
        # The end of the programme follows the last work, which is the one below the slab.
        gone("the first of a section", "walls", leaves={
            deleted: 1, updated: 1, "DELETE oe_schedule_relationship": 1, **ended, **heard(2),
        }),
        gone("a section, its children move up", "phase", leaves={deleted: 1, updated: 2, **ended, **heard(2)}),
        gone("a section with all below", "phase", tail="?cascade=true", leaves={
            deleted: 4, "DELETE oe_schedule_work_order": 1, updated: 2, "DELETE oe_schedule_relationship": 1, **ended, **heard(3),
        }),
        gone("cascade of a single one", "tiles", tail="?cascade=true", leaves={deleted: 1, **ended, **heard(2)}),
        gone("the latest", "sub", leaves={deleted: 1, updated: 1, **ended, **heard(2)}),
        gone("twice", "tiles", again=404, leaves={deleted: 1, **ended, **heard(2)}),
        gone("at once", "tiles", together=3, statuses=(204, 404), python_repeats=True,
            leaves={deleted: 1, **ended, "INSERT oe_integrations_delivery": 2}),
        gone("in a ring", WIDE.format(20), leaves=None),
        gone("a ring with all below", WIDE.format(20), tail="?cascade=1", leaves=None),
        gone("cascade by a word", "tiles", 422, "?cascade=perhaps", by="python"),
        gone("unknown", UNKNOWN, 404, by="python"),
        gone("unknown, German", UNKNOWN, 404, by="python", headers=GERMAN),
        gone("foreign", FOREIGN_CODED, 404, who="ann"),
        gone("by a viewer", "tiles", 403, who="viewer"),
        act("programme emptied", "DELETE", empty.format(DRAFTED), who="manager", leaves={deleted: 3, **heard(1)},
            check=lambda body: body == {"schedule_id": DRAFTED, "deleted": 3}),
        act("programme emptied twice", "DELETE", empty.format(DRAFTED), who="manager", again=200, leaves=None),
        act("programme emptied: in use", "DELETE", empty.format(OUTLINE), 409, who="manager", by="python"),
        act("programme emptied: in use, German", "DELETE", empty.format(OUTLINE), 409, who="manager", by="python",
            headers=GERMAN),
        act("programme emptied: foreign", "DELETE", empty.format(FOREIGN_DRAFT), 404, who="manager"),
        act("programme emptied: unknown", "DELETE", empty.format(UNKNOWN), 404, who="manager"),
        act("programme emptied: by a viewer", "DELETE", empty.format(DRAFTED), 403, who="viewer"),
    ]  # fmt: skip


def moves() -> list[Case]:
    def move(what: str, node: str, body: Any, rows: int = 0, expect: int = 200, **how: Any) -> Case:
        if expect == 200:
            left = {"UPDATE oe_schedule_activity": rows, **heard(1)} if rows else {}
            how.setdefault("leaves", left)
        return act(f"move: {what}", "POST", MOVED.format(NODE.get(node, node)), expect, body, **how)

    def coded_as(code: str, parent: str | None) -> Any:
        return lambda body: (body["wbs_code"], body["parent_id"]) == (code, parent and NODE[parent])

    def beside(node: str, position: str) -> dict[str, str]:
        return {"target_id": NODE[node], "position": position}

    top = {"to_top_level": True}
    phase = {"parent_id": NODE["phase"]}
    return [
        move("before its sibling", "slab", beside("walls", "before"), 3, check=coded_as("1.1", "phase")),
        move("after its sibling", "walls", beside("slab", "after"), 3, check=coded_as("1.2", "phase")),
        move("into another section", "slab", {"parent_id": NODE["roof"]}, 4, check=coded_as("2.2", "roof")),
        move("to the top", "slab", top, 9, check=coded_as("8", None)),
        move("beside one of another section", "tiles", beside("walls", "before"), 5),
        move("where it is", "walls", beside("slab", "before")),
        move("the last to the top", "waiting", top),
        move("with nulls", "slab", {**phase, "target_id": None, "position": None, "to_top_level": False}),
        move("in a ring", WIDE.format(22), top, leaves=None),
        move("an old numbering", WIDE.format(52), {"parent_id": WIDE.format(53)}, leaves=None),
        move("twice", "slab", top, again=200, leaves=None),
        move("by a viewer", "slab", top, expect=403, who="viewer"),
        move("a foreign one", FOREIGN_CODED, top, expect=404),
        *(
            case
            for name, node, body, status in (
                ("under itself", "phase", phase, 422),
                ("under one of its own", "phase", {"parent_id": NODE["sub"]}, 422),
                ("beside one of its own", "phase", beside("walls", "after"), 422),
                ("beside nothing", "slab", {"target_id": UNKNOWN, "position": "after"}, 404),
                ("under one of another programme", "slab", {"parent_id": CODED}, 404),
                ("nowhere", "slab", {}, 422),
                ("to two places", "slab", {**top, **phase}, 422),
                ("without a side", "slab", {"target_id": NODE["walls"]}, 422),
                ("a side of nothing", "slab", {**top, "position": "after"}, 422),
                ("with a field too many", "slab", {**top, "x": 1}, 422),
                ("no activity", UNKNOWN, top, 404),
            )
            for case in refused(f"move: {name}", "POST", MOVED.format(NODE.get(node, node)), status, body)
        ),
    ]


def shares() -> list[Case]:
    def share(what: str, node: str, value: Any, rows: int = 0, expect: int = 200, **how: Any) -> Case:
        if expect == 200:
            how.setdefault("leaves", {"UPDATE oe_schedule_activity": rows, **heard(2)} if rows else None)
        path = SHARE.format(NODE.get(node, node))
        return act(f"progress: {what}", "PATCH", path, expect, {"progress_pct": value}, **how)

    def shows(status: str, value: float) -> Any:
        return lambda body: (body["status"], body["progress_pct"]) == (status, value)

    return [
        share("begun", "roof", 12.5, 1, check=shows("in_progress", 12.5)),
        share("back to nothing", "roof", 0, 1, check=shows("not_started", 0.0)),
        share("carried up", "walls", 33.3, 2, check=shows("in_progress", 33.3)),
        share("carried up two levels", "sub", 100, 3, check=shows("completed", 100.0)),
        share("carried round a ring", WIDE.format(22), 40, leaves=None),
        share("done, nothing before it", "tiles", 100, 2),
        share("done before what comes first", "roof", 100, expect=409, by="python"),
        share("done before what comes first, German", "roof", 100.0, expect=409, by="python", headers=GERMAN),
        share("milestone reached", "handover", 100,
              check=lambda body: body["metadata_"]["milestone_reached_at"] == TODAY.isoformat()),
        share("milestone reached twice", "handover", 100, again=200),
        share("milestone still reached", "reached", 100, 1),
        share("milestone open again", "reached", 80,
              check=lambda body: list(body["metadata_"]) == ["a", "b"]),
        share("milestone open again, never announced", "silent", 80, 1),
        share("of no recorded work", CODED, 40, leaves=None),
        share("too much", "roof", 100.1, expect=422, by="python"),
        share("less than nothing", "roof", -1, expect=422, by="python"),
        share("as a text", "roof", "40", by="python"),
        share("next to nothing", "roof", 0.00005, by="python"),
        share("nothing named", "roof", None, expect=422, by="python"),
        share("of nothing", UNKNOWN, 1, expect=404, by="python"),
        share("foreign", FOREIGN_CODED, 1, expect=404),
        share("by a viewer", "roof", 1, expect=403, who="viewer"),
    ]  # fmt: skip


NEW_ACTIVITY = {"name": " Estrich ", "start_date": "2025-02-10", "end_date": "2025-02-21", "duration_days": 10}
ORDERS = ONE_ACTIVITY + "/work-orders/"
ONE_ORDER = f"{API}/work-orders/{{}}"
BODY |= {
    "POST " + API + "/schedules/": {"project_id": "{project_id}", "name": "Neu"},
    "POST " + API + "/schedules/{schedule_id}/activities/": NEW_ACTIVITY,
    "POST " + OF_ACTIVITY + "/link-position/": {"boq_position_id": "{boq_position_id}"},
    "PATCH " + OF_ACTIVITY + "/bim-links/": {"bim_element_ids": ["a"]},
    "POST " + OF_ACTIVITY + "/work-orders/": {"code": "WO-9"},
    "PATCH " + API + "/work-orders/{work_order_id}": {"code": "WO-9"},
    "POST " + OF_ACTIVITY + "/suspend/": {"reason": "Frost"},
    "POST " + OF_ACTIVITY + "/resume/": {},
}
RECORDS |= dict.fromkeys(
    (
        "POST " + API + "/schedules/{schedule_id}/activities/",
        "POST " + OF_ACTIVITY + "/link-position/",
        "DELETE " + OF_ACTIVITY + "/link-position/{boq_position_id}/",
        "PATCH " + OF_ACTIVITY + "/bim-links/",
        "POST " + OF_ACTIVITY + "/work-orders/",
        "PATCH " + API + "/work-orders/{work_order_id}",
        "POST " + OF_ACTIVITY + "/suspend/",
        "POST " + OF_ACTIVITY + "/resume/",
    ),
    True,
)

# A route whose success needs the record in one state, or a query, names it here.
RECORDS |= {
    "DELETE " + NEW_LINK: NEW_LINK + "?predecessor_id={from_id}&successor_id={to_id}",
    "DELETE " + API + "/schedules/{schedule_id}/activities/": "draft_id",
    "DELETE " + OF_ACTIVITY + "/link-position/{boq_position_id}/": API
    + "/activities/{bound_id}/link-position/{boq_position_id}/",
    "POST " + OF_ACTIVITY + "/resume/": "paused_id",
    "POST " + API + "/schedules/{schedule_id}/import-source/restore": "imported_id",
}
# The position in the body has to be one of the project that is asked.
BASE["POST " + OF_ACTIVITY + "/link-position/"] = f"{API}/activities/{NODE['walls']}/link-position/"
# Python words these in the language of the user.
MISSING = dict.fromkeys(
    (
        "PATCH " + ONE_BASELINE,
        "DELETE " + OF_ACTIVITY,
        "PATCH " + API + "/work-orders/{work_order_id}",
        *(
            f"{method} {OF_ACTIVITY}/{path}"
            for method, path in (
                ("POST", "move/"),
                ("PATCH", "progress/"),
                ("POST", "link-position/"),
                ("DELETE", "link-position/{boq_position_id}/"),
                ("PATCH", "bim-links/"),
                ("POST", "suspend/"),
                ("POST", "resume/"),
                ("POST", "work-orders/"),
            )
        ),
    ),
    "python",
)


def programmes() -> list[Case]:
    def new(what: str, expect: int = 201, project: str = "{shared}", **how: Any) -> Case:
        body = {"project_id": project, "name": what, **how.pop("body", {})}
        if expect == 201:
            how.setdefault("leaves", {"INSERT oe_schedule_schedule": 1, **heard(1)})
        return act(f"programme added: {what}", "POST", f"{API}/schedules/", expect, body, **how)

    dates = {"start_date": "2025-02-03", "end_date": "2025-12-19", "data_date": "as of today"}
    calendar = {"calendar": {"work_days": [0, 1], "exceptions": ["20250501"]}}
    return [
        new("the least"),
        new(" all of it ", body={**dates, "description": " ü ", "schedule_type": "what_if", "created_by": UNKNOWN,
                                 "metadata": {"a": 1.5, "_approved_changes_handled": [1]}}),
        new("with a calendar", body={"metadata": calendar}, by="python"),
        new("with an archive", 422, body={"metadata": {"_schedule_archive": []}}, by="python"),
        new("the wrong way round", 422, body={**dates, "end_date": "2025-01-01"}, by="python"),
        new("a day there is not", 422, body={"start_date": "2025-02-30"}, by="python"),
        new("no name", 422, body={"name": "  "}, by="python"),
        new("foreign", 404, "{foreign}"),
        new("by a viewer", 403, who="viewer"),
    ]  # fmt: skip


def activities() -> list[Case]:
    path = f"{API}/schedules/{OUTLINE}/activities/"
    ended = {"UPDATE oe_schedule_schedule": 1}

    def new(what: str, expect: int = 201, moved: int = 0, by: str = "rust", **more: Any) -> Case:
        left: Any = {"INSERT oe_schedule_activity": 1, **ended, **heard(2)}
        if moved:
            left["UPDATE oe_schedule_activity"] = moved
        if links := more.get("dependencies"):
            left["INSERT oe_schedule_relationship"] = len({link["activity_id"] for link in links})
        how: dict[str, Any] = {"leaves": left} if expect == 201 else {}
        return act(f"activity added: {what}", "POST", path, expect, {**NEW_ACTIVITY, **more}, by=by, **how)

    money = {"cost_planned": "10.5", "cost_actual": 0.33335, "budgeted_units": "7", "installed_units": 2.25}
    rest = {
        "status": "in_progress", "progress_pct": 12.5, "activity_type": "summary", "task_type": "install",
        "color": "red", "description": " ü ", "percent_complete_type": "units", "remaining_duration": 3,
        "activity_code": " A-1 ", "metadata": {"k": [1, None]}, "bim_element_ids": [" wall-1 "], "sort_order": 77,
        "resources": [{"name": " crew ", "x": 1}, {"name": "crane", "type": "m", "allocation_pct": 50}],
        "boq_position_ids": [POSITION, POSITION], "wbs_code": " 9.9 ",
    }  # fmt: skip
    links = [
        {"activity_id": NODE["walls"]},
        {"activity_id": NODE["sub"], "type": "SS", "lag_days": -2},
        {"activity_id": NODE["walls"], "type": "FF", "lag_days": 4},
    ]
    return [
        new("at the end"),
        new("into a section", 201, 7, parent_id=NODE["phase"]),
        new("under a single one", 201, 5, parent_id=NODE["tiles"]),
        new("all of it", **rest),
        new("with money", **money),
        new("with links", 201, 1, dependencies=links),
        new("zero days", duration_days=0, activity_type="milestone"),
        new("a constraint", constraint_type="CS_MSO", constraint_date=" 2025-02-12 "),
        new("a constraint by name", constraint_type=" Must_Finish_On ", constraint_date=" "),
        new("no constraint", constraint_type="", constraint_date=None),
        new("a moment as the day of a constraint", constraint_date="2025-02-12T08:00", by="python"),
        new("an unknown constraint", 422, constraint_type="soon", by="python"),
        new("for a contact", assignee_id=CONTACT, assignee_text="ignored"),
        new("for a name", assignee_text=" Kolonne 2 "),
        new("for a contact out of use", 422, assignee_id=GONE_CONTACT, by="python"),
        new("for a contact of another", 404, assignee_id=THEIRS, by="python"),
        new("with a duration to count", duration_days=None, by="python"),
        new("five places of money", cost_planned="1.00005"),
        new("too much money", 422, cost_planned="1000000000000.01", by="python"),
        new("a code in use", 409, wbs_code="1.1", by="python"),
        new("a section of elsewhere", 404, parent_id=CODED, by="python"),
        new("a link to elsewhere", 404, dependencies=[{"activity_id": CODED}], by="python"),
        new("a position of nowhere", 404, boq_position_ids=[UNKNOWN], by="python"),
        new("an end before the start", 422, end_date="2025-01-01", by="python"),
        act("activity added: to a draft", "POST", f"{API}/schedules/{DRAFTED}/activities/", 201, NEW_ACTIVITY,
            leaves={
                "INSERT oe_schedule_activity": 1,
                "UPDATE oe_schedule_schedule": 1,
                "INSERT oe_integrations_delivery": 2,
                "UPDATE oe_integrations_delivery": 2,
            }),
        act("activity added: foreign", "POST", f"{API}/schedules/{FOREIGN}/activities/", 404, NEW_ACTIVITY),
        act("activity added: nowhere", "POST", f"{API}/schedules/{UNKNOWN}/activities/", 404, NEW_ACTIVITY),
        act("activity added: by a viewer", "POST", path, 403, NEW_ACTIVITY, who="viewer"),
    ]  # fmt: skip


def linked() -> list[Case]:
    one = {"UPDATE oe_schedule_activity": 1, **heard(1)}
    to = ONE_ACTIVITY + "/link-position/"
    models = ONE_ACTIVITY + "/bim-links/"

    def position(what: str, node: str, key: str, expect: int = 200, **how: Any) -> Case:
        body = {"boq_position_id": key}
        path = to.format(NODE.get(node, node))
        return act(f"position linked: {what}", "POST", path, expect, body, leaves=one if expect == 200 else {}, **how)

    def freed(what: str, node: str, key: str, expect: int = 200, **how: Any) -> Case:
        path = f"{to.format(NODE.get(node, node))}{key}/"
        return act(f"position freed: {what}", "DELETE", path, expect, leaves=one if expect == 200 else {}, **how)

    def elements(what: str, node: str, body: Any, expect: int = 200, **how: Any) -> Case:
        path = models.format(NODE.get(node, node))
        return act(f"elements: {what}", "PATCH", path, expect, body, leaves=one if expect == 200 else {}, **how)

    return [
        position("new", "walls", POSITION),
        position("already", "paused", POSITION, 409, by="python"),
        position("of nowhere", "walls", UNKNOWN, 404, by="python"),
        position("foreign", FOREIGN_CODED, POSITION, 404),
        position("by a viewer", "walls", POSITION, 403, who="viewer"),
        freed("one", "paused", POSITION),
        freed("not linked", "walls", POSITION, 404, by="python"),
        freed("foreign", FOREIGN_CODED, POSITION, 404),
        freed("by a viewer", "paused", POSITION, 403, who="viewer"),
        elements("others", "paused", {"bim_element_ids": [" b ", "a", "a"]}),
        elements("more", "paused", {"bim_element_ids": ["c", "wall-8", "c", "ü"], "mode": "add"}),
        elements("more where there are none", "walls", {"bim_element_ids": ["c", "c"], "mode": "add"}),
        elements("none", "paused", {}),
        elements("another way", "paused", {"mode": "drop"}, 422, by="python"),
        elements("foreign", FOREIGN_CODED, {"bim_element_ids": []}, 404),
        elements("by a viewer", "paused", {"bim_element_ids": []}, 403, who="viewer"),
    ]


def orders() -> list[Case]:
    added = {"INSERT oe_schedule_work_order": 1, **heard(1)}
    changed = {"UPDATE oe_schedule_work_order": 1, **heard(1)}

    def new(what: str, body: Any, expect: int = 201, node: str = "slab", **how: Any) -> Case:
        path = ORDERS.format(NODE.get(node, node))
        how.setdefault("leaves", added if expect == 201 else {})
        return act(f"order added: {what}", "POST", path, expect, {"code": "WO-2", **body}, **{"who": "manager", **how})

    def patch(what: str, body: Any, expect: int = 200, key: str = ORDER, **how: Any) -> Case:
        how.setdefault("leaves", changed if expect == 200 else {})
        return act(f"order changed: {what}", "PATCH", ONE_ORDER.format(key), expect, body, **{"who": "manager", **how})

    full = {
        "code": " WO-3 ", "description": " ü ", "assigned_to": "crew", "planned_start": "soon", "actual_end": "",
        "planned_cost": "12.340", "actual_cost": 7.5, "status": "issued", "metadata": {"x": 1.5},
        "boq_position_id": POSITION, "activity_id": UNKNOWN,
    }  # fmt: skip
    return [
        new("the least", {}),
        new("all of it", full),
        new("of one's own assembly", {"assembly_id": OWN_ASSEMBLY}, who="ann"),
        new("of another's assembly", {"assembly_id": OTHER_ASSEMBLY}, 404, by="python"),
        new("of any assembly", {"assembly_id": OTHER_ASSEMBLY}, who="admin"),
        new("of no assembly", {"assembly_id": UNKNOWN}, 404, who="admin", by="python"),
        new("a position of nowhere", {"boq_position_id": UNKNOWN}, 404, by="python"),
        new("too dear", {"planned_cost": "1000000000000.1"}, 422, by="python"),
        new("less than nothing", {"actual_cost": -1}, 422, by="python"),
        new("for nothing", {}, 404, node=UNKNOWN, by="python"),
        new("foreign", {}, 404, node=FOREIGN_CODED, who="ann"),
        new("by a viewer", {}, 403, who="viewer"),
        patch("one field", {"status": "completed"}),
        patch("all of it", {**full, "planned_end": None, "assembly_id": None}),
        patch("more metadata", {"metadata": {"b": 3, "z": "ü"}}),
        patch("nothing", {}, leaves={}),
        patch("the same", {"code": "WO-1"}),
        patch("no code", {"code": None}, 500, by="python", leaves=None),
        patch("another's assembly", {"assembly_id": OTHER_ASSEMBLY}, 404, by="python"),
        patch("unknown", {"code": "x"}, 404, UNKNOWN, by="python"),
        patch("by a viewer", {"code": "x"}, 403, who="viewer"),
    ]


def paused() -> list[Case]:
    one = {"UPDATE oe_schedule_activity": 1, **heard(1)}

    def step(what: str, verb: str, node: str, body: Any, expect: int = 200, **how: Any) -> Case:
        path = f"{ONE_ACTIVITY.format(NODE.get(node, node))}/{verb}/"
        return act(f"{verb}: {what}", "POST", path, expect, body, leaves=one if expect == 200 else {}, **how)

    return [
        step("the plain week", "suspend", "walls", {"reason": " Frost ", "effective_date": "2025-02-05"}),
        step("a week of six days and a holiday", "suspend", "waiting", {},
             check=lambda body: body["remaining_duration"] == 6),
        step("no day known", "suspend", "roof", {"effective_date": ""}),
        step("done already", "suspend", "reached", {}, 409, by="python"),
        step("held already", "suspend", "paused", {}, 409, by="python"),
        step("a field too many", "suspend", "walls", {"x": 1}, 422, by="python"),
        step("foreign", "suspend", FOREIGN_CODED, {}, 404),
        step("by a viewer", "suspend", "walls", {}, 403, who="viewer"),
        step("over a holiday", "resume", "paused", {"effective_date": "2025-02-07"},
             check=lambda body: body["end_date"] == "2025-02-14"),
        step("before the start", "resume", "paused", {"effective_date": "2025-01-07"}),
        step("no day named", "resume", "paused", {}),
        step("a moment", "resume", "paused", {"effective_date": "2025-02-07T10:00:00Z"}),
        step("not held", "resume", "walls", {}, 409, by="python"),
        step("foreign", "resume", FOREIGN_CODED, {}, 404),
        step("by a viewer", "resume", "paused", {}, 403, who="viewer"),
    ]  # fmt: skip


CHANGES = [
    *programmes(), *activities(), *linked(), *orders(), *paused(),
    *links(), *imported(), *measured(), *given(), *removed(), *profiles(), *taken_out(), *moves(), *shares()
]  # fmt: skip


def nothing(body: Any) -> bool:
    return body in ([], {"items": [], "total": 0, "offset": 0, "limit": 1000})


EMPTY = [
    Case("no schedules", f"{API}/schedules/?project_id={{shared}}", check=lambda body: body["total"] == 0),
    Case("no baselines", f"{API}/baselines/?project_id={{shared}}", check=nothing),
    Case("no progress", f"{API}/progress-updates/?project_id={{shared}}", check=nothing),
    Case("no totals", f"{API}/stats/?project_id={{shared}}", check=lambda body: body["total_activities"] == 0),
    Case("no critical path", f"{API}/critical-path/?project_id={{shared}}", check=nothing),
    Case("no linked activity", f"{BY_ELEMENT}?project_id={{shared}}&element_id=wall-1", check=nothing),
]


def by_schedule(name: str, template: str) -> list[Case]:
    def case(label: str, who: str, key: str, expect: int = 200, **how: Any) -> Case:
        return Case(f"{name}: {label}", template.format(key), who=who, expect=expect, **how)

    return [
        case("own team", "ann", MAIN),
        case("administrator", "admin", FOREIGN),
        case("foreign", "stranger", MAIN, 404),
        case("foreign, default company", "clerk", FOREIGN),
        case("archived project", "lead", ARCHIVED),
        case("empty schedule", "ann", BARE),
        case("unknown", "ann", UNKNOWN, 404, by="python"),
    ]


def listed(path: str, key: str, foreign: str) -> list[Case]:
    """A list under one record: the owner's, a foreign one, and one that is not there."""
    return [
        Case(f"own {path}", API + path.format(key), check=lambda body: len(body) > 0),
        Case(f"administrator {path}", API + path.format(foreign), who="admin"),
        Case(f"someone else's {path}", API + path.format(foreign), expect=404),
        Case(f"unknown {path}", API + path.format(UNKNOWN), expect=404, by="python"),
    ]


def of(key: str, tail: str) -> str:
    return f"{API}/schedules/{key}/{tail}"


def of_schedule(tail: str) -> list[Case]:
    """A read of one schedule by its team, an administrator and somebody outside the project."""
    return [
        Case(f"{tail}: own", of(MAIN, tail)),
        Case(f"{tail}: administrator", of(FOREIGN, tail), who="admin"),
        Case(f"{tail}: owner", of(ARCHIVED, tail), who="lead"),
        Case(f"{tail}: nothing in it", of(BARE, tail)),
        Case(f"{tail}: somebody outside", of(MAIN, tail), who="stranger", expect=404),
        Case(f"{tail}: someone else's", of(FOREIGN, tail), expect=404),
        Case(f"{tail}: unknown", of(UNKNOWN, tail), expect=404, by="python"),
    ]


def names(*wanted: str) -> Any:
    return lambda body: [row["name"] for row in body] == list(wanted)


def suggests(code: str) -> Any:
    return lambda body: body == {"wbs_code": code}


NEXT, PHASES = "next-wbs-code/", f"{API}/labor-cost-by-phase/?project_id="
V2 = "/api/v2/"
AROUND = [
    *(
        case
        for tail in (
            "clean-preview", "delete-impact/", "evm-snapshots/", "layouts/", NEXT, "scheduling-profile",
            "snapshot-envelope",
        )
        for case in of_schedule(tail)
    ),
    *listed("/activities/{}/udf-values/", CODED, FOREIGN_CODED),
    Case("revision", f"{API}/activities/{WIDE.format(52)}/revision/", check=lambda body: body["revision"] == 2),
    Case("revision, someone else's", f"{API}/activities/{FOREIGN_CODED}/revision/", expect=404),
    Case("revision, unknown", f"{API}/activities/{UNKNOWN}/revision/", expect=404, by="python"),
    Case(
        "history", f"{V2}schedules/tasks/{CODED}/progress-history",
        check=lambda body: [row["progress_percent"] for row in body] == [100.0, 0.0, 33.333],
    ),
    Case("history, someone else's", f"{V2}schedules/tasks/{FOREIGN_CODED}/progress-history", expect=404),
    Case("history, unknown", f"{V2}schedules/tasks/{UNKNOWN}/progress-history", expect=404, by="python"),
    Case("history of nothing", f"{V2}schedules/tasks/{WIDE.format(52)}/progress-history", check=nothing),
    Case(
        "plan against actual",
        f"{V2}schedules/{PLAN}/plan-actual?as_of_date=2026-03-07",
        who="lead",
        check=lambda body: (
            body["has_cpm"]
            and {row["wbs_code"]: row["actual_pct"] for row in body["activities"]}["P0"] == 45.12
            and len(body["activities"]) == 4
        ),
    ),
    Case("plan against actual, before anything", f"{V2}schedules/{PLAN}/plan-actual?as_of_date=2026-01-01", who="lead"),
    Case("plan against actual, after all", f"{V2}schedules/{PLAN}/plan-actual?as_of_date=2027-01-01", who="lead"),
    Case("plan against actual today", f"{V2}schedules/{PLAN}/plan-actual", who="lead", by="python"),
    Case("plan against actual on no day", f"{V2}schedules/{PLAN}/plan-actual?as_of_date=soon", "lead", 422, by="python"),
    Case(
        "plan against actual with model links",
        f"{V2}schedules/{PLAN_LINKED}/plan-actual?as_of_date=2026-03-07",
        who="lead",
        by="python",
    ),
    Case(
        "plan against actual, stranger",
        f"{V2}schedules/{PLAN}/plan-actual?as_of_date=2026-03-07",
        who="stranger",
        expect=404,
    ),
    Case(
        "plan against actual, unknown",
        f"{V2}schedules/{UNKNOWN}/plan-actual?as_of_date=2026-03-07",
        expect=404,
        by="python",
    ),
    Case("link", f"{V2}eac/schedule-links/{LINK}", check=lambda body: body["predicate_json"]["kind"] == "eq"),
    Case("link of a rule", f"{V2}eac/schedule-links/{FOREIGN_LINK}", who="admin"),
    Case("link, someone else's", f"{V2}eac/schedule-links/{FOREIGN_LINK}", expect=404),
    Case("link, unknown", f"{V2}eac/schedule-links/{UNKNOWN}", expect=404, by="python"),
    Case(
        "own layouts and the shared ones", of(MAIN, "layouts/"),
        check=names("Übersicht", "a team one", "for all", "mine"),
    ),
    Case(
        "layouts of a colleague", of(MAIN, "layouts/"), who="admin", check=names("a team one", "for all")
    ),
    Case("repairs", of(RING, "clean-preview"), check=lambda body: body["stats"]["parent_cycles_broken"] == 1),
    Case("envelope of broken links", of(RING, "snapshot-envelope")),
    Case("envelope of an import", of(IMPORTED, "snapshot-envelope")),
    Case("import source", of(IMPORTED, "import-source"), check=lambda body: body["max_finish_deviation_days"] == 4),
    Case("import source, somebody outside", of(IMPORTED, "import-source"), who="stranger", expect=404),
    Case("import source of no import", of(MAIN, "import-source"), expect=404, by="python"),
    Case("import source, unknown", of(UNKNOWN, "import-source"), expect=404, by="python"),
    Case("profile of the schedule", of(IMPORTED, "scheduling-profile"), check=lambda b: b["source"] == "schedule"),
    Case("profile of the project", of(MINE, "scheduling-profile"), check=lambda b: b["source"] == "project_default"),
    Case(
        "profile of another project", of(FOREIGN, "scheduling-profile"), who="admin",
        check=lambda b: b["source"] == "builtin",
    ),
    Case(
        "delete, as a colleague", of(OLD, "delete-impact/"), check=lambda b: b["blocked_reason"] == "permission_denied"
    ),
    Case("delete, as the owner", of(OLD, "delete-impact/"), who="ben"),
    Case("delete with a baseline", of(LATE, "delete-impact/"), who="ben"),
    Case("delete, as an administrator", of(OLD, "delete-impact/"), who="admin", check=lambda b: b["can_delete"]),
    Case("delete, not archived", of(LATE, "delete-impact/"), who="admin"),
    Case(
        "delete with an instalment", of(RING, "delete-impact/"), check=lambda b: b["payment_milestone_count"] == 1
    ),
    Case(
        "next in a section", of(IMPORTED, f"{NEXT}?parent_id={WIDE.format(50)}"), check=suggests("01.011")
    ),
    Case("next in a section without a code", of(IMPORTED, f"{NEXT}?parent_id={WIDE.format(53)}")),
    Case("next in an empty section", of(IMPORTED, f"{NEXT}?parent_id={WIDE.format(51)}"), check=suggests("01.009.1")),
    Case("next at the top", of(IMPORTED, NEXT)),
    Case("next in a ring", of(RING, f"{NEXT}?parent_id={WIDE.format(20)}")),
    Case("next beside a ring", of(RING, NEXT)),
    Case("next in a section of another schedule", of(BARE, f"{NEXT}?parent_id={CODED}"), expect=404, by="python"),
    Case("next in no section", of(BARE, f"{NEXT}?parent_id=x"), expect=422, by="python"),
    Case("labour", PHASES + "{shared}", check=lambda body: len(body["phases"]) > 5),
    Case("labour of nothing", PHASES + "{own}", who="lead"),
    Case("labour, somebody outside", PHASES + "{shared}", who="stranger", expect=404),
    Case("labour of no project", f"{API}/labor-cost-by-phase/", expect=422, by="python"),
]  # fmt: skip

ACTIVITIES = PATHS["activities"].format(MAIN)
CASES = [
    *AROUND,
    # These refuse a foreign row themselves and do not hand it to Python.
    *(replace(case, by="rust") if case.name.endswith("a row of a foreign project") else case for case in WRITTEN),
    *listed("/code-dictionaries/{}/values/", DICTIONARY, FOREIGN_DICTIONARY)[::2],
    *listed("/activities/{}/codes/", CODED, FOREIGN_CODED),
    *listed("/activities/{}/steps/", CODED, FOREIGN_CODED),
    Case("a library has no values here", f"{API}/code-dictionaries/{LIBRARY}/values/", expect=404, by="python"),
    Case("library", f"{API}/code-dictionaries/library/", check=lambda body: len(body) == 2),
    Case("dictionaries", f"{API}/projects/{{shared}}/code-dictionaries/", check=lambda body: len(body) == 3),
    Case("fields", f"{API}/projects/{{shared}}/udfs/", check=lambda body: len(body) == 3),
    *(case for name, template in PATHS.items() for case in by_schedule(name, template)),
    Case(
        "codes in the order of their numbers",
        ACTIVITIES,
        check=lambda body: (
            [row["wbs_code"] for row in body["items"] if row["wbs_code"] in ("2", "3", "10")] == ["2", "3", "3", "10"]
        ),
    ),
    Case("a page", ACTIVITIES + "?limit=5&offset=3", check=lambda body: len(body["items"]) == 5),
    Case("the largest page", ACTIVITIES + "?limit=5000"),
    Case("past the end", ACTIVITIES + "?offset=100000", check=lambda body: body["items"] == []),
    Case("limit zero", ACTIVITIES + "?limit=0", expect=422, by="python"),
    Case("limit too large", ACTIVITIES + "?limit=5001", expect=422, by="python"),
    Case("negative offset", ACTIVITIES + "?offset=-1", expect=422, by="python"),
    Case("long programme", LARGE[0], check=lambda body: body["total"] >= 100),
    Case("critical by project", f"{API}/critical-path/?project_id={{shared}}", check=lambda body: len(body) > 9),
    Case(
        "critical from the earliest start",
        PATHS["critical"].format(MAIN),
        check=lambda body: [row["early_start"] for row in body][:2] == ["0", "1"],
    ),
    Case("critical, foreign project", f"{API}/critical-path/?project_id={{foreign}}", who="clerk"),
    Case("critical, someone else's", f"{API}/critical-path/?project_id={{foreign}}", expect=404),
    Case("critical, nothing named", f"{API}/critical-path/", expect=422, by="python"),
    Case("critical, both named", PATHS["critical"].format(MAIN) + "&project_id={foreign}"),
    Case("work orders, a page", PATHS["work orders"].format(MAIN) + "&limit=1&offset=1", check=lambda b: len(b) == 1),
    Case("work orders, too many", PATHS["work orders"].format(MAIN) + "&limit=101", expect=422, by="python"),
    Case("work orders, none named", f"{API}/work-orders/", expect=422, by="python"),
    *(
        Case(f"schedules, {state}", f"{API}/schedules/?project_id={{shared}}&archive_state={state}&limit=100")
        for state in ("current", "archived", "all")
    ),
    Case("schedules, a page", f"{API}/schedules/?project_id={{shared}}&limit=2&offset=2"),
    Case("schedules, other state", f"{API}/schedules/?project_id={{shared}}&archive_state=x", expect=422, by="python"),
    Case(
        "totals",
        f"{API}/stats/?project_id={{shared}}",
        check=lambda body: body["next_milestone"]["name"] == "milestone 1" and body["delayed"] > 0,
    ),
    Case(
        "totals, only overdue milestones",
        f"{API}/stats/?project_id={{company}}",
        who="lead",
        check=lambda body: body["next_milestone"]["name"] == "overdue -40",
    ),
    Case("totals of a project without", f"{API}/stats/?project_id={{own}}&x=1", who="lead"),
    Case("element", f"{BY_ELEMENT}?project_id={{shared}}&element_id=wall-1", check=lambda body: len(body) == 2),
    Case("element of nothing", f"{BY_ELEMENT}?project_id={{shared}}&element_id=roof", check=nothing),
    Case("element not named", f"{BY_ELEMENT}?project_id={{shared}}", expect=422, by="python"),
    *WRITES,
    *CHANGES,
]

CASES += [
    Case("dependencies", LINKS.format(RING)),
    Case("dependencies, a page", LINKS.format(RING) + "?limit=2", check=lambda body: len(body) == 2),
    Case("dependencies of a schedule without", LINKS.format(BARE)),
    Case("dependencies, page too long", LINKS.format(RING) + "?limit=501", expect=422, by="python"),
    Case("dependencies of a stranger", LINKS.format(RING), who="stranger", expect=404),
    Case("dependencies of no schedule", LINKS.format(UNKNOWN), expect=404, by="python"),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "baseline POST: every field", "metadata", "snapshot_data"),
]

# The record of the first case is in a project only the lead may open.
READERS |= dict.fromkeys(
    ("GET /api/v2/schedules/{schedule_id}/plan-actual",),
    Reader(("lead", "ben"), refused=404, by="rust"),
)

# Without a day the answer is that of today, which Python words.
PLAN_ACTUAL = f"{V2}schedules/{{schedule_id}}/plan-actual"
BASE["GET " + PLAN_ACTUAL] = f"{V2}schedules/{PLAN}/plan-actual?as_of_date=2026-03-07"


# ── Lifecycle, approved changes, steps, typed progress, calendar, planned value ──

W11 = "5c4ed000-0000-4000-8000-0000000040{:02d}"
LIVE, SHELVED, BLANK = W11.format(1), W11.format(2), W11.format(3)
STEPPED, TIMED, MILE, KEPT = (W11.format(i) for i in range(4, 8))
STEP_A, STEP_B, SIX_DAYS, OTHER_DAYS = (W11.format(i) for i in range(8, 12))
FIRST_FROZEN, SECOND_FROZEN, ELEMENT_LINK = (W11.format(i) for i in range(12, 15))
AGREED, MIRRORED, SEEN = (W11.format(i) for i in range(15, 18))

MAIN_RULES, OTHER_RULES, STRUCK = (W11.format(i) for i in range(19, 22))

ONE_SCHEDULE = f"{API}/schedules/{{schedule_id}}"
CURVE = "/api/v2/schedules/{schedule_id}/snapshot-cost/curve"
BOARD = "/api/v2/schedules/{schedule_id}/dashboard"
RULES = f"{API}/scheduling-profiles/{{profile_id}}"
DISMISS = f"{API}/activities/{{activity_id}}/strike-suggestion/dismiss"
RESTORED = f"{ONE_SCHEDULE}/restore/"
PURGE = f"{ONE_SCHEDULE}/permanent/"
APPROVE = f"{ONE_SCHEDULE}/baselines/{{baseline_id}}/approve"
CHANGES_OF = f"{ONE_SCHEDULE}/approved-changes"
HANDLED = f"{CHANGES_OF}/handled"
TYPED = f"{API}/activities/{{activity_id}}/typed-progress/"
STEPS = f"{API}/activities/{{activity_id}}/steps/"
ONE_STEP = f"{API}/steps/{{step_id}}/"
DAYS_OF = f"{API}/activities/{{activity_id}}/calendar/"
PLANNED = f"{ONE_SCHEDULE}/planned-value/"
ELEMENTS = "/api/v2/eac/schedule-links/{link_id}"


async def w11_seed(world: World) -> None:
    mine = world.projects["mine"]
    for key, name, status in ((LIVE, "live", "active"), (SHELVED, "shelved", "archived"), (BLANK, "blank", "draft")):
        archive = {"_schedule_archive": {"previous_status": "completed"}} if status == "archived" else {"note": "x"}
        await world.add(
            "oe_schedule_schedule", id=key, project_id=mine, name=name, schedule_type="master", description="",
            status=status, start_date="2026-03-02", data_date="2026-03-09", metadata=json.dumps(archive),
        )  # fmt: skip
    await world.add(
        "oe_schedule_advanced_calendar", id=SIX_DAYS, project_id=mine, name="six", work_days="[0, 1, 2, 3, 4, 5]",
        holidays='["2026-03-04"]',
    )  # fmt: skip
    await world.add(
        "oe_schedule_advanced_calendar", id=OTHER_DAYS, project_id=world.projects["foreign"], name="theirs",
        work_days="[0, 1, 2]", holidays="[]",
    )  # fmt: skip
    for key, schedule, kind, measured, cost, calendar in (
        (STEPPED, LIVE, "task", "physical", Decimal("1000.5000"), SIX_DAYS),
        (TIMED, LIVE, "task", "duration", Decimal("333.3300"), None),
        (MILE, LIVE, "milestone", "physical", None, None),
        (KEPT, SHELVED, "task", "units", None, None),
    ):
        await world.add(
            "oe_schedule_activity", id=key, schedule_id=schedule, name=kind, description="", wbs_code="",
            start_date="2026-03-02", end_date="2026-03-13", duration_days=10, progress_pct="0", status="not_started",
            activity_type=kind, color="#0071e3", sort_order=0, percent_complete_type=measured, cost_planned=cost,
            calendar_id=calendar,
        )  # fmt: skip
    for at, key, weight, percent in ((1, STEP_A, "2", "50"), (2, STEP_B, "1", "0")):
        await world.add(
            "oe_schedule_activity_step", id=key, activity_id=STEPPED, name=f"step {at}", weight=Decimal(weight),
            percent_complete=Decimal(percent), sort_order=at, is_milestone=False,
        )  # fmt: skip
    for key, schedule, name, active in (
        (FIRST_FROZEN, LIVE, "B0", True),
        (SECOND_FROZEN, LIVE, "B1", False),
    ):
        await world.add(
            "oe_schedule_baseline", id=key, schedule_id=schedule, project_id=mine, name=name,
            baseline_date="2026-03-01", snapshot_data="{}", is_active=active, metadata='{"label": "x"}',
        )  # fmt: skip
    await world.add(
        "oe_schedule_baseline", id=W11.format(18), schedule_id=SHELVED, project_id=mine, name="gone",
        baseline_date="2026-03-01", snapshot_data="{}", is_active=False, metadata="{}",
    )  # fmt: skip
    await world.add(
        "oe_schedule_eac_link", id=ELEMENT_LINK, task_id=TIMED, predicate_json="{}", mode="exact_match",
        matched_element_count=0,
    )  # fmt: skip
    for key, name in ((MAIN_RULES, "usual"), (OTHER_RULES, "tight")):
        await world.add(
            "oe_schedule_scheduling_profile", id=key, project_id=mine, name=name, description="", is_default=False,
            progress_mode="retained_logic", lag_calendar="elapsed", open_ends="project_finish",
            critical_rule="total_float", critical_float_threshold=0, metadata="{}",
        )  # fmt: skip
    await world.add(
        "oe_schedule_activity", id=STRUCK, schedule_id=BLANK, name="strike", description="", wbs_code="02.1",
        start_date="2026-03-02", end_date="2026-03-06", duration_days=5, progress_pct="40", status="in_progress",
        activity_type="task", color="#0071e3", sort_order=1, cost_planned=Decimal("500.0000"),
        cost_actual=Decimal("120.1250"),
        metadata=json.dumps({"strike_suggestion": {"status": "pending", "proposed_start": "2026-03-04"}, "k": 1}),
    )  # fmt: skip
    for at, (key, days, source) in enumerate(((AGREED, 5, None), (MIRRORED, 3, None), (SEEN, 0, None))):
        await world.fill(
            "oe_changeorders_order", id=key, project_id=mine, code=f"CO-W11-{at}", title=f"w11 {at}", description="",
            reason_category="client_request", status="approved", schedule_impact_days=days, currency="EUR",
            approved_at=f"2026-02-0{at + 1}T10:00:00+00:00", metadata=json.dumps({"variation_order_id": source}),
        )  # fmt: skip


def w11() -> list[Case]:
    def case(table: str, method: str, name: str, path: str, body: Any = None, expect: int = 0, **how: Any) -> Case:
        return write(method, table, name, path, body, expect, **how)

    def patch(name: str, body: Any, expect: int = 0, id: str = LIVE, **how: Any) -> Case:
        return case("schedule", "PATCH", name, ONE_SCHEDULE.format(schedule_id=id), body, expect, **how)

    def step(name: str, body: Any, expect: int = 0, activity: str = STEPPED, **how: Any) -> Case:
        both = {"INSERT oe_schedule_activity_step": 1, "UPDATE oe_schedule_activity": 1}
        how.setdefault("leaves", both if expect == 0 else {})
        return case("activity_step", "POST", name, STEPS.format(activity_id=activity), body, expect, **how)

    def edit(name: str, body: Any, expect: int = 0, id: str = STEP_A, **how: Any) -> Case:
        both = {"UPDATE oe_schedule_activity_step": 1, "UPDATE oe_schedule_activity": 1}
        how.setdefault("leaves", both if expect == 0 else {})
        return case("activity_step", "PATCH", name, ONE_STEP.format(step_id=id), body, expect, **how)

    def typed(name: str, body: Any, expect: int = 200, activity: str = TIMED, **how: Any) -> Case:
        how.setdefault("leaves", {"UPDATE oe_schedule_activity": 1} if expect < 300 else {})
        return case("activity", "PATCH", f"typed, {name}", TYPED.format(activity_id=activity), body, expect, **how)

    def days(name: str, body: Any, expect: int = 200, activity: str = STEPPED, **how: Any) -> Case:
        how.setdefault("leaves", {"UPDATE oe_schedule_activity": 1} if expect < 300 else {})
        path = DAYS_OF.format(activity_id=activity)
        return Case(f"activity calendar: {name}", path, method="PUT", body=body, expect=expect, **how)

    def planned(name: str, query: str, expect: int = 200, id: str = LIVE, **how: Any) -> Case:
        return Case(f"planned value: {name}", PLANNED.format(schedule_id=id) + query, expect=expect, **how)

    def handled(name: str, body: Any, expect: int = 200, id: str = LIVE, **how: Any) -> Case:
        how.setdefault("leaves", {"UPDATE oe_schedule_schedule": 1} if expect < 300 else {})
        path = HANDLED.format(schedule_id=id)
        return Case(f"approved changes, handled: {name}", path, method="POST", body=body, expect=expect, **how)

    absent = {"by": "python"}
    purged = {"DELETE oe_schedule_schedule": 1, "DELETE oe_schedule_baseline": 1, "DELETE oe_schedule_activity": 1}
    approved = APPROVE.format(schedule_id=LIVE, baseline_id=SECOND_FROZEN)
    return [
        patch("name and dates", {"name": " Neu ", "end_date": "2026-04-01", "description": "d"}),
        patch("nothing", {}, leaves={}),
        patch("metadata is merged", {"metadata": {"extra": 1}}),
        patch("archived", {"status": "archived"}),
        patch("frozen", {"status": "frozen"}),
        patch("the same data date", {"data_date": "2026-03-09"}),
        Case(
            "schedule PATCH: a new data date",
            ONE_SCHEDULE.format(schedule_id=LIVE),
            method="PATCH",
            body={"data_date": "2026-03-16"},
            by="python",
        ),
        patch("another status from the archive", {"status": "active"}, 409, id=SHELVED, **absent),
        patch("end before start", {"start_date": "2026-03-05", "end_date": "2026-03-01"}, 422, **absent),
        patch("unknown", {"name": "x"}, 404, id=UNKNOWN),
        case("schedule", "PATCH", "foreign", ONE_SCHEDULE.format(schedule_id=FOREIGN), {"name": "x"}, 404),
        write(
            "DELETE",
            "schedule",
            "is archived",
            ONE_SCHEDULE.format(schedule_id=LIVE),
            leaves={"UPDATE oe_schedule_schedule": 1},
        ),
        write(
            "DELETE",
            "schedule",
            "already archived",
            ONE_SCHEDULE.format(schedule_id=SHELVED),
            leaves={"UPDATE oe_schedule_schedule": 1},
        ),
        write("DELETE", "schedule", "unknown, w11", ONE_SCHEDULE.format(schedule_id=UNKNOWN), None, 404),
        write(
            "POST",
            "schedule",
            "restored",
            RESTORED.format(schedule_id=SHELVED),
            None,
            200,
            leaves={"UPDATE oe_schedule_schedule": 1},
        ),
        write("POST", "schedule", "restore of a live one", RESTORED.format(schedule_id=LIVE), None, 200, leaves={}),
        write("POST", "schedule", "restore of nothing", RESTORED.format(schedule_id=UNKNOWN), None, 404),
        write("DELETE", "schedule", "purged", PURGE.format(schedule_id=SHELVED), who="admin", leaves=purged),
        write(
            "DELETE",
            "schedule",
            "purge of a live one",
            PURGE.format(schedule_id=LIVE),
            None,
            409,
            who="admin",
            **absent,
        ),
        write("DELETE", "schedule", "purge by the owner", PURGE.format(schedule_id=SHELVED), None, 403, **absent),
        Case("baseline approved", approved, method="POST", leaves={"UPDATE oe_schedule_baseline": 2}),
        Case(
            "baseline of another schedule",
            APPROVE.format(schedule_id=BLANK, baseline_id=SECOND_FROZEN),
            method="POST",
            expect=404,
            by="python",
            leaves={},
        ),
        Case(
            "baseline unknown",
            APPROVE.format(schedule_id=LIVE, baseline_id=UNKNOWN),
            method="POST",
            expect=404,
            by="python",
            leaves={},
        ),
        Case("approved changes", CHANGES_OF.format(schedule_id=LIVE), check=lambda b: len(b["awaiting"]) == 2),
        Case(
            "approved changes of an archive", CHANGES_OF.format(schedule_id=SHELVED), check=lambda b: not b["working"]
        ),
        Case("approved changes of nothing", CHANGES_OF.format(schedule_id=UNKNOWN), expect=404, by="python"),
        Case("approved changes, foreign", CHANGES_OF.format(schedule_id=FOREIGN), expect=404),
        handled("one", {"change_order_ids": [AGREED], "note": " seen "}),
        handled("both", {"change_order_ids": [AGREED, MIRRORED]}),
        handled("an order without days", {"change_order_ids": [SEEN]}, 404, **absent),
        handled("none", {"change_order_ids": []}, 422, **absent),
        handled("on an archive", {"change_order_ids": [AGREED]}, 409, id=SHELVED, **absent),
        step("added", {"name": "Bewehrung", "weight": "3", "percent_complete": 100}),
        step(
            "added to a duration activity",
            {"name": "n"},
            activity=TIMED,
            leaves={"INSERT oe_schedule_activity_step": 1},
        ),
        step("without a name", {}, 422, **absent),
        step("over a hundred", {"name": "n", "percent_complete": 101}, 422, **absent),
        step("unknown key", {"name": "n", "colour": 1}, 422, **absent),
        step("unknown activity", {"name": "n"}, 404, activity=UNKNOWN, **absent),
        edit("progress", {"percent_complete": "100", "name": "fertig"}),
        edit("a milestone", {"is_milestone": True}),
        edit("unknown", {"name": "x"}, 404, id=UNKNOWN, **absent),
        write(
            "DELETE",
            "activity_step",
            "removed",
            ONE_STEP.format(step_id=STEP_A),
            leaves={"DELETE oe_schedule_activity_step": 1, "UPDATE oe_schedule_activity": 1},
        ),
        write("DELETE", "activity_step", "unknown", ONE_STEP.format(step_id=UNKNOWN), None, 404, **absent),
        typed("a third", {"percent": 33.3335}),
        typed("by units", {"percent_complete_type": "units", "installed_units": "7", "budgeted_units": "9"}),
        typed("units without a budget", {"percent_complete_type": "units", "percent": 10}),
        typed("physical with steps", {"remaining_duration": 4, "data_date": "2026-03-20"}, activity=STEPPED),
        typed("complete", {"percent": 100}),
        typed("over a hundred", {"percent": 101}, 422, **absent),
        typed("unknown type", {"percent_complete_type": "x"}, 422, **absent),
        typed("unknown activity", {"percent": 1}, 404, activity=UNKNOWN, **absent),
        days("six days", {"calendar_id": SIX_DAYS}, activity=TIMED),
        days("of a milestone", {"calendar_id": SIX_DAYS}, activity=MILE),
        days("cleared", {"calendar_id": None}, by="python"),
        days("of another project", {"calendar_id": OTHER_DAYS}, 404, **absent),
        days("unknown activity", {"calendar_id": SIX_DAYS}, 404, activity=UNKNOWN, **absent),
        planned("in the middle", "?as_of=2026-03-06"),
        planned("after the end", "?as_of=2026-05-01T12:00"),
        planned("before the start", "?as_of=2026-01-01"),
        planned("of an empty schedule", "?as_of=2026-03-06", id=BLANK),
        planned("without a day", "", 422, **absent),
        planned("unknown", "?as_of=2026-03-06", 404, id=UNKNOWN, **absent),
        planned("foreign", "?as_of=2026-03-06", 404, id=FOREIGN),
        write("DELETE", "eac_link", "removed", ELEMENTS.format(link_id=ELEMENT_LINK)),
        write("DELETE", "eac_link", "unknown", ELEMENTS.format(link_id=UNKNOWN), None, 404, **absent),
    ]


CASES += w11()


def w11_views() -> list[Case]:
    def curve(name: str, id: str, expect: int = 200, **how: Any) -> Case:
        return Case(f"cost curve: {name}", CURVE.format(schedule_id=id), expect=expect, **how)

    def board(name: str, id: str, query: str = "?as_of_date=2026-03-06", expect: int = 200, **how: Any) -> Case:
        return Case(f"4d dashboard: {name}", BOARD.format(schedule_id=id) + query, expect=expect, **how)

    def listed(name: str, query: str, expect: int = 200, **how: Any) -> Case:
        return Case(f"profiles listed: {name}", f"{API}/scheduling-profiles/{query}", expect=expect, **how)

    def changed(name: str, body: Any, expect: int = 200, id: str = OTHER_RULES, **how: Any) -> Case:
        how.setdefault("leaves", {})
        path = RULES.format(profile_id=id)
        return Case(f"profile changed: {name}", path, method="PATCH", body=body, expect=expect, **how)

    def dismiss(name: str, id: str, expect: int = 200, **how: Any) -> Case:
        how.setdefault("leaves", {"UPDATE oe_schedule_activity": 1} if expect < 300 else {})
        path = DISMISS.format(activity_id=id)
        return Case(f"strike dismissed: {name}", path, method="POST", expect=expect, **how)

    absent = {"by": "python"}
    logged = {"UPDATE oe_schedule_scheduling_profile": 1, **LOGGED}
    return [
        curve("with cost", LIVE),
        curve("one activity", BLANK),
        curve("without cost", SHELVED),
        curve("unknown", UNKNOWN, 404, **absent),
        curve("foreign", FOREIGN, 404),
        board("in the middle", LIVE),
        board("one activity", BLANK, "?as_of_date=2026-03-04"),
        board("long after", BLANK, "?as_of_date=2026-09-01"),
        board("before the start", LIVE, "?as_of_date=2026-01-01"),
        board("without cost", SHELVED),
        board("a bad day", LIVE, "?as_of_date=x", 422, **absent),
        board("unknown", UNKNOWN, expect=404, **absent),
        board("foreign", FOREIGN, expect=404),
        listed("of a project", "?project_id={mine}"),
        listed("without a project", "", 422, **absent),
        changed("renamed", {"name": " loose ", "critical_float_threshold": 3}, leaves=logged),
        changed(
            "made the default", {"is_default": True}, leaves={**logged, "UPDATE oe_schedule_scheduling_profile": 2}
        ),
        changed("nothing", {"name": None}, leaves=LOGGED),
        changed("a name that is taken", {"name": "usual"}, 409),
        changed("a bad rule", {"open_ends": "x"}, 422, **absent),
        changed("unknown", {"name": "x"}, 404, id=UNKNOWN),
        dismiss("pending", STRUCK),
        dismiss("none pending", TIMED, 409, **absent),
        dismiss("unknown", UNKNOWN, 404, **absent),
    ]


CASES += w11_views()


def w11_earned() -> list[Case]:
    def summary(name: str, id: str, query: str = "?as_of_date=2026-03-06", expect: int = 200, **how: Any) -> Case:
        path = f"{API}/schedules/{id}/evm-summary/{query}"
        return Case(f"earned value summary: {name}", path, expect=expect, **how)

    return [
        summary("in the middle", LIVE),
        summary("with actual cost", BLANK, "?as_of_date=2026-03-04"),
        summary("before the start", LIVE, "?as_of_date=2026-01-01"),
        summary("without cost", SHELVED),
        summary("a bad day", LIVE, "?as_of_date=x", 422, by="python"),
        summary("unknown", UNKNOWN, expect=404, by="python"),
        summary("foreign", FOREIGN, expect=404),
    ]


CASES += w11_earned()


# What was made for these lies in ann's own project.
READERS |= dict.fromkeys(
    (
        "GET " + CHANGES_OF,
        "GET " + PLANNED,
        "GET " + CURVE,
        "GET " + BOARD,
        "GET " + ONE_SCHEDULE + "/evm-summary/",
        "GET " + API + "/scheduling-profiles/",
        "DELETE " + PURGE,
    ),
    Reader(("ann",), refused=404, by="rust"),
)
