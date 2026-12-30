"""Field time: timesheets, the time clock and payroll exports. These are people's working hours."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import shipped
from kit import Case, World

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
    await world.add(PROFILE, name="A profile", is_sample=False, legal_entity_id=UNKNOWN, config="{}")

    for number, projects in ((1, ["shared"]), (2, ["own"]), (3, ["shared", "foreign"]), (4, [])):
        run = await world.add(
            RUN,
            number=number,
            profile_name=f"run {number}",
            profile_snapshot="{}",
            period_from=MAY,
            period_to=MAY + timedelta(days=30),
            project_ids=json.dumps([world.projects[name] for name in projects]),
            row_count=len(projects),
            correction_count=0,
            worker_count=1,
            total_hours=Decimal("8") * len(projects),
            filename=f"{number}.csv",
            sha256="0" * 64,
            content="",
        )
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
QUERY = {CONSENTS: CONSENT_QUERY}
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
    Case("timesheets, newest day first", SHEETS + SHARED, check=references("TS-0009", "TS-0008")),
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
