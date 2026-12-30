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
            await world.db.execute(
                "UPDATE oe_schedule_activity SET parent_id = $1 WHERE id = $2",
                WIDE.format(20 + parent),
                WIDE.format(20 + at),
            )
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


async def arrive(world: World) -> None:
    """A priced position behind a linked activity, and an instalment that waits for it."""
    shared = world.projects["shared"]
    await world.fill("oe_boq_boq", id=BILL, project_id=shared, name="linked", status="draft")
    await world.fill("oe_boq_position", id=ID.format(70), boq_id=BILL, ordinal="1", total="1000.10")
    await world.fill("oe_contracts_contract", id=CONTRACT, project_id=shared, code="C-1", title="linked")
    await world.fill("oe_contracts_milestone", contract_id=CONTRACT, code="M-1", name="slab", schedule_id=RING)


async def leave(world: World) -> None:
    for table, column, key in (
        ("oe_contracts_milestone", "contract_id", CONTRACT),
        ("oe_contracts_contract", "id", CONTRACT),
        ("oe_boq_position", "boq_id", BILL),
        ("oe_boq_boq", "id", BILL),
    ):
        await world.db.execute(f"DELETE FROM {table} WHERE {column} = $1", key)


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
]
