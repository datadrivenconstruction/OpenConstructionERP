"""People and machines: the generated rows and cases, and certificates around today."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from generated.resources import CASES as WRITTEN
from generated.resources import ROWS
from kit import Case, World, project_cases, put, role_cases, standard_cases

TABLES = [
    "oe_resources_resource_request",
    "oe_resources_assignment",
    "oe_resources_availability_window",
    "oe_resources_rate",
    "oe_resources_resource_skill",
    "oe_resources_resource_link",
    "oe_resources_certification",
    "oe_resources_skill",
    "oe_resources_resource",
]
ROOT = "/api/v1/resources/"
EXPIRING, SKILLS = ROOT + "certifications/expiring", ROOT + "skills/"
RESOURCE = ROWS["oe_resources_resource"][0]["id"]


UNITS = ROOT + "resources/"
BOOKINGS = ROOT + "assignments/"
BY_PROJECT, BY_ACTIVITY = BOOKINGS + "by-project/", BOOKINGS + "by-activity/{activity}"
REQUESTS, WINDOWS = ROOT + "requests/", ROOT + "availability/"
TYPES = ROOT + "certifications/types"
MINE = UNITS + "{crane}"


def at(day: int, hour: int = 8, micro: int = 0) -> datetime:
    return datetime(2026, 5, day, hour, 0, 0, micro, tzinfo=UTC)


async def bookings(world: World) -> None:
    """A crane with a price history, a calendar and bookings in every project."""
    skill = await world.add("oe_resources_skill", code="Z-RIG", name='Anschläger "A"', metadata='{"b": 1, "a": 2}')
    for i, (code, home) in enumerate((("R-CRANE", "shared"), ("R-POOL", None), ("R-AWAY", "foreign"))):
        unit = await world.add(
            "oe_resources_resource",
            code=code,
            name=f"Kran {i} Ü",
            resource_type="equipment" if i == 0 else "crew",
            status="active" if i < 2 else "retired",
            home_project_id=world.projects[home] if home else None,
            default_cost_rate=Decimal("0") if i else Decimal("12345678901234.5"),
            currency="CHF" if i == 0 else "",
            metadata='{"z": 1, "a": [true, null]}',
        )
        world.objects.setdefault(("crane", "pool", "away")[i], unit)
    crane = world.objects["crane"]
    for level in ("expert", "trainee"):
        await world.add(
            "oe_resources_resource_skill",
            resource_id=crane,
            skill_id=skill if level == "expert" else await world.add("oe_resources_skill", code=level, name=level),
            level=level,
            acquired_at="2025-01-31",
        )
    for kind, rate, start, end in (
        ("cost", "0", date(2026, 1, 1), date(2026, 3, 31)),
        ("cost", "150.25", date(2026, 4, 1), None),
        ("billing", "0.0001", date(2026, 1, 1), None),
    ):
        await world.add(
            "oe_resources_rate",
            resource_id=crane,
            rate=Decimal(rate),
            rate_type=kind,
            effective_from=start,
            effective_to=end,
            currency="EUR",
        )
    for i, day in enumerate((10, 2, 20)):
        window = await world.add(
            "oe_resources_availability_window",
            resource_id=crane,
            window_type="holiday" if i else "available",
            start_at=at(day, micro=5000 if i else 0),
            end_at=at(day + 1),
            recurrence_rule=None if i else "FREQ=WEEKLY",
        )
        world.objects.setdefault("window", window)
    for name in ("shared", "own", "foreign", "company", "archived"):
        project = world.projects[name]
        schedule = await world.add(
            "oe_schedule_schedule", project_id=project, name="Plan", description="", status="draft"
        )
        activity = await world.add(
            "oe_schedule_activity",
            schedule_id=schedule,
            name="Heben",
            description="",
            wbs_code="",
            start_date="2026-05-01",
            end_date="2026-05-30",
            duration_days=30,
            progress_pct="0",
            status="not_started",
            activity_type="task",
            color="#0071e3",
            sort_order=0,
        )
        world.objects[f"activity_{name}"] = activity
        for i in range(3):
            booking = await world.add(
                "oe_resources_assignment",
                resource_id=crane,
                project_id=project,
                activity_id=activity if i else None,
                start_at=at(3 + i * 4 + ("shared", "own", "foreign", "company", "archived").index(name), micro=i),
                end_at=at(28),
                status="confirmed" if i else "proposed",
                allocation_percent=50 * i,
                planned_effort_h=Decimal("0") if i == 1 else Decimal("7.5") if i else None,
                priority=1 + i,
                cost_rate=Decimal("99.9900") * i,
                currency="EUR" if i else "",
                work_order_id="WO-1" if i else None,
                created_by=world.people["ann"],
            )
            world.objects.setdefault(f"booking_{name}", booking)
        request = await world.add(
            "oe_resources_resource_request",
            project_id=project,
            title=f"Kranführer {name}",
            required_skills=f'["{skill}"]',
            start_at=at(4),
            end_at=at(9),
            quantity=2,
        )
        world.objects[f"request_{name}"] = request
        await world.add(
            "oe_resources_resource_request",
            project_id=project,
            title="ohne",
            status="cancelled",
            start_at=at(4),
            end_at=at(9),
            created_at=at(1),
        )
    world.objects["cert"] = await world.add("oe_resources_certification", resource_id=crane, cert_type="")
    world.objects["link"] = await world.add(
        "oe_resources_resource_link", primary_resource_id=crane, secondary_resource_id=world.objects["pool"]
    )


async def seed(world: World) -> None:
    await put(world, ROWS)
    await bookings(world)
    today = datetime.now(UTC)
    for i, days in enumerate((-1, 0, 1, 60, 61, 365, 366)):
        for j, status in enumerate(("valid", "revoked")):
            await world.add(
                "oe_resources_certification",
                resource_id=RESOURCE,
                cert_type=f"{status} {days}",
                valid_until=(today + timedelta(days=days)).date().isoformat(),
                status=status,
                created_at=today + timedelta(minutes=2 * i + j),
            )


def expiring(*days: int) -> object:
    return lambda body: [row["cert_type"] for row in body] == [f"valid {day}" for day in days]


EMPTY = [Case(f"nothing on file: {path}", path, check=lambda body: body == []) for path in (EXPIRING, SKILLS)]

CASES = [
    *WRITTEN,
    Case("two months ahead, both ends in", EXPIRING, check=expiring(0, 1, 60)),
    Case("one day ahead", EXPIRING + "?days=1", check=expiring(0, 1)),
    Case("a year ahead", EXPIRING + "?days=365", check=expiring(0, 1, 60, 61, 365)),
    Case("skills by code", SKILLS, check=lambda body: [row["code"][0] for row in body] == list("01234")),
]

CERT, LINK, WINDOW = ROOT + "certifications/{cert}", ROOT + "links/{link}", WINDOWS + "{window}"
BOOKING, REQUEST = BOOKINGS + "{booking_shared}", REQUESTS + "{request_shared}"
OF_CRANE = BOOKINGS + "?resource_id={crane}"
READS = [
    UNITS,
    MINE,
    MINE + "/skills",
    MINE + "/rates/",
    TYPES,
    CERT,
    WINDOWS + "?resource_id={crane}",
    WINDOW,
    OF_CRANE,
    BOOKING,
    REQUEST,
    LINK,
]
CASES += [case for path in (UNITS, OF_CRANE, BOOKING) for case in standard_cases(path)]
for path in READS:
    CASES += [Case(f"read {path}", path), Case(f"no sign-in {path}", path, who=None, expect=401)]
    if path not in (BOOKING, REQUEST):
        CASES += role_cases(path, "resources.read")
CASES += [
    Case(f"unknown record {path}", ROOT + path, expect=404, by="python")
    for path in (
        "resources/{nowhere}",
        "resources/{nowhere}/rates/",
        "certifications/{nowhere}",
        "availability/{nowhere}",
        "assignments/{nowhere}",
        "requests/{nowhere}",
        "links/{nowhere}",
    )
]
CASES += [Case(f"nothing for {path}", ROOT + path) for path in ("resources/{nowhere}/skills",)]
CASES += [
    Case(f"units {query}", UNITS + query)
    for query in (
        "?type=equipment",
        "?type=",
        "?status=retired",
        "?project_id={shared}",
        "?project_id={shared}&type=crew&status=active",
        "?project_id={nowhere}",
        "?limit=2",
        "?limit=2&offset=2",
        "?offset=1000",
        "?limit=500",
    )
]
CASES += [
    Case(f"refused {path}", path, expect=422, by="python")
    for path in (
        UNITS + "?limit=0",
        UNITS + "?limit=501",
        UNITS + "?offset=-1",
        UNITS + "?project_id=x",
        BOOKINGS,
        WINDOWS,
        TYPES + "?limit=1001",
    )
]
CASES += [
    Case("types, a page", TYPES + "?limit=2&offset=1"),
    Case("windows from", WINDOWS + "?resource_id={crane}&start_at=2026-05-11T00:00:00Z"),
    Case("windows to", WINDOWS + "?resource_id={crane}&end_at=2026-05-10T08:00:00Z"),
    Case("windows between", WINDOWS + "?resource_id={crane}&start_at=2026-05-03T08:00:00Z&end_at=2026-05-09T00:00:00Z"),
    Case("windows, a day alone", WINDOWS + "?resource_id={crane}&start_at=2026-05-11", expect=0, by="python"),
    Case("windows of nobody", WINDOWS + "?resource_id={nowhere}"),
    Case("bookings by state", OF_CRANE + "&status=proposed"),
    Case("bookings by activity", OF_CRANE + "&activity_id={activity_shared}"),
    Case("bookings, a page", OF_CRANE + "&limit=3&offset=2"),
    Case("booking of a foreign project", BOOKINGS + "{booking_foreign}", who="stranger", expect=404),
    Case("request of a foreign project", REQUESTS + "{request_foreign}", who="stranger", expect=404),
    Case("who is on the bar", BY_ACTIVITY.format(activity="{activity_shared}") + "?project_id={shared}"),
    Case("bar, by state", BY_ACTIVITY.format(activity="{activity_shared}") + "?project_id={shared}&status=confirmed"),
    Case("bar of another project", BY_ACTIVITY.format(activity="{activity_own}") + "?project_id={shared}"),
    Case(
        "bar, foreign project",
        BY_ACTIVITY.format(activity="{activity_foreign}") + "?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case("grid rows only", BY_PROJECT + "?project_id={shared}&linked_to_activity=true"),
    Case("grid, a page", BY_PROJECT + "?project_id={shared}&limit=1&offset=1"),
    Case("requests by state", REQUESTS + "?project_id={shared}&status=cancelled"),
]
for path in (BY_PROJECT, REQUESTS):
    CASES += project_cases({"project": "shared", "path": path})
