"""People and machines: the generated rows and cases, and certificates around today."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.resources import CASES as WRITTEN
from generated.resources import ROWS
from kit import Case, World, put

TABLES = [
    "oe_resources_levelling_scenario",
    "oe_resources_assignment_curve",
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
    # Skills the written rows already have, so that the catalogue keeps its own.
    skill, other = (row["id"] for row in ROWS["oe_resources_skill"][:2])
    for i, (code, home) in enumerate((("R-CRANE", "shared"), ("R-POOL", None), ("R-AWAY", "foreign"))):
        unit = await world.add(
            "oe_resources_resource",
            code=code,
            name=f"Kran {i} Ü",
            resource_type="equipment" if i == 0 else "crew",
            status="active" if i < 2 else "retired",
            home_project_id=world.projects[home] if home else None,
            capacity_percent=None if i == 2 else 100,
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
            skill_id=skill if level == "expert" else other,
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


def levelled(world: World, **changes: Any) -> str:
    """What the levelling of a window gave, with rows of two projects and one of none."""

    def move(project: str | None, days: int) -> dict[str, Any]:
        day = {"old_start": "2026-05-01", "old_end": "2026-05-04", "new_start": "2026-05-08", "new_end": "2026-05-12"}
        return {
            "task_id": f"t{days}",
            "kind": "activity",
            "label": "Kran heben",
            "project_id": world.projects[project] if project else None,
            "project_name": project,
            "assignment_ids": ["a1"],
            **day,
            "delay_days": days,
            "note": "not in the answer",
        }

    load = {"name": "Kran", "code": "R-CRANE", "capacity_known": True, "peak_before": 150, "peak_after": 99.5}
    days = {"overload_days_before": 4, "overload_days_after": 0}
    bucket = {"start": "2026-05-01", "before": 150.0, "after": 12.5, "capacity": 100}
    found = {
        "base_hash": "ab" * 32,
        "params": {"start": "2026-05-01", "project_priority": [], "share": 0.5},
        "summary": {"tasks": 3, "moved_tasks": 2},
        "moves": [move("shared", 7), move("own", 3), move(None, 1)],
        "unresolved": [{"task_id": "u", "label": "Rest", "project_id": world.projects["own"], "reason": "no_capacity"}],
        "resources": [{"resource_id": world.objects["crane"], **load, **days, "buckets": [bucket]}],
        "affected_project_ids": [world.projects["shared"], world.projects["own"]],
        "projects": [{"id": world.projects[name], "name": name, "rank": 1} for name in ("shared", "own")],
        "findings": [{"rule_id": "r", "severity": "warning", "message": "Größe"}],
        "can_apply": True,
    }
    return json.dumps(found | changes)


async def planning(world: World) -> None:
    """Curves of some bookings, and levellings in every state."""
    for name, weights in (("shared", "[1, 2.5, 0]"), ("foreign", "[]")):
        await world.add(
            "oe_resources_assignment_curve",
            assignment_id=world.objects[f"booking_{name}"],
            curve_type="manual" if name == "shared" else "bell",
            manual_weights=weights,
        )

    async def scenario(key: str, status: str, params: str, result: str, changes: str = "{}") -> None:
        world.objects[key] = await world.add(
            "oe_resources_levelling_scenario",
            name=f"Abgleich {key}",
            status=status,
            params=params,
            base_hash="ab" * 32,
            result=result,
            changes=changes,
            created_by=world.people["ann"],
            applied_by=world.people["ben"] if status != "preview" else None,
            applied_at=at(6, micro=120) if status != "preview" else None,
        )

    def of(project: str) -> str:
        return json.dumps({"project_id": world.projects[project], "max_delay_days": 90})

    row = {"id": "x", "project_id": world.projects["shared"]}
    only = {"moves": [], "unresolved": [], "projects": [], "affected_project_ids": [world.projects["shared"]]}
    await scenario("applied", "applied", of("shared"), levelled(world), json.dumps({"activities": [row, row]}))
    await scenario("applied_mine", "applied", "{}", levelled(world, **only), json.dumps({"assignments": [row]}))
    await scenario("undone", "undone", "{}", levelled(world))
    window = json.dumps({"start": "2026-05-01", "end": "2026-05-31"})
    await scenario("previewed", "preview", window, levelled(world))
    await scenario("levelled_foreign", "applied", of("foreign"), levelled(world))
    await scenario("levelled_empty", "undone", "{}", "{}")
    for hour, share, state in ((0, 60, "confirmed"), (1, 30, "proposed"), (2, 20, "confirmed"), (3, 90, "cancelled")):
        await world.add(
            "oe_resources_assignment",
            resource_id=world.objects["pool"],
            project_id=world.projects["shared"],
            start_at=datetime(2031, 5, 1 + hour, tzinfo=UTC),
            end_at=datetime(2031, 5, 9 - hour, 0, 0, 0, 250, tzinfo=UTC),
            status=state,
            allocation_percent=share,
            priority=1,
            cost_rate=Decimal("1"),
            currency="EUR",
        )

    # Demand in units of its own, spread over eight weeks by every curve.
    curves = (
        ("front_load", "[]"),
        ("back_load", "[0, 0]"),
        ("bell", "[]"),
        ("bell", "[1, 3, -4]"),
        ("flat", "[0.1, 0.2, 0.3]"),
    )
    for i, (curve, weights) in enumerate(curves):
        year = 2033 if i < 4 else 2034
        booking = await world.add(
            "oe_resources_assignment",
            resource_id=world.objects["pool"],
            project_id=world.projects["own"] if i == 2 else world.projects["shared"] if i else None,
            start_at=datetime(year, 3, 1 + i, 6, tzinfo=UTC),
            end_at=datetime(year, 4, 25 + i, 18, 30, 0, 250, tzinfo=UTC),
            status="confirmed",
            allocation_percent=100,
            units=Decimal("0") if i == 1 else Decimal("1.5") * (i + 1),
            unit_kind="equipment" if i else "labor",
            priority=1,
            cost_rate=Decimal("33.3333"),
            currency="EUR",
        )
        await world.add(
            "oe_resources_assignment_curve", assignment_id=booking, curve_type=curve, manual_weights=weights
        )


async def seed(world: World) -> None:
    await put(world, ROWS)
    await bookings(world)
    await planning(world)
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

#: Otherwise `certifications/expiring` would stand for a certificate.
HISTOGRAM = ROOT + "resources/{resource_id}/histogram"
SCENARIOS, BOARD = ROOT + "portfolio/leveling/scenarios/", ROOT + "board/conflicts"
BASE = {
    ROOT + "certifications/{cert_id}": ROOT + "certifications/{cert}",
    HISTOGRAM: MINE + "/histogram?start=2026-05-01T00:00:00Z&end=2026-06-01T00:00:00Z",
    BOOKINGS + "{assignment_id}/curve": BOOKINGS + "{booking_shared}/curve",
    SCENARIOS + "{scenario_id}": SCENARIOS + "{applied}",
}
MAY, SPRING = "?start=2026-05-01T00:00:00Z&end=2026-06-01T00:00:00Z", "?start=2031-05-01T00:00:00Z&end="
QUERY = {BOARD: MAY}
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
for path in READS:
    CASES += [Case(f"read {path}", path), Case(f"no sign-in {path}", path, who=None, expect=401)]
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
CASES += [
    Case("curve", BOOKINGS + "{booking_shared}/curve", check=lambda body: body["manual_weights"] == [1.0, 2.5, 0.0]),
    Case("curve, none", BOOKINGS + "{booking_own}/curve", who="lead", expect=404, by="python"),
    Case("curve of a foreign project", BOOKINGS + "{booking_foreign}/curve", who="stranger", expect=404),
    Case("curve of a foreign project, administrator", BOOKINGS + "{booking_foreign}/curve", who="admin"),
    Case("curve of no booking", BOOKINGS + "{nowhere}/curve", expect=404, by="python"),
    Case("overbooked in May", BOARD + MAY, check=lambda body: len(body) == 1 and len(body[0]["conflicts"]) > 5),
    Case(
        "three that only clash together",
        BOARD + SPRING + "2031-06-01T00:00:00Z",
        check=lambda body: [c["total_allocation_percent"] for c in body[0]["conflicts"]] == [110, 110, 110],
    ),
    Case("a window the third does not reach", BOARD + SPRING + "2031-05-03T00:00:00Z", check=lambda body: body == []),
    Case("a quiet year", BOARD + "?start=2040-01-01T00:00:00Z&end=2041-01-01T00:00:00Z", check=lambda b: b == []),
    Case("a window without an end", BOARD + "?start=2031-05-01T00:00:00Z", expect=422, by="python"),
    Case("a window that ends first", BOARD + SPRING + "2031-04-01T00:00:00Z", expect=400, by="python"),
    Case("a window of days", BOARD + "?start=2031-05-01&end=2031-05-02", expect=0, by="python"),
    Case(
        "a levelling, without the rows of a project that is not mine",
        SCENARIOS + "{applied}",
        check=lambda body: (
            [m["delay_days"] for m in body["preview"]["moves"]] == [7, 1]
            and body["preview"]["unresolved"] == []
            and len(body["preview"]["projects"]) == 1
            and not body["can_apply"]
            and body["changed_rows"] == 2
        ),
    ),
    Case(
        "a levelling, administrator",
        SCENARIOS + "{applied}",
        who="admin",
        check=lambda body: len(body["preview"]["moves"]) == 3 and body["can_apply"],
    ),
    Case(
        "a levelling I may undo",
        SCENARIOS + "{applied_mine}",
        who="manager",
        check=lambda body: body["can_apply"] and body["changed_rows"] == 1,
    ),
    Case("a levelling, a viewer", SCENARIOS + "{applied_mine}", who="viewer", check=lambda b: not b["can_apply"]),
    Case(
        "a levelling of everything, someone outside",
        SCENARIOS + "{applied_mine}",
        who="stranger",
        check=lambda body: body["preview"]["affected_project_ids"] == [] and not body["can_apply"],
    ),
    Case("a levelling taken back", SCENARIOS + "{undone}", check=lambda body: not body["can_apply"]),
    Case("a levelling not applied yet", SCENARIOS + "{previewed}", by="python"),
    Case("a levelling of a project, someone outside", SCENARIOS + "{applied}", who="stranger", expect=404, by="python"),
    Case("a levelling of a foreign project", SCENARIOS + "{levelled_foreign}", who="stranger", expect=404, by="python"),
    Case("a levelling without a result", SCENARIOS + "{levelled_empty}", expect=0, by="python"),
    Case("no such levelling", SCENARIOS + "{nowhere}", expect=404, by="python"),
]
LOAD, POOL = MINE + "/histogram", UNITS + "{pool}/histogram"
EIGHT_WEEKS = "?start=2033-03-01T00:00:00Z&end=2033-04-27T12:00:05Z"
CASES += [
    Case(
        "load of the crane, without the bookings of other projects",
        LOAD + MAY,
        check=lambda body: (
            [cell["label"] for cell in body["cells"]] == ["May 01", "May 08", "May 15", "May 22", "May 29"]
            and [cell["available"] for cell in body["cells"]] == [0.0, 100.0, 0.0, 100.0, 100.0]
            and body["cells"][0]["demand_cost"] != "0.00"
        ),
    ),
    Case("load of the crane, administrator", LOAD + MAY, who="admin"),
    Case("load of the crane, someone outside", LOAD + MAY, who="stranger", expect=0),
    Case("load by month", LOAD + MAY + "&bucket=month", check=lambda body: len(body["cells"]) == 2),
    Case("load at the rate for the client", LOAD + MAY + "&rate_type=billing&hours_per_day=7.5"),
    Case("load at a rate nobody set", LOAD + MAY + "&rate_type=overtime"),
    Case("load at a rate without a name", LOAD + MAY + "&rate_type="),
    Case("load before the first rate", LOAD + "?start=2025-12-01T00:00:00Z&end=2026-06-01T00:00:00Z"),
    Case("load of ten years, cut off", LOAD + "?start=2026-01-01T00:00:00Z&end=2036-01-01T00:00:00Z"),
    Case("load by every curve", POOL + EIGHT_WEEKS),
    Case(
        "load by every curve, administrator",
        POOL + EIGHT_WEEKS,
        who="admin",
        check=lambda body: max(len(cell["bookings"]) for cell in body["cells"]) == 3,
    ),
    Case("load by every curve, by month", POOL + EIGHT_WEEKS + "&bucket=month&hours_per_day=24"),
    Case("weights with a rounding", POOL + "?start=2034-03-01T00:00:00Z&end=2034-04-01T00:00:00Z", by="python"),
    Case("load of a second", POOL + "?start=2033-03-09T00:00:00Z&end=2033-03-09T00:00:01Z", by="python"),
    Case("no load", POOL + "?start=2040-03-01T00:00:00Z&end=2040-04-01T00:00:00Z"),
    Case("load of nobody", UNITS + "{nowhere}/histogram" + MAY, expect=404, by="python"),
    Case("load that ends first", LOAD + SPRING + "2031-04-01T00:00:00Z", expect=400, by="python"),
    *(
        Case(f"load, refused {query}", LOAD + MAY + query, expect=422, by="python")
        for query in ("&bucket=day", "&hours_per_day=0", "&hours_per_day=25", "&rate_type=" + "x" * 17)
    ),
    Case("load without an end", LOAD + "?start=2031-05-01T00:00:00Z", expect=422, by="python"),
]
