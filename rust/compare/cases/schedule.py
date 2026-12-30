"""The programme: the generated rows, activities in every shape, and a schedule long enough to measure."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.schedule import CASES as WRITTEN
from generated.schedule import ROWS
from kit import Case, World, put

TABLES = [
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
PATHS = {
    "schedule": f"{API}/schedules/{{}}",
    "activities": f"{API}/schedules/{{}}/activities/",
    "critical": f"{API}/critical-path/?schedule_id={{}}",
    "work orders": f"{API}/work-orders/?schedule_id={{}}",
}
BY_ELEMENT = f"{API}/activities/by-bim-element/"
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
    values = [f"5c4ed000-0000-4000-8000-000000000{i}" for i in range(110, 114)]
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
        await world.add(
            "oe_schedule_udf", project_id=world.projects["shared"], key=key, label=key.title(), value_type="enum",
            enum_values=options, sort_order=at, metadata="{}",
        )  # fmt: skip
    for at, (weight, share) in enumerate(((Decimal("1"), Decimal("0")), (Decimal("2.3456"), Decimal("33.333")))):
        for of in (activity, foreign):
            await world.add(
                "oe_schedule_activity_step", activity_id=of, name=f"step {at}", weight=weight,
                percent_complete=share, sort_order=1 - at, is_milestone=bool(at), metadata="{}",
            )  # fmt: skip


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


ACTIVITIES = PATHS["activities"].format(MAIN)
CASES = [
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
]
