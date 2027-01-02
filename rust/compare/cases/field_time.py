"""Field time: timesheets, the time clock and payroll exports. These are people's working hours."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import shipped
from kit import (
    Case,
    World,
    as_sent,
    changed_rules,
)

SHEET, LINE, FENCE, SETTINGS, CONSENT, EVENT, PROFILE, RUN, RUN_LINE = TABLES = [
    "oe_field_time_timesheet",
    "oe_field_time_line",
    "oe_field_time_geofence",
    "oe_field_time_clock_settings",
    "oe_field_time_clock_consent",
    "oe_field_time_clock_event",
    "oe_field_time_payroll_profile",
    "oe_field_time_payroll_run",
    "oe_field_time_payroll_run_line",
]
ROOT = "/api/v1/field-time/"
SHEETS, FENCES = ROOT + "timesheets/", ROOT + "geofences/"
CLOCK_SETTINGS, CONSENTS, EVENTS = ROOT + "clock/settings/", ROOT + "clock/consent/", ROOT + "clock/events/"
PROFILES, RUNS = ROOT + "payroll-export/profiles/", ROOT + "payroll-export/runs/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8007-00000000000{}"
FULL, NULLS, FOREIGN, WORKER, FENCE_ID, ROUNDED, OLD = (ID.format(i) for i in range(7))
UNKNOWN = ID.format(9)
SHARED = "?project_id={shared}"
MAY = date(2026, 5, 1)
LAYOUT = ID.format(7)
#: What the stored runs were written in. The one that says nothing is UTF-8.
ENCODINGS = {1: "cp1252", 2: "utf-8-sig", 3: "latin-1"}
COLUMNS = {
    "columns": [{"header": h, "source": h} for h in ("worker_ref", "worker_name", "date", "pay_code", "hours")],
    "fallback_to_code": True,
    "day_threshold": "6",
    "pay_codes": {"regular": "1000"},
}


async def seed(world: World) -> None:
    today = datetime.now(UTC).date()

    async def sheet(at: int, project: str = "shared", **values: Any) -> str:
        row = {
            "project_id": world.projects[project],
            "reference": f"TS-{at:04}",
            "date": MAY + timedelta(days=at),
            "status": "draft",
            "metadata": "{}",
            "created_at": START + timedelta(days=at, microseconds=at % 3 * 1200),
            **values,
        }
        return await world.add(SHEET, **row)

    async def line(sheet_id: str, hours: str, **values: Any) -> None:
        row = {"timesheet_id": sheet_id, "hours": Decimal(hours), "cost_code": "", "hour_type": "regular", **values}
        await world.add(LINE, **row)

    await world.add(
        "oe_resources_resource",
        id=WORKER,
        code="FT-COMPARE",
        name="Jürgen Müller",
        resource_type="person",
        default_cost_rate=Decimal("0"),
        currency="",
        status="active",
        notes="",
        metadata="{}",
    )
    machine = await world.db.fetchval("SELECT id FROM oe_equipment_equipment ORDER BY id LIMIT 1")

    for i in range(20, 20 + min(world.scale, 300)):
        bulk = await sheet(-i)
        await line(bulk, "8", resource_id=WORKER)

    await sheet(
        9,
        id=FULL,
        status="approved",
        date=today,
        submitted_by=world.people["ben"],
        submitted_at=START,
        approved_by=world.people["manager"],
        approved_at=START + timedelta(hours=1, microseconds=5),
        note="Schicht – Nord",
        working_time_regime="milog",
        metadata=json.dumps({"a": {"z": None}, "b": 1.5}),
    )
    await line(
        FULL,
        "7.5",
        resource_id=WORKER,
        cost_code="03.1",
        wbs="1.2",
        boq_position_id=UNKNOWN,
        is_daywork=True,
        daywork_sheet_id=UNKNOWN,
        note="n",
        started_at=START,
        ended_at=START + timedelta(hours=8),
        break_minutes=30,
        employer_kind="subcontractor",
        employer_subcontractor_id=UNKNOWN,
        hour_type="overtime",
    )
    if machine:
        await line(FULL, "3.1234", equipment_id=machine)
    await line(FULL, "2", resource_id=WORKER, hour_type="")
    await line(FULL, "-1.005", resource_id=WORKER)

    await sheet(8, id=ROUNDED, metadata=json.dumps({"hours_rounding_increment": 0.25}), reverses_id=FULL)
    for hours in ("8.1", "0.125", "-0.125", "1.375"):
        await line(ROUNDED, hours, resource_id=WORKER)
    for at, step in ((7, "0.1"), (6, "-1"), (5, "quarter"), (4, True), (3, None)):
        other = await sheet(at, metadata=json.dumps({"hours_rounding_increment": step}))
        await line(other, "0.0550", resource_id=WORKER)
    await sheet(10, id=NULLS, date=date(2024, 2, 22), working_time_regime="MILOG ")
    await sheet(11, id=OLD, date=date(2019, 1, 1), working_time_regime="unheard_of", created_at=START)
    await sheet(12, "foreign", id=FOREIGN)

    paid = ID.format(8)
    await world.add(
        "oe_resources_resource",
        id=paid,
        code="FT-RATED",
        name="Rated worker",
        resource_type="person",
        default_cost_rate=Decimal("42.1250"),
        currency="EUR",
        status="active",
        notes="",
        metadata="{}",
    )
    for at, meta, hours in ((30, {"source": "clock", "hours_rounding_increment": 0.5}, "7.8"), (31, {}, "1.005")):
        counted = await sheet(at, "own", status="approved", metadata=json.dumps(meta))
        await line(counted, hours, resource_id=paid)
        await line(counted, "0.125", resource_id=WORKER)
    long_days = await sheet(32, "company", status="approved", metadata=json.dumps({"overtime_daily_threshold": 8}))
    await line(long_days, "9.5", resource_id=paid)
    # A second crew's sheet of the same day: the worker has worked one day, not two.
    second_crew = await sheet(
        32,
        "company",
        reference="TS-0032-B",
        status="approved",
        metadata=json.dumps({"overtime_daily_threshold": "8.0"}),
    )
    await line(second_crew, "1.25", resource_id=paid)
    await line(second_crew, "7", resource_id=WORKER)

    fence = {"shape": "circle", "default_cost_code": "", "polygon": "[]", "supervisor_user_ids": "[]", "active": True}
    await world.add(
        FENCE,
        **{
            **fence,
            "id": FENCE_ID,
            "project_id": world.projects["shared"],
            "name": "Tor Süd",
            "center_lat": Decimal("52.5200066"),
            "center_lng": Decimal("-13"),
            "radius_m": Decimal("150.50"),
            "tolerance_m": Decimal("0"),
            "supervisor_user_ids": json.dumps([world.people["ben"]]),
            "default_cost_code": "01",
            "created_at": START,
        },
    )
    await world.add(
        FENCE,
        **{
            **fence,
            "project_id": world.projects["shared"],
            "name": "Polygon",
            "shape": "polygon",
            "polygon": json.dumps([[52, 13], [52.5, 13.25], [-1.5, 0]]),
            "tolerance_m": Decimal("12.25"),
            "active": False,
            "created_at": START + timedelta(minutes=1),
        },
    )
    await world.add(
        SETTINGS,
        project_id=world.projects["shared"],
        enabled=False,
        retention_days=30,
        default_break_minutes=45,
        consent_text_version="",
    )
    await world.add(
        CONSENT,
        project_id=world.projects["shared"],
        resource_id=WORKER,
        granted=True,
        granted_at=START,
        text_version="2",
    )

    async def event(minutes: int, **values: Any) -> None:
        row = {
            "project_id": world.projects["shared"],
            "resource_id": WORKER,
            "kind": "in" if minutes % 2 else "out",
            "occurred_at": START + timedelta(minutes=minutes),
            "inside": True,
            "approval_status": "not_required",
            **values,
        }
        await world.add(EVENT, **row)

    for i in range(1, 40):
        await event(-i * 600)
    await event(
        1,
        latitude=Decimal("52.5"),
        longitude=Decimal("13.4050000"),
        accuracy_m=Decimal("8.00"),
        geofence_id=FENCE_ID,
        inside=False,
        distance_m=Decimal("17.3"),
        approval_status="pending",
        approval_reason="outside",
        approved_by=world.people["manager"],
        approved_at=START,
        pair_event_id=UNKNOWN,
        timesheet_id=FULL,
        note="x",
    )
    await event(2, position_purged_at=START, approval_status="approved")

    await world.add(
        PROFILE,
        name="B profile",
        is_sample=True,
        config=json.dumps({"encoding": "utf-8", "columns": [{"a": 1}]}),
    )
    await world.add(
        PROFILE, id=LAYOUT, name="A profile", is_sample=False, legal_entity_id=UNKNOWN, config=json.dumps(COLUMNS)
    )

    for number, projects in ((1, ["shared"]), (2, ["own"]), (3, ["shared", "foreign"]), (4, [])):
        run = await world.add(
            RUN,
            number=number,
            profile_name=f"run {number}",
            profile_snapshot=json.dumps({"encoding": ENCODINGS[number]} if number in ENCODINGS else {}),
            period_from=MAY,
            period_to=MAY + timedelta(days=30),
            project_ids=json.dumps([world.projects[name] for name in projects]),
            row_count=len(projects),
            correction_count=0,
            worker_count=1,
            total_hours=Decimal("8") * len(projects),
            filename=f"{number}.csv",
            sha256="0" * 64,
            content="Ref;Straße;Std\r\n1;Łódź „A“;8,00 €\r\n",
        )
        world.objects[f"run_{number}"] = run
        for name in projects:
            await world.add(
                RUN_LINE,
                run_id=run,
                resource_id=WORKER,
                work_date=MAY,
                project_id=world.projects[name],
                cost_code="",
                hour_type="regular",
                hours=Decimal("8"),
                is_correction=False,
            )


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body["items"]) == wanted


def references(*wanted: str):  # noqa: ANN201
    return lambda body: [row["reference"] for row in body["items"]][: len(wanted)] == list(wanted)


def numbers(*wanted: int):  # noqa: ANN201
    return lambda body: [row["number"] for row in body["items"]] == list(wanted) and body["total"] == len(wanted)


def hours(labour: str, plant: str):  # noqa: ANN201
    return lambda body: (body["labour_hours"], body["plant_hours"]) == (labour, plant)


def late(body: Any) -> bool:
    status = body["working_time"]
    return status["deadline"] == "2024-02-29" and status["retain_until"] == "2026-02-28" and status["late"]


def empty(limit: int):  # noqa: ANN201
    return lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": limit}


def paged(path: str, default: int, most: int) -> list[Case]:
    what = path.split("/")[-2]
    return [
        Case(f"{what}, the largest page", f"{path}&limit={most}"),
        Case(f"{what}, a page after the end", f"{path}&offset=100000", check=size(0)),
        Case(f"{what}, German", f"{path}&limit=2", headers={"Accept-Language": "de"}),
        *(
            Case(f"{what} with {query}", f"{path}&{query}", expect=422, by="python")
            for query in ("limit=0", f"limit={most + 1}", "offset=-1", "limit=x")
        ),
    ]


def refused(path: str) -> list[Case]:
    """Hours and positions are for who may open the project, and for nobody else."""
    what = path.split("/")[-2]
    return [
        Case(f"{what} of a foreign project", path, who="stranger", expect=404),
        Case(f"{what} of a company one is not of", path, who="lead", expect=404),
        Case(f"{what}, a role without the permission", path, who="nobody", expect=403),
        Case(f"{what} without sign-in", path, who=None, expect=401),
    ]


F = "?project_id={foreign}"
CONSENT_QUERY = "&resource_id=" + WORKER
QUERY = {
    # Two sheets of the company are of one day, and Python gives those no order.
    f"GET {SHEETS}": f"&date_to={MAY + timedelta(days=31)}",
    f"GET {CONSENTS}": CONSENT_QUERY,
    f"GET {ROOT}clock/validation/": "&date=2026-05-06",
    f"GET {SHEETS}working-time/": "&date_from=2026-05-01&date_to=2026-06-30",
    f"GET {SHEETS}working-time.csv": "&date_from=2026-05-01&date_to=2026-06-30",
    f"GET {ROOT}productivity/": "&date_from=2026-07-01&date_to=2026-07-14",
}
#: The path of the working-time record looks like one of a timesheet.
BASE = {f"GET {SHEETS}{{timesheet_id}}/": f"{SHEETS}{FULL}/"}
#: Python first saves the defaults and then what was sent.
IN_STEPS = {f"PUT {CLOCK_SETTINGS}"}
EMPTY = [
    Case("no timesheets", SHEETS + SHARED, check=empty(50)),
    Case("no fences", FENCES + SHARED, check=empty(100)),
    Case("no events", EVENTS + SHARED, check=lambda body: body == {"items": [], "total": 0}),
    Case("no settings", CLOCK_SETTINGS + SHARED, check=lambda body: body["retention_days"] == 90),
    Case("no consent", CONSENTS + SHARED + CONSENT_QUERY, check=lambda body: body["granted"] is False),
    Case("no profiles", PROFILES, who="manager", check=empty(200)),
    Case("no runs", RUNS, who="manager", check=empty(50)),
]

CASES = [
    Case("timesheets, newest day first", SHEETS + SHARED, check=references("TS-0009", "FT-000400", "TS-0008")),
    Case("timesheets, a page", SHEETS + SHARED + "&limit=3&offset=1", check=size(3)),
    Case("timesheets by status", SHEETS + SHARED + "&status=approved", check=references("TS-0009")),
    Case("timesheets by an unknown status", SHEETS + SHARED + "&status=none", check=size(0)),
    Case("timesheets of May", SHEETS + SHARED + "&date_from=2026-05-04&date_to=2026-05-08", check=size(5)),
    Case("timesheets until", SHEETS + SHARED + "&date_to=2019-01-01", check=references("TS-0011")),
    Case("timesheets from a day that is none", SHEETS + SHARED + "&date_from=2026-02-30", expect=422, by="python"),
    Case("timesheets from a moment", SHEETS + SHARED + "&date_from=2026-05-01T00:00:00", expect=0, by="python"),
    *paged(SHEETS + SHARED, 50, 500),
    *refused(SHEETS + F),
    Case("a timesheet", SHEETS + FULL + "/"),
    Case("a timesheet rounded to quarters", SHEETS + ROUNDED + "/", check=hours("9.50", "0.00")),
    Case("a timesheet late in a leap year", SHEETS + NULLS + "/", check=late),
    Case("a timesheet of an unknown regime", SHEETS + OLD + "/", check=lambda body: body["working_time"] is None),
    Case("a timesheet, German", SHEETS + FULL + "/", headers={"Accept-Language": "de"}),
    Case("a timesheet of a foreign project", SHEETS + FOREIGN + "/", who="stranger", expect=404),
    Case("a timesheet of a company one is not of", SHEETS + FOREIGN + "/", who="lead", expect=404),
    Case("a timesheet of the default company", SHEETS + FOREIGN + "/", who="clerk"),
    Case("a timesheet, administrator", SHEETS + FOREIGN + "/", who="admin"),
    Case("a timesheet, a role without the permission", SHEETS + FULL + "/", who="nobody", expect=403),
    Case("a timesheet without sign-in", SHEETS + FULL + "/", who=None, expect=401),
    Case("an unknown timesheet", SHEETS + UNKNOWN + "/", expect=404, by="python"),
    Case("a timesheet id that is none", SHEETS + "nothing/", expect=400, by="python"),
    Case("fences, oldest first", FENCES + SHARED, check=lambda body: body["items"][0]["name"] == "Tor Süd"),
    Case("fences, a page", FENCES + SHARED + "&limit=1&offset=1", check=size(1)),
    *paged(FENCES + SHARED, 100, 500),
    *refused(FENCES + F),
    Case("clock settings", CLOCK_SETTINGS + SHARED, check=lambda body: body["consent_text_version"] == "1"),
    Case("clock settings never saved", CLOCK_SETTINGS + "?project_id={own}", who="lead"),
    *refused(CLOCK_SETTINGS + F),
    Case("a consent", CONSENTS + SHARED + CONSENT_QUERY, check=lambda body: body["granted"] is True),
    Case("a consent never given", CONSENTS + SHARED + "&resource_id=" + UNKNOWN),
    Case("a consent of nobody", CONSENTS + SHARED, expect=422, by="python"),
    Case("a consent of a worker id that is none", CONSENTS + SHARED + "&resource_id=x", expect=422, by="python"),
    *refused(CONSENTS + F + CONSENT_QUERY),
    Case("events, latest first", EVENTS + SHARED, check=lambda body: body["items"][0]["position_purged"]),
    Case("events, a page", EVENTS + SHARED + "&limit=2&offset=1", check=size(2)),
    Case("events of a day", EVENTS + SHARED + "&date_from=2026-05-06&date_to=2026-05-06", check=size(2)),
    Case("events of a worker", EVENTS + SHARED + "&resource_id=" + WORKER),
    Case("events of another worker", EVENTS + SHARED + "&resource_id=" + UNKNOWN, check=size(0)),
    Case("events to approve", EVENTS + SHARED + "&approval_status=pending", check=size(1)),
    Case("events by a status that is none", EVENTS + SHARED + "&approval_status=x", expect=422, by="python"),
    *paged(EVENTS + SHARED, 500, 2000),
    *refused(EVENTS + F),
    Case("profiles by name", PROFILES, who="manager", check=lambda body: body["items"][0]["name"] == "A profile"),
    Case("profiles, a page", PROFILES + "?limit=1&offset=1", who="manager", check=size(1)),
    Case("profiles with limit=501", PROFILES + "?limit=501", who="manager", expect=422, by="python"),
    Case("profiles for a viewer", PROFILES, who="viewer", expect=403),
    Case("profiles for an editor", PROFILES, who="ann", expect=403),
    Case("runs, administrator", RUNS, who="admin", check=numbers(4, 3, 2, 1)),
    Case("runs of a team member", RUNS, who="manager", check=numbers(4, 1)),
    Case("runs of an owner", RUNS, who="lead", check=numbers(4, 2)),
    Case("runs of a stranger", RUNS, who="stranger", check=numbers(4)),
    Case("runs of the default company", RUNS, who="clerk"),
    Case("runs, a page", RUNS + "?limit=1&offset=1", who="admin", check=size(1)),
    Case("runs for a viewer", RUNS, who="viewer", expect=403),
    Case("runs for an editor", RUNS, who="ann", expect=403),
]
LARGE = [SHEETS + SHARED + "&limit=500"]
CASES += shipped.cases("/api/v1/field-time/timesheets/working-time-regimes/")

SUMMARY, COST = SHEETS + "summary/", ROOT + "clock/labour-cost/"
CASES += [
    Case("totals", SUMMARY + SHARED, check=lambda body: body["by_status"]["approved"] == 1),
    Case(
        "totals, two approved sheets",
        SUMMARY + "?project_id={own}",
        who="lead",
        check=lambda body: body["by_status"] == {"approved": 2, "draft": 1} and body["overtime_hours"] == "0.00",
    ),
    Case(
        "totals with a daily threshold",
        SUMMARY + "?project_id={company}",
        who="lead",
        check=lambda body: body["overtime_hours"] == "2.75" and body["labour_hours"] == "17.75",
    ),
    *refused(SUMMARY + F),
    Case("labour cost", COST + SHARED, check=lambda body: body["timesheets"] == 1),
    Case(
        "labour cost at rates",
        COST + "?project_id={own}",
        who="lead",
        check=lambda body: body["timesheets"] == 2 and body["labour_cost"] != "0.00",
    ),
    Case(
        "labour cost of one day",
        COST + "?project_id={own}&date_from=2026-05-31&date_to=2026-05-31",
        who="lead",
        check=lambda body: body["timesheets"] == 1,
    ),
    Case("labour cost until long ago", COST + SHARED + "&date_to=2019-01-01", check=lambda b: b["timesheets"] == 0),
    Case("labour cost from a day that is none", COST + SHARED + "&date_from=2026-02-30", expect=422, by="python"),
    *refused(COST + F),
]


# The writes. Their records are made when the comparison reaches this module and taken away when it
# leaves, so that no list of another case counts them.

APART = "7c2e0000-0000-4000-8007-000000000800"
RECORD_PROJECTS = ("shared", "own", "company", "foreign", "archived")
PURGE = ROOT + "clock/retention/purge/"
ONE_FENCE = FENCES + "{geofence_id}/"
ONE_PROFILE = PROFILES + "{profile_id}"
BEFORE_US: dict[str, str | None] = {}


def made(number: int) -> str:
    return f"7c2e0000-0000-4000-8007-{number:012d}"


def name_it(world: World, name: str, ident: str) -> None:
    BEFORE_US.setdefault(name, world.objects.get(name))
    world.objects[name] = ident


GANG, PAYROLL = made(960), made(961)
#: Days of the project apart: two to check, one of them as an auditor likes it, and three approved ones.
FAULTY, CLEAN, EMPTY_DAY, CLOCKED, SYNCED = (made(970 + number) for number in range(5))
POSITION = "oe_boq_position"


async def work_done(world: World) -> None:
    """A bill, what was installed of it and the days of a crew, in the project apart."""
    bill = await world.fill("oe_boq_boq", id=made(962), project_id=APART, name="W bill", status="draft")
    resources = [
        {"type": "labor", "quantity": 0.5, "unit": "h"},
        {"type": "Lohn ", "quantity": "0.25"},
        {"type": "", "kind": "machinery", "quantity": 0.125},
        {"type": "material", "quantity": 3},
        {"type": "labour", "quantity": "many"},
    ]
    of_bill: list[tuple[str, str | None, str, str, list]] = [
        ("01", "W-CONC", "Concrete wall C30/37", "100", resources),
        ("02", None, "  Mauerwerk außen ", "250.5", resources[:1]),
        ("03", " W-SLAB ", "Concrete slab", "40", []),
        ("04", None, "Steel formwork of the slab " * 12, "10", resources[:2]),
        ("05", None, "Painting", "abc", resources[:1]),
    ]
    for at, (ordinal, code, text, quantity, split) in enumerate(of_bill):
        await world.fill(
            POSITION,
            id=made(980 + at),
            boq_id=bill,
            ordinal=ordinal,
            reference_code=code,
            description=text,
            unit="m3",
            quantity=quantity,
            unit_rate="0",
            total="0",
            source="manual",
            validation_status="pending",
            sort_order=at,
            wbs_id="W.1" if at == 2 else None,
            metadata=json.dumps({"resources": split}),
            created_at=START + timedelta(minutes=at),
        )
    for at, day, quantity, checked, verdict in (
        (0, date(2026, 6, 20), "10", None, "pending"),
        (0, date(2026, 7, 2), "12.5", None, "checked"),
        (0, date(2026, 7, 8), "20", "8.125", "checked"),
        (0, date(2026, 7, 9), "99", None, "disputed"),
        (0, date(2026, 7, 20), "50", None, "pending"),
    ):
        await world.fill(
            "oe_measurement_book_entry",
            project_id=APART,
            boq_position_id=made(980 + at),
            entry_date=day,
            quantity=Decimal(quantity),
            check_quantity=None if checked is None else Decimal(checked),
            check_status=verdict,
        )
    for at, moment, percent in (
        (0, datetime(2026, 7, 3, tzinfo=UTC), "90"),
        (1, datetime(2026, 6, 30, 23, 59, tzinfo=UTC), "10"),
        (1, datetime(2026, 7, 7, 12, tzinfo=UTC), "35.125"),
        (1, datetime(2026, 7, 13, 12, tzinfo=UTC), "30"),
        (1, datetime(2026, 7, 15, tzinfo=UTC), "99"),
        (3, datetime(2026, 7, 6, 8, tzinfo=UTC), "100"),
    ):
        await world.add(
            "oe_progress_entry",
            project_id=APART,
            boq_position_id=made(980 + at),
            period_label=f"{moment:%Y-%m}",
            recorded_at=moment,
            percent_complete=Decimal(percent),
            photos="[]",
        )
    await world.fill(
        "oe_resources_resource",
        id=GANG,
        code="W-GANG",
        name="Crew Ost",
        resource_type="crew",
        status="active",
    )
    await world.fill(
        "oe_resources_resource_link",
        primary_resource_id=GANG,
        secondary_resource_id=WORKER,
        link_type="crew_member",
    )
    columns = ("worker_ref", "worker_name", "date", "project_code", "cost_code", "pay_code", "hours")
    await world.add(
        PROFILE,
        id=PAYROLL,
        name="W payroll",
        is_sample=False,
        config=json.dumps(
            {
                "columns": [{"header": column, "source": column} for column in columns],
                "fallback_to_code": True,
                "encoding": "cp1252",
                "decimal": ",",
                "pay_codes": {"regular": "1000", "overtime": "1100"},
            }
        ),
    )

    async def day(ident: str, when: date, status: str, *lines: dict, **meta: Any) -> None:
        await world.add(
            SHEET,
            id=ident,
            project_id=APART,
            reference=f"W-{ident[-3:]}",
            date=when,
            status=status,
            metadata=json.dumps(meta),
        )
        for at, line in enumerate(lines):
            row = {"hours": Decimal(8), "cost_code": "", "hour_type": "regular", "resource_id": WORKER} | line
            await world.add(LINE, timesheet_id=ident, created_at=START + timedelta(seconds=at), **row)

    rated = ID.format(8)
    await day(
        FAULTY,
        date(2026, 8, 3),
        "draft",
        {"cost_code": "W-CONC", "hours": Decimal("16.125")},
        {"cost_code": " nowhere ", "hours": Decimal("8")},
        {"hours": Decimal(0)},
        {"resource_id": rated, "wbs": "W.1", "cost_code": "x", "is_daywork": True},
        {"resource_id": rated, "wbs": "W.9", "hours": Decimal("-2"), "is_daywork": True},
    )
    order = world.objects["w_variation"]
    await day(
        CLEAN,
        date(2026, 8, 4),
        "draft",
        {"cost_code": "W-SLAB", "hours": Decimal("7.5")},
        {"cost_code": "02", "hours": Decimal("16.5"), "is_daywork": True, "variation_id": order},
    )
    await day(EMPTY_DAY, date(2026, 8, 5), "draft")
    await day(CLOCKED, date(2026, 8, 6), "draft", {"cost_code": "02"}, source="clock")
    await day(SYNCED, date(2026, 8, 7), "draft", {"cost_code": "02"}, offline={"entry_key": "w"})
    await day(
        made(975),
        date(2026, 7, 2),
        "approved",
        {"cost_code": "W-CONC", "hours": Decimal("9.5"), "hour_type": "overtime"},
        {"cost_code": "01", "resource_id": rated, "hours": Decimal("4")},
        {"cost_code": "02", "resource_id": rated, "hours": Decimal("3.25")},
    )
    await day(
        made(976),
        date(2026, 7, 8),
        "approved",
        {"boq_position_id": made(983), "cost_code": "01", "hours": Decimal("2.5")},
        {"wbs": "W.1", "hours": Decimal("1.75")},
        {"cost_code": "off the bill", "hours": Decimal("6")},
        {"cost_code": "05", "resource_id": rated, "hours": Decimal("5")},
        {"cost_code": "02", "hours": Decimal("60"), "resource_id": rated},
    )
    await day(made(977), date(2026, 6, 22), "approved", {"cost_code": "02", "hours": Decimal("12")})


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    world.objects.pop("shared")
    name_it(world, "apart", APART)
    old, recent = datetime.now(UTC) - timedelta(days=500), datetime.now(UTC) - timedelta(days=5)
    for number, project in enumerate(RECORD_PROJECTS):
        of = APART if project == "shared" else world.projects[project]
        fence = made(810 + number)
        await world.add(
            FENCE,
            id=fence,
            project_id=of,
            name="W fence",
            shape="circle",
            center_lat=Decimal("48.1234567"),
            center_lng=Decimal("11.5"),
            radius_m=Decimal("100"),
            tolerance_m=Decimal("5"),
            polygon="[]",
            supervisor_user_ids=json.dumps([world.people["ben"]]),
            default_cost_code="01",
            active=True,
        )
        name_it(world, f"geofence_id_{project}", fence)
        for at, moment in enumerate((old, recent)):
            await world.add(
                EVENT,
                id=made(900 + number * 2 + at),
                project_id=of,
                resource_id=WORKER,
                kind="in",
                occurred_at=moment,
                latitude=Decimal("48.1"),
                longitude=Decimal("11.5"),
                accuracy_m=Decimal("4"),
                geofence_id=fence,
                inside=True,
                approval_status="not_required",
            )
    # The apart project already has settings and a consent, the own one has neither.
    await world.add(
        SETTINGS,
        project_id=APART,
        enabled=True,
        retention_days=30,
        default_break_minutes=15,
        consent_text_version="1",
    )
    await world.add(CONSENT, project_id=APART, resource_id=WORKER, granted=True, granted_at=START, text_version="1")
    for number, name in enumerate(("W one", "W two")):
        config = {"columns": [], "delimiter": ";", "decimal": ",", "date_format": "DD.MM.YYYY", "encoding": "utf-8"}
        await world.add(PROFILE, id=made(950 + number), name=name, is_sample=True, config=json.dumps(config))
    name_it(world, "w_profile", made(950))
    name_it(
        world, "w_variation", await world.fill("oe_variations_order", project_id=APART, code="W-1", status="issued")
    )
    await work_done(world)


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {PROFILE} WHERE name LIKE 'W %'")
    await world.db.execute("DELETE FROM oe_resources_resource WHERE id = $1", GANG)
    for table in ("oe_measurement_book_entry", "oe_progress_entry", SHEET, "oe_boq_boq"):
        await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", APART)
    for table in (EVENT, FENCE, SETTINGS, CONSENT):
        await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", APART)
        await world.db.execute(f"DELETE FROM {table} WHERE id::text LIKE '7c2e0000-0000-4000-8007-0000000009%'")
    await world.db.execute(f"DELETE FROM {FENCE} WHERE name LIKE 'W %'")
    await world.clear_apart(APART, "oe_variations_order")
    for name, value in BEFORE_US.items():
        if value is None:
            world.objects.pop(name, None)
        else:
            world.objects[name] = value
    BEFORE_US.clear()


RECORDS = {f"PATCH {ONE_FENCE}": True, f"DELETE {ONE_FENCE}": True}
CIRCLE = {"name": "W gate", "center_lat": 48.2, "center_lng": 11.6, "radius_m": 75}
BODY = {
    f"POST {FENCES}": {"project_id": "{project_id}", **CIRCLE},
    f"PATCH {ONE_FENCE}": {"name": "W moved"},
    f"PUT {CLOCK_SETTINGS}": {"project_id": "{project_id}", "retention_days": 60},
    f"POST {CONSENTS}": {"project_id": "{project_id}", "resource_id": WORKER, "granted": False},
    f"POST {PROFILES}": {"name": "W made"},
    f"PUT {ONE_PROFILE}": {"name": "W changed"},
}


def send(name: str, method: str, path: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "manager")
    if expect >= 400:
        how.setdefault("leaves", {})
    return Case(name, path, method=method, expect=expect, **how)


def new_fence(title: str, expect: int = 201, **values: Any) -> Case:
    keys = ("by", "who", "leaves", "again", "together", "headers", "check")
    how = {key: values.pop(key) for key in keys if key in values}
    return send(title, "POST", FENCES, expect, body={"project_id": "{shared}", **CIRCLE, **values}, **how)


FENCE_AT = FENCES + "{geofence_id_shared}/"


def fence_change(name: str, body: dict, expect: int = 200, **how: Any) -> Case:
    return send(name, "PATCH", FENCE_AT, expect, body=body, **how)


def setting(name: str, expect: int = 200, of: str = "{apart}", **values: Any) -> Case:
    keys = ("by", "who", "leaves", "again", "together", "headers", "check")
    how = {key: values.pop(key) for key in keys if key in values}
    return send(name, "PUT", CLOCK_SETTINGS, expect, body={"project_id": of, **values}, **how)


def consent(name: str, expect: int = 200, of: str = "{apart}", **values: Any) -> Case:
    keys = ("by", "who", "leaves", "again", "together", "headers", "check")
    how = {key: values.pop(key) for key in keys if key in values}
    how.setdefault("who", "ann")
    body = {"project_id": of, "resource_id": WORKER, "granted": True} | values
    return send(name, "POST", CONSENTS, expect, body=body, **how)


ONE_MORE_FENCE = {f"INSERT {FENCE}": 1}
FENCE_CHANGED = {f"UPDATE {FENCE}": 1}
POLYGON = [[48, 11], [48.5, 11.25], [48.25, 12]]
PROFILE_AT = PROFILES + "{w_profile}"
FULL_CONFIG = {
    "columns": [{"header": " Std ", "source": "hours"}, {"constant": "x", "other": 1}],
    "delimiter": "|",
    "decimal": ".",
    "date_format": " YYYY-MM-DD ",
    "encoding": "cp1252",
    "grouping": "week",
    "week_start": 6,
    "include_daywork": False,
    "include_header": False,
    "fallback_to_code": True,
    "day_threshold": "7.50",
    "pay_codes": {"regular": " 100 ", "overtime": "200"},
}

WRITES = [
    new_fence(
        "draw a circle with every field",
        name="  Tor Nord ",
        center_lat=48.123456789,
        center_lng=-11.5,
        radius_m=150.555,
        polygon=POLYGON,
        tolerance_m=2.5,
        supervisor_user_ids=[],
        default_cost_code=" 02 ",
        active=False,
        leaves=ONE_MORE_FENCE,
        check=lambda body: body["center_lat"] == 48.123456789 and body["name"] == "Tor Nord",
    ),
    new_fence("draw a circle with defaults", leaves=ONE_MORE_FENCE, check=lambda body: body["tolerance_m"] == 0.0),
    new_fence("draw a fence without a name", name="   ", check=lambda body: body["name"] == "Site"),
    new_fence("draw a polygon", shape="polygon", polygon=POLYGON, center_lat=None, center_lng=None, radius_m=None),
    new_fence("draw a circle without a centre", 422, center_lat=None),
    new_fence("draw a circle without a radius", 422, radius_m=None),
    new_fence("draw a circle with nothing", 422, center_lat=None, center_lng=None, radius_m=None),
    new_fence("draw a polygon of two points", 422, shape="polygon", polygon=POLYGON[:2]),
    new_fence("draw a polygon off the globe", 422, shape="polygon", polygon=[[91, 0], [0, 0], [1, 1]]),
    new_fence(
        "draw a polygon off the globe, German",
        422,
        shape="polygon",
        polygon=[[91, 0]],
        headers={"Accept-Language": "de"},
    ),
    new_fence("draw off the globe", 422, center_lat=90.5, by="python"),
    new_fence("draw a radius of nothing", 422, radius_m=0, by="python"),
    new_fence("draw a number as text", 201, radius_m="75", by="python"),
    new_fence("draw on somebody else's project", 404, project_id="{foreign}", who="stranger"),
    new_fence("draw without the right", 403, who="ann"),
    new_fence("draw twice", again=201),
    new_fence("draw four at once", together=4),
    fence_change(
        "change every field of a fence",
        {
            "name": " W moved ",
            "shape": "polygon",
            "center_lat": 49.000000049,
            "center_lng": 12,
            "radius_m": 10.005,
            "polygon": POLYGON,
            "tolerance_m": 1.25,
            "supervisor_user_ids": [],
            "default_cost_code": " 09 ",
            "active": False,
        },
        leaves=FENCE_CHANGED,
        check=lambda body: body["radius_m"] == 10.005,
    ),
    fence_change(
        "change a fence to the same",
        {"name": "W fence", "center_lat": 48.1234567, "radius_m": 100, "polygon": [], "active": True},
        leaves={},
    ),
    fence_change("a number that rounds to the stored one", {"center_lat": 48.12345671}, leaves=FENCE_CHANGED),
    fence_change("change nothing of a fence", {}, leaves={}),
    fence_change("nulls that change nothing", {"name": None, "shape": None, "active": None}, leaves={}),
    fence_change("null lists empty them", {"polygon": None, "supervisor_user_ids": None}),
    fence_change("clear the name", {"name": "  "}, check=lambda body: body["name"] == ""),
    fence_change("take the centre away", {"center_lat": None}, 422),
    fence_change("make it a polygon without points", {"shape": "polygon"}, 422),
    fence_change("a null tolerance", {"tolerance_m": None}, 0, by="python"),
    fence_change("fence changed twice", {"name": "W x"}, again=200),
    fence_change("fence changed four at once", {"name": "W x"}, together=4),
    send("change an unknown fence", "PATCH", FENCES + "{nowhere}/", 404, body={}),
    send(
        "change an unknown fence, German",
        "PATCH",
        FENCES + "{nowhere}/",
        404,
        body={},
        headers={"Accept-Language": "de"},
    ),
    send("change somebody else's fence", "PATCH", FENCES + "{geofence_id_foreign}/", 404, who="stranger", body={}),
    send("change a fence without the right", "PATCH", FENCE_AT, 403, who="ann", body={}),
    send("remove a fence with its clocks", "DELETE", FENCE_AT, 204),
    send("remove a fence twice", "DELETE", FENCE_AT, 204, again=404),
    send("remove a fence four times at once", "DELETE", FENCE_AT, 0, together=4, statuses=(204, 404)),
    send("remove an unknown fence", "DELETE", FENCES + "{nowhere}/", 404),
    send("remove somebody else's fence", "DELETE", FENCES + "{geofence_id_foreign}/", 404, who="stranger"),
    send("remove a fence without the right", "DELETE", FENCE_AT, 403, who="ann"),
    setting("change the settings", enabled=False, retention_days=3650, default_break_minutes=240),
    setting("the settings as they are", retention_days=30, default_break_minutes=15, leaves={}),
    setting("the settings with defaults"),
    setting("the first settings", of="{own}", who="lead", leaves={f"INSERT {SETTINGS}": 1}),
    setting("settings of somebody else", 404, of="{foreign}", who="stranger"),
    setting("settings without the right", 403, who="ann"),
    setting("keep nothing", 422, retention_days=0, by="python"),
    setting("a null switch", 422, enabled=None, by="python"),
    setting("settings twice", again=200),
    setting("settings four at once", together=4),
    consent("consent again", text_version="3"),
    consent("withdraw consent", granted=False, check=lambda body: body["granted"] is False and body["withdrawn_at"]),
    consent("withdraw what was never given", of="{own}", granted=False, who="lead"),
    consent("the first consent", of="{own}", who="lead"),
    consent("consent for an unknown worker", 0, resource_id=made(999), by="python", leaves={}),
    consent("consent of somebody else's project", 404, of="{foreign}", who="stranger"),
    consent("consent without the right", 403, who="viewer"),
    consent("consent without a word", 422, granted=None, by="python"),
    consent("consent twice", again=200),
    consent("withdraw twice", granted=False, again=200),
    consent("withdraw four at once", granted=False, together=4),
    send("purge old positions", "POST", PURGE + "?project_id={apart}", check=lambda body: body["purged"] == 1),
    send(
        "purge with the default window",
        "POST",
        PURGE + "?project_id={own}",
        who="lead",
        check=lambda body: body["purged"] == 1,
    ),
    send("purge twice", "POST", PURGE + "?project_id={apart}", again=200),
    send("purge four at once", "POST", PURGE + "?project_id={apart}", together=4),
    send("purge somebody else's", "POST", PURGE + "?project_id={foreign}", 404, who="stranger"),
    send("purge without the right", "POST", PURGE + "?project_id={apart}", 403, who="ann"),
    send("purge of no project", "POST", PURGE, 422, by="python"),
    send(
        "save a layout with every field",
        "POST",
        PROFILES,
        201,
        leaves={f"INSERT {PROFILE}": 1},
        body={"name": " W full ü ", "legal_entity_id": made(999), "is_sample": True, "config": FULL_CONFIG},
    ),
    send("save a layout with defaults", "POST", PROFILES, 201, body={"name": "W plain"}),
    send("save a layout with an empty setup", "POST", PROFILES, 201, body={"name": "W empty", "config": {}}),
    send(
        "save a threshold as a number",
        "POST",
        PROFILES,
        201,
        body={"name": "W number", "config": {"day_threshold": 7.5}},
    ),
    send("save a name that is taken", "POST", PROFILES, 409, body={"name": "W one"}),
    send(
        "save a name that is taken, German",
        "POST",
        PROFILES,
        409,
        body={"name": "W one"},
        headers={"Accept-Language": "de"},
    ),
    send("save without the right", "POST", PROFILES, 403, who="ann", body={"name": "W no"}),
    send(
        "save a tab as delimiter",
        "POST",
        PROFILES,
        422,
        by="python",
        body={"name": "W tab", "config": {"delimiter": "\t"}},
    ),
    send(
        "save too high a threshold",
        "POST",
        PROFILES,
        422,
        by="python",
        body={"name": "W high", "config": {"day_threshold": 25}},
    ),
    send("save four at once", "POST", PROFILES, 0, together=4, statuses=(201, 409), body={"name": "W race"}),
    send(
        "change a layout",
        "PUT",
        PROFILE_AT,
        leaves={f"UPDATE {PROFILE}": 1},
        body={"name": "W changed", "legal_entity_id": made(998), "is_sample": True, "config": FULL_CONFIG},
        check=lambda body: body["is_sample"] is False,
    ),
    send("change a layout twice", "PUT", PROFILE_AT, body={"name": "W changed"}, again=200),
    send("change to a name that is taken", "PUT", PROFILE_AT, 409, body={"name": "W two"}),
    send("change an unknown layout", "PUT", PROFILES + "{nowhere}", 404, body={"name": "W new"}),
    send("change an unknown layout to a taken name", "PUT", PROFILES + "{nowhere}", 409, body={"name": "W one"}),
    send("change a layout without the right", "PUT", PROFILE_AT, 403, who="ann", body={"name": "W no"}),
    send("remove a layout", "DELETE", PROFILE_AT, 204),
    send("remove a layout twice", "DELETE", PROFILE_AT, 204, again=404),
    send("remove a layout four times at once", "DELETE", PROFILE_AT, 0, together=4, statuses=(204, 404)),
    send("remove an unknown layout", "DELETE", PROFILES + "{nowhere}", 404),
    send("remove a layout without the right", "DELETE", PROFILE_AT, 403, who="ann"),
]

CASES += WRITES
# ── Writes to a draft ────────────────────────────────────────────────────

rows_of_the_reads = seed
TABLES.append("oe_payroll_period")
AFAR = ("own", "company", "foreign", "archived")


async def seed(world: World) -> None:  # noqa: F811
    """What the reads have, and in every project a draft with one untimed line."""
    await rows_of_the_reads(world)
    for name in ("shared", *AFAR):
        sheet = await world.add(
            SHEET,
            project_id=world.projects[name],
            reference="FT-000400",
            date=date(2026, 6, 5),
            status="draft",
            metadata='{"keep": 1, "b": "x"}',
        )
        line = await world.add(
            LINE, timesheet_id=sheet, hours=Decimal("8"), resource_id=WORKER, cost_code="01", hour_type="regular"
        )
        world.objects[f"timesheet_id_{name}"], world.objects[f"line_id_{name}"] = sheet, line


async def locked(world: World) -> None:
    await world.add(
        "oe_payroll_period",
        project_id=world.projects["shared"],
        label="June",
        period_start=date(2026, 6, 1),
        period_end=date(2026, 6, 30),
        status="locked",
    )


async def unlocked(world: World) -> None:
    """The next case finds the month open again."""
    await world.db.execute("DELETE FROM oe_payroll_period WHERE project_id = $1", world.projects["shared"])


DRAFT = SHEETS + "{timesheet_id_shared}/"
ADD = DRAFT + "lines/"
ONE_LINE = ADD + "{line_id_shared}/"
_SHEET = SHEETS + "{timesheet_id}/"
_LINE = _SHEET + "lines/{line_id}/"
RECORDS |= dict.fromkeys(
    (f"PATCH {_SHEET}", f"DELETE {_SHEET}", f"POST {_SHEET}lines/", f"PATCH {_LINE}", f"DELETE {_LINE}"), True
)
_WORK = {"resource_id": WORKER, "hours": "7.5"}
BODY |= {
    f"POST {SHEETS}": {"project_id": "{project_id}", "date": "2026-06-02"},
    f"PATCH {_SHEET}": {"note": "neu"},
    f"POST {_SHEET}lines/": _WORK,
    f"PATCH {_LINE}": {"note": "neu"},
}
NEW_DAY = {"project_id": "{shared}", "date": "2026-06-02"}
MADE = {f"INSERT {SHEET}": 1}
ADDED = {f"INSERT {LINE}": 1}
CHANGED = {f"UPDATE {SHEET}": 1}
LINED = {f"UPDATE {LINE}": 1}


def draft(name: str, method: str, path: str, expect: int = 200, leaves: dict | None = None, **how: Any) -> Case:
    return Case(name, path, method=method, expect=expect, leaves=leaves or {}, **how)


_EVERY = {
    "project_id": "{shared}",
    "date": "2026-06-02",
    "note": " Süd ",
    "metadata": {"a": [1, 2.5], "created_by": "me"},
    "working_time_regime": " milog ",
    "lines": [
        {
            "resource_id": WORKER,
            "hours": 8,
            "cost_code": " 03 ",
            "wbs": "1",
            "note": "n",
            "is_daywork": True,
            "break_minutes": 30,
            "employer_kind": "own",
            "hour_type": "night",
            "boq_position_id": UNKNOWN,
            "variation_id": "{w_variation}",
            "employer_subcontractor_id": UNKNOWN,
        },
        {"resource_id": WORKER, "hours": "0.1250"},
        {"resource_id": WORKER},
    ],
}
CASES += [
    draft("enter a day: every field", "POST", SHEETS, 201, {**MADE, f"INSERT {LINE}": 3}, body=_EVERY),
    draft("enter a day: bare", "POST", SHEETS, 201, MADE, body=NEW_DAY),
    draft("enter a day twice", "POST", SHEETS, 201, {f"INSERT {SHEET}": 2}, body=NEW_DAY, again=201),
    draft("enter a line of nobody", "POST", SHEETS, 422, body={**NEW_DAY, "lines": [{"hours": 1}]}),
    draft(
        "enter clock times",
        "POST",
        SHEETS,
        201,
        {**MADE, **ADDED},
        body={
            **NEW_DAY,
            "lines": [{**_WORK, "started_at": "2026-06-02T07:00:00Z", "ended_at": "2026-06-02T15:00:00Z"}],
        },
    ),
    draft(
        "enter hours with five places",
        "POST",
        SHEETS,
        422,
        by="python",
        body={**NEW_DAY, "lines": [{**_WORK, "hours": "1.00001"}]},
    ),
    draft("enter into a locked period", "POST", SHEETS, 409, body=NEW_DAY, before=locked, by="python"),
    draft("enter from outside", "POST", SHEETS, 404, before=unlocked, body=NEW_DAY, who="stranger"),
    draft("enter as a viewer", "POST", SHEETS, 403, body=NEW_DAY, who="viewer"),
    draft(
        "change a day: every field",
        "PATCH",
        DRAFT,
        200,
        CHANGED,
        body={"date": "2026-06-03", "note": " x ", "metadata": {"b": 2, "c": None}, "working_time_regime": "milog"},
    ),
    draft("change a day: cleared", "PATCH", DRAFT, 200, CHANGED, body={"note": None, "working_time_regime": None}),
    draft("change a day: nothing sent", "PATCH", DRAFT, 200, body={}),
    draft("change a day: the same note", "PATCH", DRAFT, 200, CHANGED, body={"note": None}),
    draft("change a locked day", "PATCH", DRAFT, 409, body={"note": "x"}, before=locked, by="python"),
    draft(
        "change an approved day", "PATCH", SHEETS + FULL + "/", 400, before=unlocked, body={"note": "x"}, by="python"
    ),
    draft("change an unknown day", "PATCH", SHEETS + UNKNOWN + "/", 404, body={"note": "x"}),
    draft("change a day from outside", "PATCH", DRAFT, 404, body={"note": "x"}, who="stranger"),
    draft("remove a day", "DELETE", DRAFT, 204, {f"DELETE {SHEET}": 1, f"DELETE {LINE}": 1}, who="manager"),
    draft(
        "remove a day twice",
        "DELETE",
        DRAFT,
        204,
        {f"DELETE {SHEET}": 1, f"DELETE {LINE}": 1},
        who="manager",
        again=404,
    ),
    draft("remove a day as an editor", "DELETE", DRAFT, 403),
    draft("remove an approved day", "DELETE", SHEETS + FULL + "/", 400, who="manager", by="python"),
    draft("add a line", "POST", ADD, 200, ADDED, body=_WORK),
    draft("add a line of no hours", "POST", ADD, 200, ADDED, body={"resource_id": WORKER}),
    draft("add a line twice", "POST", ADD, 200, {f"INSERT {LINE}": 2}, body=_WORK, again=200),
    draft("add a line of both", "POST", ADD, 422, body={**_WORK, "equipment_id": UNKNOWN}),
    draft(
        "change a line",
        "PATCH",
        ONE_LINE,
        200,
        LINED,
        body={
            "hours": "3.5",
            "cost_code": " 9 ",
            "wbs": None,
            "note": "n",
            "is_daywork": True,
            "break_minutes": 15,
            "hour_type": "travel",
            "employer_kind": "own",
            "boq_position_id": UNKNOWN,
        },
    ),
    draft("change a line: the break", "PATCH", ONE_LINE, 200, LINED, body={"break_minutes": None}),
    draft("change a line: nothing sent", "PATCH", ONE_LINE, 200, body={}),
    draft("change a line: a null kind of hour", "PATCH", ONE_LINE, 200, body={"hour_type": None}),
    draft("change a line: nobody left", "PATCH", ONE_LINE, 422, body={"resource_id": None}),
    draft("change a line of another day", "PATCH", ADD + "{line_id_own}/", 404, body={"note": "x"}),
    draft("remove a line", "DELETE", ONE_LINE, 200, {f"DELETE {LINE}": 1}),
    draft("remove a line twice", "DELETE", ONE_LINE, 200, {f"DELETE {LINE}": 1}, again=404),
    draft("remove an unknown line", "DELETE", ADD + UNKNOWN + "/", 404),
]

STATUS = ROOT + "clock/status/?project_id="
CASES[:0] = [
    Case("who is on site", STATUS + "{shared}", check=lambda b: b["on_site_count"] == len(b["on_site"])),
    Case("who is on site, a project of others", STATUS + "{foreign}", who="stranger", expect=404),
    Case("who is on site, without a project", ROOT + "clock/status/", expect=422, by="python"),
]

RECORD = SHEETS + "working-time/?date_from=2026-05-01&date_to=2026-06-30&project_id="
CHECKED = ROOT + "clock/validation/?date=2026-05-06&project_id="
PREVIEW = ROOT + "payroll-export/preview/?period_from=2026-05-01&period_to=2027-05-31&profile_id="
MOMENTS = {SHEETS + "working-time/": "generated_at"}
CASES[:0] = [
    Case("the clock rules of a day", CHECKED + "{shared}"),
    Case("the clock rules of a day without clocks", CHECKED.replace("2026-05-06", "2024-01-01") + "{shared}"),
    Case("the clock rules in German", CHECKED + "{shared}", headers={"Accept-Language": "de"}),
    Case("the clock rules, a project of others", CHECKED + "{foreign}", who="stranger", expect=404),
    Case("the clock rules without a day", ROOT + "clock/validation/?project_id={shared}", expect=422, by="python"),
    Case("the working-time record", RECORD + "{shared}"),
    Case("the working-time record under the German rule", RECORD + "{shared}&regime=%20MiLoG"),
    Case("the working-time record of an empty period", RECORD.replace("2026-", "2023-") + "{shared}"),
    Case("the working-time record, a project of others", RECORD + "{foreign}", who="stranger", expect=404),
    Case(
        "the working-time record without dates", SHEETS + "working-time/?project_id={shared}", expect=422, by="python"
    ),
    Case("a payroll preview", PREVIEW + LAYOUT + "&project_id={shared}", who="manager"),
    # Corrections whose hours are gone have no project code, and Python gives such rows no order.
    Case("a payroll preview of every project the user reaches", PREVIEW + LAYOUT, who="manager", unordered=True),
    Case("a payroll preview of an administrator", PREVIEW + LAYOUT, who="admin", unordered=True),
    Case("a payroll preview of no layout", PREVIEW + UNKNOWN, who="manager", expect=404),
    Case("a payroll preview without the right", PREVIEW + LAYOUT, who="viewer", expect=403),
    Case(
        "a payroll preview of a project of others",
        PREVIEW + LAYOUT + "&project_id={foreign}",
        who="manager",
        expect=404,
    ),
    Case(
        "a payroll preview that ends before it starts",
        PREVIEW.replace("2027-05-31", "2026-04-01") + LAYOUT,
        who="manager",
        expect=422,
    ),
    Case(
        "a payroll preview of too long a period",
        PREVIEW.replace("2026-05-01", "2024-05-01") + LAYOUT,
        who="manager",
        expect=422,
    ),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "save a layout with every field", "config"),
    as_sent(CASES, "enter a day: every field", "metadata"),
]


# ── The clock, decisions on a sheet and days recorded offline ────────────────

arrive_before, leave_before = arrive, leave
RESOURCE, LEDGER, ORDER = "oe_resources_resource", "oe_field_sync_ledger", "oe_variations_order"
HAND, MATE, CREW, MACHINE = (made(701 + at) for at in range(4))
#: Copies of the projects whose lists other cases count.
COPIES = {name: made(801 + at) for at, name in enumerate(AFAR)} | {"shared": APART}
CREW_EVENTS, BUILT = EVENTS + "crew/", ROOT + "clock/build-timesheet/"
OFFLINE, WITHDRAWN = SHEETS + "offline/", SHEETS + "offline/withdraw/"
DECIDED = {name: EVENTS + "{event_id}/" + name + "/" for name in ("approve", "reject")}
STEP = {name: _SHEET + name + "/" for name in ("submit", "approve", "reverse")}


async def arrive(world: World) -> None:  # noqa: F811
    await arrive_before(world)
    for name in AFAR:
        row = await world.db.fetchrow("SELECT * FROM oe_projects_project WHERE id = $1", world.projects[name])
        await world.add("oe_projects_project", **dict(row or {}) | {"id": COPIES[name], "name": f"copy of {name}"})
    for at, (ident, kind) in enumerate(((HAND, "person"), (MATE, "person"), (CREW, "crew"))):
        await world.add(
            RESOURCE,
            id=ident,
            code=f"FT-W-{at}",
            name=f"Kürşat {at}",
            resource_type=kind,
            default_cost_rate=Decimal("42.1250") if ident == HAND else Decimal("0"),
            currency="EUR",
            status="active",
            notes="",
            metadata="{}",
        )
    for member in (HAND, MATE):
        await world.fill(
            "oe_resources_resource_link",
            primary_resource_id=CREW,
            secondary_resource_id=member,
            link_type="crew_member",
        )
    await world.fill("oe_equipment_equipment", id=MACHINE, code="FT-W-M", name="W digger")
    for rate in ("80", "95.5"):
        await world.fill(
            "oe_equipment_rental",
            equipment_id=MACHINE,
            project_id=APART,
            start_date="2026-06-01",
            internal_rate_per_hour=Decimal(rate),
        )
    for worker in (HAND, CREW):
        await world.add(CONSENT, project_id=APART, resource_id=worker, granted=True, granted_at=START, text_version="1")
    order = await world.fill(ORDER, project_id=APART, code="W-2", status="issued")
    await world.add(
        "oe_payroll_period",
        project_id=APART,
        label="June 2028",
        period_start=date(2028, 6, 1),
        period_end=date(2028, 6, 30),
        status="locked",
    )

    async def clock(number: int, project: str, **values: Any) -> str:
        row = {
            "id": made(number),
            "project_id": project,
            "resource_id": HAND,
            "kind": "in",
            "occurred_at": datetime(2026, 6, 1, 7, tzinfo=UTC),
            "inside": True,
            "approval_status": "not_required",
            "position_purged_at": START,
            **values,
        }
        return await world.add(EVENT, **row)

    async def sheet(name: str, day: date, *lines: dict[str, Any], project: str = APART, **values: Any) -> str:
        row = {"project_id": project, "reference": f"W-{name}", "date": day, "status": "draft", "metadata": "{}"}
        made_sheet = await world.add(SHEET, **row | values)
        for at, line in enumerate(lines):
            row = {"timesheet_id": made_sheet, "hours": Decimal("8"), "cost_code": "01", "hour_type": "regular"}
            who = {} if "equipment_id" in line else {"resource_id": HAND}
            await world.add(LINE, **row | who | {"created_at": START + timedelta(seconds=at)} | line)
        return made_sheet

    # A tap the server has already taken, in each project that the general cases write to.
    for at, name in enumerate(RECORD_PROJECTS):
        for more, key in enumerate(("W known 1", "W known 1:0")):
            await clock(
                960 + 2 * at + more,
                world.projects[name],
                client_op_id=key,
                occurred_at=datetime(2026, 1, 1, 0, 0, 0, 2 * at + more, tzinfo=UTC),
            )
        waiting = {"inside": False, "approval_status": "pending", "distance_m": Decimal("41.5")}
        name_it(world, f"event_id_{name}", await clock(970 + at, COPIES[name], **waiting, kind="out"))
        copy = {"project": COPIES[name]}
        name_it(world, f"w_draft_{name}", await sheet("draft", date(2026, 6, 8), {}, **copy))
        sent = {"status": "submitted", "submitted_by": world.people["ben"], "submitted_at": START}
        name_it(world, f"w_sent_{name}", await sheet("sent", date(2026, 6, 9), {}, **copy, **sent))
        passed = sent | {"status": "approved", "approved_by": world.people["manager"], "approved_at": START}
        name_it(world, f"w_passed_{name}", await sheet("passed", date(2026, 6, 10), {}, **copy, **passed))
    name_it(world, "w_rejected", await clock(975, APART, inside=False, approval_status="rejected"))
    name_it(world, "w_decided", await clock(976, APART, inside=False, approval_status="approved", kind="out"))

    at_work = {"hours": Decimal("7.5"), "note": " Gräben "}
    daywork = {"is_daywork": True, "variation_id": order}
    machine = {"equipment_id": MACHINE, "hours": Decimal("2.25")}
    work = ({**at_work, **daywork}, {"hours": Decimal("0.3333"), **daywork}, {**machine, "is_daywork": True}, machine)
    for name, state in (("w_daywork", sent), ("w_undone", passed)):
        name_it(world, name, await sheet(name, date(2026, 6, 11), *work, **state))
    name_it(world, "w_bare", await sheet("bare", date(2026, 6, 12)))
    name_it(world, "w_uncoded", await sheet("uncoded", date(2026, 6, 13), {"cost_code": " "}))
    name_it(world, "w_too_long", await sheet("long", date(2026, 6, 14), {"hours": Decimal("24.5")}))
    name_it(world, "w_closed", await sheet("closed", date(2028, 6, 1), {}))

    # Two days of closed shifts, the second with a clock outside, and two days that have their sheet.
    for at, (day, hour, kind) in enumerate(
        ((15, 7, "in"), (15, 11, "out"), (15, 12, "in"), (16, 2, "out"), (18, 7, "in"), (18, 16, "out"))
    ):
        flag = {"inside": False, "approval_status": "pending"} if at == 5 else {}
        when = datetime(2026, 6, day, hour, 30, 15, 250000, tzinfo=UTC)
        await clock(980 + at, APART, kind=kind, occurred_at=when, geofence_id=made(810), **flag)
    source = {"metadata": '{"source": "clock"}'}
    await sheet("clock sent", date(2026, 6, 17), {}, **sent, **source)
    await sheet("clock draft", date(2026, 6, 18), {}, {}, **source)

    kept = await sheet("kept", date(2026, 6, 19), {"note": "n"}, note="Regen", metadata='{"b": 1, "offline": {}}')
    name_it(world, "w_kept", kept)
    for key, kind, result, of in (
        ("W kept 001", "field.time.timesheet", "field_timesheet", kept),
        ("W sent 001", "field.time.timesheet", "field_timesheet", world.objects["w_sent_shared"]),
        ("W gone 001", "field.time.timesheet", "field_timesheet_withdrawn", None),
        ("W other 01", "field.other", "other", None),
    ):
        row = {"client_op_id": key, "op_kind": kind, "result_type": result, "result_id": of}
        await world.add(LEDGER, project_id=APART, user_id=world.people["ann"], **row)


async def leave(world: World) -> None:  # noqa: F811
    for project in COPIES.values():
        for table in (EVENT, LEDGER, SHEET, ORDER, "oe_payroll_period"):
            await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", project)
    await leave_before(world)
    for name in AFAR:
        await world.db.execute("DELETE FROM oe_projects_project WHERE id = $1", COPIES[name])
    await world.db.execute("DELETE FROM oe_equipment_equipment WHERE id = $1", MACHINE)
    await world.db.execute(f"DELETE FROM {RESOURCE} WHERE id = ANY($1)", [HAND, MATE, CREW])


RECORDS |= {
    f"POST {DECIDED['approve']}": True,
    f"POST {DECIDED['reject']}": True,
    f"POST {STEP['submit']}": "w_draft",
    f"POST {STEP['approve']}": "w_sent",
    f"POST {STEP['reverse']}": "w_passed",
}
AT_GATE = {"latitude": 48.1234567, "longitude": 11.5}
BODY |= {
    f"POST {EVENTS}": {
        "project_id": "{project_id}",
        "resource_id": HAND,
        "kind": "in",
        **AT_GATE,
        "client_op_id": "W known 1",
    },
    f"POST {CREW_EVENTS}": {
        "project_id": "{project_id}",
        "resource_id": HAND,
        "kind": "in",
        **AT_GATE,
        "client_op_id": "W known 1",
    },
    f"POST {DECIDED['approve']}": {"reason": "was sent to the depot"},
    f"POST {DECIDED['reject']}": {"reason": "was at home"},
    f"POST {BUILT}": {"project_id": "{project_id}", "date": "2026-06-25"},
    f"POST {OFFLINE}": {"entry_key": "W device 1", "project_id": "{project_id}", "date": "2026-06-26"},
    f"POST {WITHDRAWN}": {"entry_key": "W device 9", "project_id": "{project_id}"},
    f"POST {STEP['reverse']}": {"note": "twice"},
}
#: Python writes the sheet, its lines and its state one after the other.
IN_STEPS |= {f"POST {path}" for path in (*STEP.values(), BUILT, OFFLINE, WITHDRAWN)}


def step(name: str, path: str, expect: int = 200, body: Any = None, **how: Any) -> Case:
    """A write others listen to: what they make of it counts as well."""
    how.setdefault("who", "manager")
    how.setdefault("leaves", {} if expect >= 400 else None)
    return Case(name, path, method="POST", expect=expect, body=body, **how)


def tap(name: str, expect: int = 201, path: str = EVENTS, **values: Any) -> Case:
    keys = ("by", "who", "leaves", "again", "together", "statuses", "headers", "check")
    how = {"who": "ann"} | {key: values.pop(key) for key in keys if key in values}
    body = {"project_id": "{apart}", "resource_id": HAND, "kind": "in", **AT_GATE} | values
    return step(name, path, expect, body, **how)


def code(wanted: str):  # noqa: ANN201
    return lambda body: body["detail"]["code"] == wanted


def skips(events: int, *codes: str):  # noqa: ANN201
    return lambda body: len(body["events"]) == events and [row["code"] for row in body["skipped"]] == list(codes)


def offline(name: str, expect: int = 200, path: str = OFFLINE, **values: Any) -> Case:
    keys = ("by", "who", "leaves", "again", "headers", "check")
    how = {"who": "ann"} | {key: values.pop(key) for key in keys if key in values}
    body = {"entry_key": "W device 2", "project_id": "{apart}"} | values
    return step(name, path, expect, body if path == WITHDRAWN else {"date": "2026-06-26"} | body, **how)


def came(outcome: str, submitted: bool = False, lines: int | None = None):  # noqa: ANN201
    return lambda body: (
        (body["outcome"], body["submitted"]) == (outcome, submitted)
        and (lines is None or len(body["timesheet"]["lines"]) == lines)
    )


def withdrawn(body: Any) -> bool:
    return body["outcome"] == "withdrawn" and body["timesheet"] is None


def at(name: str, which: str) -> str:
    return STEP[which].replace("{timesheet_id}", "{" + name + "}")


def event(name: str, which: str) -> str:
    return DECIDED[which].replace("{event_id}", "{" + name + "}")


OUTSIDE = {"latitude": 48.13, "longitude": 11.5}
_TIMED = {"resource_id": HAND, "cost_code": "01", "started_at": "2026-06-26T22:00:00+02:00"}
_TIMED |= {"ended_at": "2026-06-27T06:30:00+02:00", "break_minutes": 30}
_CODED = {"resource_id": HAND, "hours": "8", "cost_code": "01"}
_KEPT = {"entry_key": "W kept 001", "date": "2026-06-19", "note": "Regen"}
_SENT = {"entry_key": "W sent 001", "date": "2026-06-09"}
CASES += [
    draft(
        "enter one clock time",
        "POST",
        SHEETS,
        0,
        None,
        by="python",
        body={**BODY[f"POST {SHEETS}"], "lines": [{**_WORK, "started_at": "2026-06-02T07:00:00Z"}]},
    ),
    tap("clock in at the gate", check=lambda body: body["inside"] and body["approval_status"] == "not_required"),
    tap("clock in with everything", accuracy_m=12.345, client_op_id="W tap 1", note=" Tor "),
    tap(
        "clock in outside",
        **OUTSIDE,
        check=lambda body: body["approval_status"] == "pending" and body["distance_m"] > 600,
    ),
    tap("clock in long ago", occurred_at="2026-01-01T08:00:00+01:00", check=lambda body: body["latitude"] is None),
    tap("clock out", kind="out", resource_id=WORKER, check=lambda body: body["pair_event_id"] == made(901)),
    tap("clock in twice", again=409),
    tap("clock in twice with one key", client_op_id="W tap 2", again=201),
    tap("clock in four times at once", 0, together=4, statuses=(201, 409), python_repeats=True),
    tap("clock in who is in", 409, resource_id=WORKER, check=code("already_clocked_in")),
    tap("clock in who is in, German", 409, resource_id=WORKER, headers={"Accept-Language": "de"}),
    tap("clock out who is out", 409, kind="out", check=code("not_clocked_in")),
    tap("clock in without consent", 422, resource_id=MATE, check=code("consent_required")),
    tap("clock in where the clock is off", 422, project_id="{shared}", check=code("clock_disabled")),
    tap("clock off the globe", 422, latitude=91, by="python"),
    tap("clock no kind", 422, kind="pause", by="python"),
    tap("clock as a viewer", 403, who="viewer"),
    tap("clock on a project of others", 404, project_id="{foreign}", who="stranger"),
    tap("clock a crew in", path=CREW_EVENTS, resource_id=CREW, check=skips(2, "consent_required")),
    tap("clock a crew in outside", path=CREW_EVENTS, resource_id=CREW, **OUTSIDE, note="n"),
    tap("clock a crew twice with one key", path=CREW_EVENTS, resource_id=CREW, client_op_id="W crew", again=201),
    tap("clock a crew twice", path=CREW_EVENTS, resource_id=CREW, again=201),
    tap(
        "clock a crew where the clock is off",
        path=CREW_EVENTS,
        resource_id=CREW,
        project_id="{shared}",
        leaves={},
        check=skips(0, *["clock_disabled"] * 3),
    ),
    tap("clock a crew as a viewer", 403, path=CREW_EVENTS, who="viewer"),
    tap("clock a crew of others", 404, path=CREW_EVENTS, project_id="{foreign}", who="stranger"),
    step("approve a clock", event("event_id_shared", "approve"), body={"reason": "  on an errand  "}, again=409),
    step("approve a rejected clock", event("w_rejected", "approve"), body={"reason": "looked again"}),
    step("reject a clock", event("event_id_shared", "reject"), body={"reason": "not there"}, again=409),
    step("reject a clock twice", event("w_rejected", "reject"), 409, {"reason": "not there"}),
    step("reject an approved clock", event("w_decided", "reject"), 409, {"reason": "not there"}),
    step("decide for too short a reason", event("event_id_shared", "approve"), 422, {"reason": "ok"}, by="python"),
    step("approve an unknown clock", event("nowhere", "approve"), 404, {"reason": "not there"}),
    step("approve a clock of others", event("event_id_foreign", "approve"), 404, {"reason": "why"}, who="stranger"),
    step("approve a clock as an editor", event("event_id_shared", "approve"), 403, {"reason": "why"}, who="ann"),
    step(
        "build a day",
        BUILT,
        body={"project_id": "{apart}", "date": "2026-06-15"},
        check=lambda body: len(body["lines"]) == 2 and body["lines"][0]["cost_code"] == "01",
    ),
    step(
        "build a day again",
        BUILT,
        body={"project_id": "{apart}", "date": "2026-06-18"},
        who="ann",
        check=lambda body: len(body["lines"]) == 1 and body["reference"] == "W-clock draft",
    ),
    step("build a day twice", BUILT, body={"project_id": "{apart}", "date": "2026-06-15"}, again=200),
    step("build a day that is sent", BUILT, 409, {"project_id": "{apart}", "date": "2026-06-17"}),
    step("build a day of a locked period", BUILT, 409, {"project_id": "{apart}", "date": "2028-06-02"}, by="python"),
    step("build no day", BUILT, 422, {"project_id": "{apart}"}, by="python"),
    step("build a day of others", BUILT, 404, {"project_id": "{foreign}", "date": "2026-06-15"}, who="stranger"),
    step("build a day as a viewer", BUILT, 403, {"project_id": "{apart}", "date": "2026-06-15"}, who="viewer"),
    step("send a day", at("w_draft_shared", "submit"), who="ann", again=400),
    step("send a day that is sent", at("w_sent_shared", "submit"), 400),
    step("send a day without lines", at("w_bare", "submit"), 400),
    step("send a day without a cost code", at("w_uncoded", "submit"), 422, by="python"),
    step("send a day of 24.5 hours", at("w_too_long", "submit"), 422, by="python"),
    step("send a day of a locked period", at("w_closed", "submit"), 409, by="python"),
    step("send an unknown day", at("nowhere", "submit"), 404),
    step("send a day of others", at("w_draft_foreign", "submit"), 404, who="stranger"),
    step("send a day as a viewer", at("w_draft_shared", "submit"), 403, who="viewer"),
    step("approve a day", at("w_sent_shared", "approve"), check=lambda body: body["status"] == "approved", again=400),
    step(
        "approve a day with daywork",
        at("w_daywork", "approve"),
        check=lambda body: sum(line["daywork_sheet_id"] is not None for line in body["lines"]) == 3,
    ),
    step("approve a draft", at("w_draft_shared", "approve"), 400),
    step("approve an unknown day", at("nowhere", "approve"), 404),
    step("approve a day of others", at("w_sent_foreign", "approve"), 404, who="stranger"),
    step("approve a day as an editor", at("w_sent_shared", "approve"), 403, who="ann"),
    step(
        "reverse a day",
        at("w_undone", "reverse"),
        body={"note": " wrong site "},
        check=lambda body: body["status"] == "approved" and len(body["lines"]) == 4,
        again=400,
    ),
    step("reverse a day without a word", at("w_passed_shared", "reverse"), body={}),
    step("reverse a draft", at("w_draft_shared", "reverse"), 400, {}),
    step("reverse an unknown day", at("nowhere", "reverse"), 404, {}),
    step("reverse a day of others", at("w_passed_foreign", "reverse"), 404, {}, who="stranger"),
    step("reverse a day as an editor", at("w_passed_shared", "reverse"), 403, {}, who="ann"),
    offline(
        "a day arrives with everything",
        note=" Frost ",
        metadata={"b": [1, None], "a": "ü"},
        lines=[_TIMED, _CODED],
        captured_at="2026-06-26T18:00:00+02:00",
        device=" Tablet 3 ",
        check=came("created", lines=2),
        again=200,
    ),
    offline("a day arrives and is sent", lines=[_TIMED], submit=True, check=came("created", True, 1), again=200),
    offline("a day arrives that cannot be sent", lines=[_WORK], submit=True, check=came("created", False, 1)),
    offline("a day arrives empty and is to be sent", submit=True, check=lambda body: body["detail"] is not None),
    offline("a day arrives again", **_KEPT, lines=[{**_CODED, "note": "n"}], check=came("replayed"), leaves={}),
    offline("a sent day arrives again", **_SENT, lines=[_CODED], check=came("replayed", True), leaves={}),
    offline("a day arrives corrected", **_KEPT, lines=[_CODED, _CODED], check=came("updated", lines=2)),
    offline("a day arrives corrected and is sent", **_KEPT, lines=[_CODED], submit=True, check=came("updated", True)),
    offline("a day arrives moved", entry_key="W kept 001", date="2026-06-20", metadata={"b": 2}),
    offline("a sent day arrives corrected", 409, **_SENT, lines=[_TIMED]),
    offline("a withdrawn day arrives", 409, entry_key="W gone 001"),
    offline("a day arrives with the key of another record", 409, entry_key="W other 01"),
    offline("a day arrives for a locked period", 409, date="2028-06-03", by="python"),
    offline("a day arrives with a line of nobody", 422, lines=[{"hours": 1}]),
    offline("a day arrives with too short a key", 422, entry_key="short", by="python"),
    offline("a day arrives for others", 404, project_id="{foreign}", who="stranger"),
    offline("a day arrives from a viewer", 403, who="viewer"),
    offline("withdraw a day", path=WITHDRAWN, entry_key="W kept 001", who="manager", check=withdrawn, again=200),
    offline("withdraw a day before it arrives", path=WITHDRAWN, who="manager", check=withdrawn, again=200),
    offline(
        "withdraw a withdrawn day",
        path=WITHDRAWN,
        entry_key="W gone 001",
        who="manager",
        leaves={},
        check=lambda body: body["detail"] == "Already withdrawn.",
    ),
    offline("withdraw a sent day", 409, path=WITHDRAWN, entry_key="W sent 001", who="manager"),
    offline("withdraw another record", 409, path=WITHDRAWN, entry_key="W other 01", who="manager"),
    offline("withdraw a day of others", 404, path=WITHDRAWN, project_id="{foreign}", who="stranger"),
    offline("withdraw a day as an editor", 403, path=WITHDRAWN),
]
CASES += changed_rules("field_time", CHECKED + "{shared}")

# ── The rules of a day, productivity, suggestions and export runs ────────────

TELL = SHEETS + "{}/validation/"
LOOK = ROOT + "productivity/?project_id={}&date_from={}&date_to={}"
SUGGEST = SHEETS + "suggest-cost-codes/"
RECORD_CSV = SHEETS + "working-time.csv?date_from=2026-05-01&date_to=2026-06-30&project_id="
RUN_FILES = RUNS + "{{run_{}}}/file"
GERMAN = {"Accept-Language": "de"}
JULY = {"profile_id": PAYROLL, "period_from": "2026-07-01", "period_to": "2026-07-05", "project_ids": ["{apart}"]}
#: The approved day of July has three keys, one for each worker, code and kind of hour.
RUN_MADE = {f"INSERT {RUN}": 1, f"INSERT {RUN_LINE}": 3}
BODY |= {f"POST {SUGGEST}": {"text": "concrete wall"}, f"POST {RUNS}": JULY}


def said(status: str, *failed: str):  # noqa: ANN201
    """The status, and the rules that failed in their order."""
    return lambda body: (
        body["status"] == status
        and [one["rule_id"].split(".")[1] for one in body["results"] if not one["passed"]] == list(failed)
    )


def row(body: Any, code: str) -> dict:
    return next(row for row in body["rows"] if row["cost_code"] == code)


def suggest(name: str, expect: int = 200, project: str = "{apart}", text: Any = "concrete wall", **how: Any) -> Case:
    body = {"text": text} | how.pop("more", {})
    return send(name, "POST", f"{SUGGEST}?project_id={project}", expect, body=body, leaves={}, **how)


def export(name: str, expect: int = 201, **values: Any) -> Case:
    keys = ("by", "who", "leaves", "headers", "check")
    how = {key: values.pop(key) for key in keys if key in values}
    return send(name, "POST", RUNS, expect, body={**JULY, **values}, **how)


FAILED_DAY = (
    "hours_per_day_max",
    *["line_complete"] * 2,
    *["cost_code_resolves"] * 2,
    *["daywork_needs_variation"] * 2,
)
CASES += [
    Case("the rules of a faulty day", TELL.format(FAULTY), check=said("errors", *FAILED_DAY)),
    Case("the rules of a faulty day, German", TELL.format(FAULTY), headers=GERMAN),
    Case("the rules of a clean day", TELL.format(CLEAN), check=said("passed")),
    Case("the rules of a day without lines", TELL.format(EMPTY_DAY), check=lambda body: body["score"] is None),
    Case("the rules of a clocked day", TELL.format(CLOCKED)),
    Case("the rules of a day recorded offline", TELL.format(SYNCED), by="python"),
    Case("the rules of an approved day", TELL.format(FULL)),
    Case("the rules of a day of another project", TELL.format(FOREIGN), who="stranger", expect=404),
    Case("the rules of an unknown day", TELL.format(UNKNOWN), expect=404, by="python"),
    Case("the rules of a day that is no id", TELL.format("x"), expect=400, by="python"),
    Case("the rules of a day without the right", TELL.format(CLEAN), who="nobody", expect=403),
    Case(
        "productivity of two weeks",
        LOOK.format("{apart}", "2026-07-01", "2026-07-14"),
        check=lambda body: (
            len(body["weeks"]) == 3
            and row(body, "W-CONC")["installed_quantity"] == "20.6250"
            and row(body, "W-CONC")["quantity_source"] == "measurement"
            and row(body, "W-CONC")["crews"][0]["crew_name"] == "Crew Ost"
            and row(body, "W-SLAB")["light"] == "grey"
            and row(body, "05")["light"] == "red"
            and row(body, "02")["quantity_source"] == "progress"
            and row(body, "off the bill")["status"] == "no_baseline"
        ),
    ),
    Case(
        "productivity, German",
        LOOK.format("{apart}", "2026-07-01", "2026-07-14"),
        headers=GERMAN,
        check=lambda body: {"warning", "info"} <= {finding["severity"] for finding in body["findings"]},
    ),
    Case("productivity of one day", LOOK.format("{apart}", "2026-07-08", "2026-07-08")),
    Case("productivity of a week that took back progress", LOOK.format("{apart}", "2026-07-13", "2026-07-14")),
    Case("productivity of the longest period", LOOK.format("{apart}", "2026-01-01", "2027-01-06")),
    Case(
        "productivity of a period nothing was done in",
        LOOK.format("{apart}", "2020-01-01", "2020-01-31"),
        check=lambda body: body["rows"] == [] and body["totals"]["light"] == "grey",
    ),
    Case("productivity of another project", LOOK.format("{shared}", "2026-05-01", "2026-06-30")),
    Case("productivity of a day too many", LOOK.format("{apart}", "2026-01-01", "2027-01-07"), expect=400),
    Case("productivity from the end", LOOK.format("{apart}", "2026-07-14", "2026-07-01"), expect=400),
    Case(
        "productivity from the end, German",
        LOOK.format("{apart}", "2026-07-14", "2026-07-01"),
        expect=400,
        headers=GERMAN,
    ),
    Case("productivity without a period", ROOT + "productivity/?project_id={apart}", expect=422, by="python"),
    Case(
        "productivity, a project of others",
        LOOK.format("{foreign}", "2026-07-01", "2026-07-14"),
        who="stranger",
        expect=404,
    ),
    suggest("codes for a text", check=lambda body: body["suggestions"][0]["code"] == "W-CONC" and not body["applied"]),
    suggest("codes for a text with odd spaces", text=" CONCRETE \t  Slab ", more={"limit": 2}),
    suggest("codes for a text in another alphabet", text="бетон ß", more={"limit": 25}),
    suggest("codes for a long text", text="steel formwork of the slab " * 20),
    suggest("one code", more={"limit": 1, "other": True}, check=lambda body: len(body["suggestions"]) == 1),
    suggest("no code at all", more={"limit": 0}, expect=422, by="python"),
    suggest("codes for no text", text="  ", expect=422, by="python"),
    suggest("codes for a text that is none", text=5, expect=422, by="python"),
    suggest("codes of a project of others", project="{foreign}", who="stranger", expect=404),
    suggest("codes of a project of others, German", project="{foreign}", who="stranger", expect=404, headers=GERMAN),
    suggest("codes without the right", who="nobody", expect=403),
    Case("the working-time file", RECORD_CSV + "{shared}"),
    Case("the working-time file under the German rule", RECORD_CSV + "{shared}&regime=milog"),
    Case("the working-time file of an empty period", RECORD_CSV.replace("2026-", "2023-") + "{shared}"),
    Case("the working-time file, a project of others", RECORD_CSV + "{foreign}", who="stranger", expect=404),
    Case(
        "the working-time file, a project of others, German",
        RECORD_CSV + "{foreign}",
        who="stranger",
        expect=404,
        headers=GERMAN,
    ),
    Case(
        "the working-time file without dates", SHEETS + "working-time.csv?project_id={shared}", expect=422, by="python"
    ),
    Case("the file of a run", RUN_FILES.format(1), who="manager"),
    Case("the file of a run with a mark", RUN_FILES.format(2), who="lead"),
    Case("the file of a run in latin-1", RUN_FILES.format(3), who="admin"),
    Case("the file of a run that names no encoding", RUN_FILES.format(4), who="stranger"),
    Case("the file of a run of others", RUN_FILES.format(2), who="manager", expect=404),
    Case("the file of a run of others, German", RUN_FILES.format(2), who="manager", expect=404, headers=GERMAN),
    Case("the file of an unknown run", RUNS + UNKNOWN + "/file", who="manager", expect=404),
    Case("the file of a run that is no id", RUNS + "x/file", who="manager", expect=400, by="python"),
    Case("the file of a run without the right", RUN_FILES.format(1), who="ann", expect=403),
    export(
        "export the hours",
        leaves=RUN_MADE,
        check=lambda body: (body["number"], body["row_count"], body["total_hours"]) == (5, 3, "16.75"),
    ),
    export("export the hours, the project twice", leaves=RUN_MADE, project_ids=["{apart}", "{apart}"]),
    export("export with an issue", 422, profile_id=LAYOUT, project_ids=["{shared}"], period_to="2027-07-31"),
    export(
        "export with an issue, German",
        422,
        profile_id=LAYOUT,
        project_ids=["{shared}"],
        period_to="2027-07-31",
        headers=GERMAN,
    ),
    export("export nothing", 422, period_from="2026-09-01", period_to="2026-09-30"),
    export("export nothing, German", 422, period_from="2026-09-01", period_to="2026-09-30", headers=GERMAN),
    export("export a period from its end", 422, period_to="2026-06-01"),
    export("export too long a period", 422, period_to="2027-07-31", period_from="2026-01-01"),
    export("export in an unknown layout", 404, profile_id=UNKNOWN),
    export("export a project of others", 404, project_ids=["{apart}", "{foreign}"]),
    export("export without a period", 422, period_to=None, by="python"),
    export("export without the right", 403, who="ann"),
]
CASES += changed_rules("field_productivity", LOOK.format("{apart}", "2026-07-01", "2026-07-14"))
