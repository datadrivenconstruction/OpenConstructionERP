"""People and machines: the generated rows and cases, and certificates around today."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.resources import CASES as WRITTEN
from generated.resources import ROWS
from kit import (
    Case,
    World,
    as_sent,
    put,
)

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
    "oe_contacts_contact",
    "oe_tasks_task",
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
    # The dispatcher board of 2029: hours left, a task, a linked contact. Nothing else looks that far.
    contact = await world.add(
        "oe_contacts_contact",
        contact_type="subcontractor",
        first_name="Kim",
        primary_phone=" +41 44 000 00 00 ",
        created_by=world.people["ann"],
        is_platform_user=False,
        is_active=True,
    )
    booked = await world.add(
        "oe_resources_resource", code="R-BOARD", name="Board", resource_type="crew", contact_id=contact
    )
    task = await world.fill(
        "oe_tasks_task",
        project_id=world.projects["own"],
        task_type="task",
        title="Heben",
        status="open",
        priority="normal",
        is_private=False,
        bim_element_ids="[]",
    )
    for i, (state, planned, remaining) in enumerate(
        (("in_progress", "3", None), ("in_progress", "3", "4"), ("completed", "7", None), ("completed", "0", "2"))
    ):
        await world.add(
            "oe_resources_assignment",
            resource_id=booked,
            project_id=world.projects["shared" if i < 3 else "foreign"],
            task_id=task if i < 2 else None,
            start_at=datetime(2029, 5, 1 + i, 8, tzinfo=UTC),
            end_at=datetime(2029, 5, 20, 8, tzinfo=UTC),
            status=state,
            planned_effort_h=Decimal(planned),
            remaining_effort_h=None if remaining is None else Decimal(remaining),
            actual_override_h=Decimal("1.25") if i == 1 else None,
        )
    crane = world.objects["crane"]
    for level in ("expert", "trainee"):
        await world.add(
            "oe_resources_resource_skill",
            resource_id=crane,
            skill_id=skill if level == "expert" else other,
            level=level,
            acquired_at="2025-01-31",
        )
    for n, (kind, rate, start, end) in enumerate(
        (
            ("cost", "0", date(2026, 1, 1), date(2026, 3, 31)),
            ("cost", "150.25", date(2026, 4, 1), None),
            ("billing", "0.0001", date(2026, 1, 1), None),
        )
    ):
        world.objects[f"rate_{n}"] = await world.add(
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
    await scenario("undoable", "applied", "{}", levelled(world, **only))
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


async def writables(world: World) -> None:
    """A resource with nothing on it and one with a booking in every state, far from the reads."""
    for code, key in (("R-SPARE", "spare"), ("R-WORKED", "worked")):
        world.objects[key] = await world.add(
            "oe_resources_resource",
            code=code,
            name=code,
            resource_type="person",
            status="active",
            default_cost_rate=Decimal("5"),
            metadata='{"keep": 1, "swap": {"a": 1}}',
        )
    states = (("confirmed", "shared"), ("in_progress", "shared"), ("completed", "shared"), ("cancelled", "shared"))
    for i, (state, project) in enumerate((*states, ("confirmed", "foreign"))):
        world.objects[state if project == "shared" else "confirmed_foreign"] = await world.add(
            "oe_resources_assignment",
            resource_id=world.objects["worked"],
            project_id=world.projects[project],
            start_at=datetime(2045, 3, 1 + i, 8, tzinfo=UTC),
            end_at=datetime(2045, 3, 20, 8, tzinfo=UTC),
            status=state,
            allocation_percent=10,
            units=Decimal("1.5"),
            notes="on site",
            priority=3,
            cost_rate=Decimal("1"),
            currency="EUR",
        )


async def seed(world: World) -> None:
    await put(world, ROWS)
    await bookings(world)
    await planning(world)
    await writables(world)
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
    Case(
        "a levelling not applied yet, and the plan changed",
        SCENARIOS + "{previewed}",
        check=lambda body: body["stale"] and not body["can_apply"],
    ),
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

SKILL_IDS = [row["id"] for row in ROWS["oe_resources_skill"]]
UNIT, SPARE = UNITS + "{resource_id}", UNITS + "{spare}"
SKILL, FREE_SKILL = SKILLS + "{skill_id}", SKILLS + SKILL_IDS[3]
ATTACH = UNITS + "{resource_id}/skills"
DETACH = ATTACH + "/{skill_id}"
CERTS, ONE_CERT = ROOT + "certifications/", ROOT + "certifications/{cert_id}"
ONE_WINDOW = WINDOWS + "{window_id}"
LINKS, ONE_LINK = ROOT + "links/", ROOT + "links/{link_id}"
RATES, ONE_RATE = ROOT + "rates/", ROOT + "rates/{rate_id}"
ONE_BOOKING = BOOKINGS + "{assignment_id}"
COMPLETE, CANCEL = ONE_BOOKING + "/complete", ONE_BOOKING + "/cancel"
CURVE, UNITS_OF = ONE_BOOKING + "/curve", ONE_BOOKING + "/units"
ONE_REQUEST = REQUESTS + "{request_id}"
SCENARIO = SCENARIOS + "{scenario_id}"
CONFIRMED, PROPOSED = BOOKINGS + "{confirmed}", BOOKINGS + "{booking_shared}"

BASE |= {
    "PATCH " + UNIT: SPARE,
    "DELETE " + UNIT: SPARE,
    "PATCH " + SKILL: SKILLS + SKILL_IDS[2],
    "DELETE " + SKILL: FREE_SKILL,
    "POST " + ATTACH: SPARE + "/skills",
    "DELETE " + DETACH: MINE + "/skills/" + SKILL_IDS[0],
    "PATCH " + ONE_CERT: CERT,
    "DELETE " + ONE_CERT: CERT,
    "PATCH " + ONE_WINDOW: WINDOW,
    "DELETE " + ONE_WINDOW: WINDOW,
    "PATCH " + ONE_LINK: LINK,
    "DELETE " + ONE_LINK: LINK,
    "DELETE " + ONE_RATE: RATES + "{rate_0}",
    "DELETE " + ONE_BOOKING: PROPOSED,
    "POST " + COMPLETE: CONFIRMED + "/complete",
    "POST " + CANCEL: CONFIRMED + "/cancel?reason=rain",
    "PUT " + CURVE: PROPOSED + "/curve",
    "DELETE " + CURVE: PROPOSED + "/curve",
    "PATCH " + UNITS_OF: PROPOSED + "/units",
    "PATCH " + ONE_REQUEST: REQUEST,
    "DELETE " + ONE_REQUEST: REQUEST,
    "DELETE " + SCENARIO: SCENARIOS + "{levelled_empty}",
    "POST " + SCENARIO + "/undo": SCENARIOS + "{undoable}/undo",
}
NEW_WINDOW = {"resource_id": "{spare}", "start_at": "2045-06-01T08:00:00Z", "end_at": "2045-06-02T08:00:00Z"}
NEW_BOOKING = {**NEW_WINDOW, "project_id": "{shared}"}
BODY = {
    "POST " + UNITS: {"code": "R-NEW", "name": "New"},
    "PATCH " + UNIT: {"name": " Renamed "},
    "POST " + SKILLS: {"code": "S-NEW", "name": "New"},
    "PATCH " + SKILL: {"name": "Renamed"},
    "POST " + ATTACH: {"skill_id": SKILL_IDS[2]},
    "POST " + CERTS: {"resource_id": "{spare}", "cert_type": "crane"},
    "PATCH " + ONE_CERT: {"notes": "seen"},
    "POST " + WINDOWS: NEW_WINDOW,
    "PATCH " + ONE_WINDOW: {"note": "moved"},
    "POST " + LINKS: {"primary_resource_id": "{spare}", "secondary_resource_id": "{crane}"},
    "PATCH " + ONE_LINK: {"notes": "pair"},
    "POST " + RATES: {"resource_id": "{spare}", "effective_from": "2045-01-01"},
    "POST " + BOOKINGS: NEW_BOOKING,
    "PUT " + CURVE: {"curve_type": "bell"},
    "PATCH " + UNITS_OF: {"units": 2.5},
    "PATCH " + ONE_REQUEST: {"title": "Changed"},
}


def post(name: str, path: str, body: Any = None, expect: int = 201, **how: Any) -> Case:
    return Case(name, path, method="POST", expect=expect, body=body, **how)


def patch(name: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, method="PATCH", expect=expect, body=body, **how)


def delete(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    return Case(name, path, method="DELETE", expect=expect, **{"who": "manager", **how})


def put_(name: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, method="PUT", expect=expect, body=body, **how)


def row(kind: str, table: str) -> dict[str, int]:
    return {f"{kind} oe_resources_{table}": 1}


def has(**wanted: Any):  # noqa: ANN201
    return lambda body: all(body[name] == value for name, value in wanted.items())


NOWHERE = "{nowhere}"
CASES += [
    # Resources.
    post("a new resource", UNITS, {"code": "R-NEW", "name": "New"}, leaves=row("INSERT", "resource")),
    post(
        "a resource with all of it",
        UNITS,
        {
            "code": " R-ALL ",
            "name": "Kran Ö",
            "resource_type": "equipment",
            "home_project_id": "{shared}",
            "contact_id": None,
            "payroll_ref": "",
            "default_cost_rate": "12.34567",
            "currency": "EUR",
            "capacity_percent": 80,
            "status": "on_leave",
            "avatar_url": None,
            "notes": " n ",
            "metadata": {"z": [1.5, None], "a": "ü"},
        },
        check=has(code="R-ALL", default_cost_rate="12.3457", payroll_ref=None),
        leaves=row("INSERT", "resource"),
    ),
    post("a resource that is there", UNITS, {"code": "R-CRANE", "name": "x"}, 409, leaves={}),
    post("a resource twice", UNITS, {"code": "R-TWICE", "name": "x"}, again=409),
    post("a resource at once", UNITS, {"code": "R-ONCE", "name": "x"}, together=4, statuses=(201, 409)),
    post("a resource below zero", UNITS, {"code": "c", "name": "x", "default_cost_rate": -1}, 422, by="python"),
    patch(
        "rename a resource", SPARE, {"name": " Renamed "}, check=has(name="Renamed"), leaves=row("UPDATE", "resource")
    ),
    patch("the same code again", SPARE, {"code": "R-SPARE"}, leaves=row("UPDATE", "resource")),
    patch("merge the metadata", SPARE, {"metadata": {"swap": {"b": 2}, "new": None}}, leaves=row("UPDATE", "resource")),
    patch(
        "empty what may be empty",
        MINE,
        {"home_project_id": None, "capacity_percent": None, "payroll_ref": "", "default_cost_rate": "7.00005"},
        leaves=row("UPDATE", "resource"),
    ),
    patch("change nothing of a resource", SPARE, {}, leaves={}),
    patch("rename nobody", UNITS + NOWHERE, {"name": "x"}, 404, by="python", leaves={}),
    delete("delete a spare resource", SPARE, leaves=row("DELETE", "resource")),
    delete("delete a resource that worked", UNITS + "{worked}", 409, leaves={}),
    delete("delete nobody", UNITS + NOWHERE, 404, by="python", leaves={}),
    delete("delete a resource twice", SPARE, again=404),
    delete("delete a resource, an editor", SPARE, 403, who="ann", by="python", leaves={}),
    # Skills.
    post("a new skill", SKILLS, {"code": "S-NEW", "name": " Sägen "}, leaves=row("INSERT", "skill")),
    post("a skill twice", SKILLS, {"code": "S-2", "name": "x"}, again=409),
    post("a skill of no category", SKILLS, {"code": "c", "name": "x", "category": "x"}, 422, by="python"),
    patch("merge a skill", SKILLS + SKILL_IDS[2], {"metadata": {"k": 1}}, leaves=row("UPDATE", "skill")),
    patch("change an unknown skill", SKILLS + NOWHERE, {"name": "x"}, 404, leaves={}),
    delete("delete a skill", FREE_SKILL, leaves=row("DELETE", "skill")),
    delete("delete an unknown skill", SKILLS + NOWHERE, 404, leaves={}),
    post(
        "attach a skill",
        SPARE + "/skills",
        {"skill_id": SKILL_IDS[2], "level": "expert", "acquired_at": "2026-02-30", "notes": " as sent "},
        check=has(notes=" as sent "),
        leaves=row("INSERT", "resource_skill"),
    ),
    post("attach it again", MINE + "/skills", {"skill_id": SKILL_IDS[0]}, leaves=row("UPDATE", "resource_skill")),
    post("attach an unknown skill", SPARE + "/skills", {"skill_id": NOWHERE}, 404, leaves={}),
    post("attach to nobody", UNITS + NOWHERE + "/skills", {"skill_id": NOWHERE}, 404, by="python", leaves={}),
    delete("detach a skill", MINE + "/skills/" + SKILL_IDS[0], who="ann", leaves=row("DELETE", "resource_skill")),
    delete("detach what is not there", SPARE + "/skills/" + SKILL_IDS[0], who="ann", leaves={}),
    # Certifications.
    post(
        "a certificate that ran out",
        CERTS,
        {"resource_id": "{spare}", "cert_type": "crane", "valid_until": "2020-01-01", "issue_date": "2019-01-01"},
        check=has(status="expired"),
        leaves=row("INSERT", "certification"),
    ),
    post(
        "a certificate of a day that is none",
        CERTS,
        {"resource_id": "{spare}", "cert_type": "c", "valid_until": "2020-02-30", "status": "expired"},
        check=has(status="valid"),
    ),
    post("a certificate of nobody", CERTS, {"resource_id": NOWHERE, "cert_type": "c"}, 404, by="python", leaves={}),
    patch("revoke a certificate", CERT, {"status": "revoked"}, check=has(status="revoked")),
    patch("a certificate runs out", CERT, {"valid_until": "2020-01-01", "status": None}, check=has(status="expired")),
    patch("touch a certificate", CERT, {}, leaves=row("UPDATE", "certification")),
    patch("an unknown certificate", CERTS + NOWHERE, {}, 404, leaves={}),
    delete("delete a certificate", CERT, leaves=row("DELETE", "certification")),
    delete("delete an unknown certificate", CERTS + NOWHERE, 404, leaves={}),
    # Windows.
    post(
        "a window with an offset",
        WINDOWS,
        {**NEW_WINDOW, "start_at": "2045-06-01T08:00:00+02:00", "end_at": "2045-06-01T07:00:00Z", "note": " Urlaub "},
        check=has(start_at="2045-06-01T08:00:00+02:00", note="Urlaub"),
        leaves=row("INSERT", "availability_window"),
    ),
    post("a window that ends first", WINDOWS, {**NEW_WINDOW, "end_at": "2045-05-01T08:00:00Z"}, 400, leaves={}),
    post("a window of nobody", WINDOWS, {**NEW_WINDOW, "resource_id": NOWHERE}, 404, by="python", leaves={}),
    patch(
        "move a window",
        WINDOW,
        {"start_at": "2045-06-03T08:00:00+02:00", "recurrence_rule": None},
        leaves=row("UPDATE", "availability_window"),
    ),
    patch("an unknown window", WINDOWS + NOWHERE, {}, 404, leaves={}),
    delete("delete a window", WINDOW, leaves=row("DELETE", "availability_window")),
    delete("delete an unknown window", WINDOWS + NOWHERE, 404, leaves={}),
    # Links.
    post(
        "a new link",
        LINKS,
        {"primary_resource_id": "{spare}", "secondary_resource_id": "{crane}", "link_type": "operator"},
        leaves=row("INSERT", "resource_link"),
    ),
    post("a link to itself", LINKS, {"primary_resource_id": "{spare}", "secondary_resource_id": "{spare}"}, 400),
    post(
        "a link to nobody",
        LINKS,
        {"primary_resource_id": "{spare}", "secondary_resource_id": NOWHERE},
        404,
        by="python",
    ),
    patch("change a link", LINK, {"link_type": "crew_member"}, leaves=row("UPDATE", "resource_link")),
    patch("an unknown link", LINKS + NOWHERE, {}, 404, leaves={}),
    delete("delete a link", LINK, leaves=row("DELETE", "resource_link")),
    delete("delete an unknown link", LINKS + NOWHERE, 404, leaves={}),
    # Rates.
    post(
        "a new rate",
        RATES,
        {"resource_id": "{spare}", "rate": "5.50", "effective_from": "2045-01-01", "effective_to": "2045-02-01"},
        check=has(rate="5.50"),
        leaves=row("INSERT", "rate"),
    ),
    post(
        "a rate that ends first",
        RATES,
        {"resource_id": "{spare}", "effective_from": "2045-01-01", "effective_to": "2045-01-01"},
        400,
        leaves={},
    ),
    post("a rate of nobody", RATES, {"resource_id": NOWHERE, "effective_from": "2045-01-01"}, 404, by="python"),
    post(
        "a rate with a word too many",
        RATES,
        {"resource_id": "{spare}", "effective_from": "2045-01-01", "x": 1},
        422,
        by="python",
    ),
    delete("delete a rate", RATES + "{rate_0}", leaves=row("DELETE", "rate")),
    delete("delete an unknown rate", RATES + NOWHERE, 404, leaves={}),
    # Bookings.
    post("a new booking", BOOKINGS, NEW_BOOKING, leaves=row("INSERT", "assignment")),
    post(
        "a booking with all of it",
        BOOKINGS,
        {
            **NEW_BOOKING,
            "activity_id": "{activity_shared}",
            "work_order_id": "WO-9",
            "allocation_percent": 40,
            "planned_effort_h": "7.5555",
            "cost_rate": 12.5,
            "currency": "EUR",
            "notes": " Kran ",
            "metadata": {"a": 1},
        },
        leaves=row("INSERT", "assignment"),
    ),
    post("a confirmed booking", BOOKINGS, {**NEW_BOOKING, "status": "confirmed"}, who="manager"),
    post("confirmed, an editor", BOOKINGS, {**NEW_BOOKING, "status": "confirmed"}, 403, by="python", leaves={}),
    post("a booking of a foreign project", BOOKINGS, NEW_BOOKING, 404, who="stranger", leaves={}),
    post("a booking of no project", BOOKINGS, {**NEW_WINDOW, "resource_id": "{spare}"}),
    post("a booking that ends first", BOOKINGS, {**NEW_BOOKING, "end_at": "2045-05-01T08:00:00Z"}, 400, leaves={}),
    post("a booking of nobody", BOOKINGS, {**NEW_BOOKING, "resource_id": NOWHERE}, 404, by="python", leaves={}),
    delete("delete a booking", PROPOSED, leaves={**row("DELETE", "assignment"), **row("DELETE", "assignment_curve")}),
    delete("delete work in progress", BOOKINGS + "{in_progress}", 409, leaves={}),
    delete("delete work done", BOOKINGS + "{completed}", 409, leaves={}),
    delete("delete a foreign booking", BOOKINGS + "{confirmed_foreign}", 404, who="stranger", leaves={}),
    delete("delete an unknown booking", BOOKINGS + NOWHERE, 404, leaves={}),
    post("complete", CONFIRMED + "/complete", expect=200, leaves=row("UPDATE", "assignment")),
    post("complete earlier", CONFIRMED + "/complete?actual_end=2045-03-10T12:00:00Z", expect=200),
    post("complete before it began", CONFIRMED + "/complete?actual_end=2045-01-01T00:00:00Z", expect=400, leaves={}),
    post("complete a proposal", PROPOSED + "/complete", expect=409, leaves={}),
    post("complete twice", CONFIRMED + "/complete", expect=200, again=409),
    post("complete a foreign booking", BOOKINGS + "{confirmed_foreign}/complete", None, 404, who="stranger"),
    post("cancel with a reason", CONFIRMED + "/cancel?reason=Regen%20", expect=200, leaves=row("UPDATE", "assignment")),
    post("cancel without", PROPOSED + "/cancel", expect=200),
    post("cancel what is cancelled", BOOKINGS + "{cancelled}/cancel?reason=x", expect=200, leaves={}),
    post("cancel work done", BOOKINGS + "{completed}/cancel", expect=409, leaves={}),
    post("cancel a foreign booking", BOOKINGS + "{confirmed_foreign}/cancel", None, 404, who="stranger", leaves={}),
    # Curves and units.
    put_("a first curve", BOOKINGS + "{booking_own}/curve", {"manual_weights": [1, 2.5]}, who="lead"),
    put_("another curve", PROPOSED + "/curve", {"curve_type": "bell"}, leaves=row("UPDATE", "assignment_curve")),
    put_("a curve of a kind that is none", PROPOSED + "/curve", {"curve_type": "manual"}, 422, by="python", leaves={}),
    put_("a curve of a foreign booking", BOOKINGS + "{booking_foreign}/curve", {}, 404, who="stranger", leaves={}),
    put_("a curve of no booking", BOOKINGS + NOWHERE + "/curve", {}, 404, leaves={}),
    delete("delete a curve", PROPOSED + "/curve", who="ann", leaves=row("DELETE", "assignment_curve")),
    delete("delete no curve", CONFIRMED + "/curve", who="ann", leaves={}),
    delete("delete a foreign curve", BOOKINGS + "{booking_foreign}/curve", 404, who="stranger", leaves={}),
    patch(
        "set units", PROPOSED + "/units", {"units": 2.5, "unit_kind": "material"}, leaves=row("UPDATE", "assignment")
    ),
    patch("take units away", CONFIRMED + "/units", {"units": None}, leaves=row("UPDATE", "assignment")),
    patch("the same units", CONFIRMED + "/units", {"units": 1.5, "unit_kind": None}, leaves={}),
    patch("no units sent", CONFIRMED + "/units", {}, check=has(units=1.5), leaves={}),
    patch("units of a foreign booking", BOOKINGS + "{booking_foreign}/units", {}, 404, who="stranger", leaves={}),
    patch("units below zero", CONFIRMED + "/units", {"units": -1}, 422, by="python", leaves={}),
    # Requests.
    patch(
        "change a request",
        REQUEST,
        {"title": " Neu ", "required_skills": [], "quantity": 3, "start_at": "2045-01-01T00:00:00+01:00"},
        check=has(title="Neu", required_skills=[]),
        leaves=row("UPDATE", "resource_request"),
    ),
    patch("change nothing of a request", REQUEST, {}, leaves={}),
    patch("a foreign request", REQUESTS + "{request_foreign}", {}, 404, who="stranger", leaves={}),
    patch("an unknown request", REQUESTS + NOWHERE, {}, 404, leaves={}),
    delete("delete a request", REQUEST, leaves=row("DELETE", "resource_request")),
    delete("delete a foreign request", REQUESTS + "{request_foreign}", 404, who="stranger", leaves={}),
    delete("delete an unknown request", REQUESTS + NOWHERE, 404, leaves={}),
    # Levellings.
    delete(
        "delete an empty levelling",
        SCENARIOS + "{levelled_empty}",
        who="ann",
        leaves=row("DELETE", "levelling_scenario"),
    ),
    delete("delete a preview, administrator", SCENARIOS + "{previewed}", who="admin"),
    delete("delete a preview that moves others", SCENARIOS + "{previewed}", 403, who="ann", by="python", leaves={}),
    delete("delete an applied levelling", SCENARIOS + "{applied_mine}", 409, by="python", leaves={}),
    delete("delete a foreign levelling", SCENARIOS + "{levelled_foreign}", 404, who="stranger", by="python", leaves={}),
    delete("delete an unknown levelling", SCENARIOS + NOWHERE, 404, by="python", leaves={}),
]

# ── Figures worked out of the bookings ───────────────────────────────────────

_PORTFOLIO = ROOT + "portfolio/"
_SUGGEST = BOOKINGS + "effort-suggestion?resource_id={crane}"
CASES += [
    Case("actual hours", BOOKING + "/actual-hours"),
    Case("actual hours of a foreign booking", BOOKINGS + "{booking_foreign}/actual-hours", who="stranger", expect=404),
    Case("suggested effort", _SUGGEST),
    Case("suggested effort for a month", _SUGGEST + "&days=30"),
    Case("suggested effort without a resource", BOOKINGS + "effort-suggestion", expect=422, by="python"),
    Case("feed", _PORTFOLIO + "feed/assignments"),
    Case("feed since a moment", _PORTFOLIO + "feed/assignments?updated_since=2030-01-01T00%3A00%3A00Z"),
    Case("feed with a bad cursor", _PORTFOLIO + "feed/assignments?cursor=x", expect=422, by="python"),
    Case("labour budget", _PORTFOLIO + "labour-budget"),
    Case("labour budget of a project", _PORTFOLIO + "labour-budget?project_id={shared}"),
    Case("labour budget of a foreign one", _PORTFOLIO + "labour-budget?project_id={foreign}", expect=404),
    Case("levelling scenarios", _PORTFOLIO + "leveling/scenarios"),
    Case("levelling scenarios, a page", _PORTFOLIO + "leveling/scenarios?limit=1&offset=1"),
    Case("dashboard", MINE + "/dashboard"),
]
#: The period of the dashboard ends at the moment of the answer.
MOMENTS = {MINE + "/dashboard": ("period_end", "period_start")}


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a new resource", "metadata"),
    as_sent(CASES, "a new skill", "metadata"),
    as_sent(CASES, "a certificate that ran out", "metadata"),
    as_sent(CASES, "a new link", "metadata"),
]

DISPATCH = ROOT + "board/"
BOARD_MAY, BOARD_2029 = DISPATCH + MAY, DISPATCH + "?start=2029-05-01T00:00:00Z&end=2029-06-01T00:00:00Z"
CASES += [
    Case("board", BOARD_MAY),
    Case("board of figures", BOARD_2029),
    Case("board of figures, administrator", BOARD_2029, who="admin"),
    Case("board of figures, a stranger", BOARD_2029, who="stranger"),
    Case("board of one project", BOARD_2029 + "&project_id={shared}"),
    Case("board of a foreign project", BOARD_MAY + "&project_id={foreign}", who="stranger", expect=404),
    Case("board of no project", BOARD_MAY + "&project_id={nowhere}", expect=404),
    Case("board, an empty window", DISPATCH + "?start=2040-01-01T00:00:00Z&end=2040-02-01T00:00:00Z"),
    Case(
        "board, ends first", DISPATCH + "?start=2026-06-01T00:00:00Z&end=2026-05-01T00:00:00Z", expect=400, by="python"
    ),
    Case("board, no end", DISPATCH + "?start=2026-05-01T00:00:00Z", expect=422, by="python"),
    Case("no sign-in board", BOARD_MAY, who=None, expect=401),
]

# ── A levelling taken back ───────────────────────────────────────────────────


def applied(drifted: bool = False) -> Any:
    """The levelling of my own window moved one activity and one booking of the shared project."""

    async def make(world: World) -> None:
        shared = world.projects["shared"]
        booking = await world.add(
            "oe_resources_assignment",
            resource_id=world.objects["pool"],
            project_id=shared,
            start_at=datetime(2040, 5, 8, tzinfo=UTC),
            end_at=datetime(2040, 5, 12, 0, 0, 0, 250, tzinfo=UTC),
            status="confirmed",
            allocation_percent=50,
            priority=1,
        )
        activity = {
            "id": world.objects["activity_shared"],
            "project_id": shared,
            "old_start": "2026-04-01",
            "old_end": "2026-04-30",
            "new_start": "2026-05-01",
            "new_end": "2026-05-29" if drifted else "2026-05-30",
        }
        moved = {
            "id": booking,
            "project_id": shared,
            "old_start": "2040-05-01T00:00:00+00:00",
            "old_end": "2040-05-05T00:00:00+00:00",
            "new_start": "2040-05-08T00:00:00+00:00",
            "new_end": "2040-05-12T00:00:00.000250+00:00",
        }
        await world.db.execute(
            "UPDATE oe_resources_levelling_scenario SET changes = $1::text::json WHERE id = $2",
            json.dumps({"activities": [activity], "assignments": [moved]}),
            world.objects["applied_mine"],
        )

    return make


def take_back(label: str, record: str = "{applied_mine}", expect: int = 200, **how: Any) -> Case:
    path = SCENARIOS + record + "/undo"
    return Case(f"undo a levelling, {label}", path, method="POST", expect=expect, **how)


UNDONE = {
    "UPDATE oe_schedule_activity": 1,
    "UPDATE oe_resources_assignment": 1,
    "UPDATE oe_resources_levelling_scenario": 1,
}

CASES += [
    take_back("administrator", who="admin", before=applied(), leaves=UNDONE),
    take_back("of my own", who="ann", before=applied(), leaves=UNDONE),
    take_back("a date edited since", expect=409, who="admin", before=applied(drifted=True), by="python", leaves={}),
    take_back("never applied", "{previewed}", 409, who="admin", by="python", leaves={}),
    take_back("already taken back", "{undone}", 409, who="admin", by="python", leaves={}),
    take_back("a foreign one", "{levelled_foreign}", 404, who="stranger", by="python", leaves={}),
    take_back("unknown", "{nowhere}", 404, who="admin", by="python", leaves={}),
    take_back("a viewer", expect=403, who="viewer", leaves={}),
]

# ── Labour by trade, and levellings that are made and applied ────────────────

_PLANS = "1e7e1000-0000-4000-8000-0000000000{:02}"
PLANNED = {
    name: _PLANS.format(at)
    for at, name in enumerate(
        ("schedule", "first", "next", "late", "circle", "back", "begun", "apart", "crew", "small", "hoist", "person")
        + ("member", "file", "leave", "plan", "position", "vague", "alone", "of_first", "too_much", "elsewhere")
        + ("fixed", "of_apart", "steady", "window", "ready", "odd", "contact", "island")
    )
}


def fingerprint() -> str:
    """The hash of what `ready` was made from: one booking that stays and one activity with its own."""
    first, last = "2044-05-02", "2044-05-04"

    def load(booking: str, percent: float) -> list[Any]:
        return [PLANNED[booking], PLANNED["hoist"], first, last, percent]

    plan = {
        "params": {"start": first, "end": "2044-05-20", "project_id": None, "max_delay_days": 30},
        "tasks": [
            [f"act:{PLANNED['apart']}", first, last, 3, None, True, [load("of_apart", 60.0)]],
            [f"asg:{PLANNED['steady']}", first, last, 1, None, True, [load("steady", 80.0)]],
        ],
        "links": [],
        "calendars": {PLANNED["hoist"]: [100, None, [], []]},
    }
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


async def arrive(world: World) -> None:
    """Activities, people and posts of my project, in tables of other modules, and what is booked on them."""
    mine = {"project_id": world.projects["mine"]}
    # Bookings of a project that is over do not move, and the seed of another module ends this one.
    await world.db.execute("UPDATE oe_projects_project SET status = 'active' WHERE id = $1", *mine.values())
    contact = await world.add(
        "oe_contacts_contact",
        id=PLANNED["contact"],
        contact_type="employee",
        first_name="Ida",
        created_by=world.people["ann"],
        is_platform_user=False,
        is_active=True,
    )
    for name, kind, capacity, more in (
        ("crew", "crew", 100, {"metadata": '{"country_code": "DE", "trade": "Carpentry", "crew_size": 3}'}),
        ("small", "crew", 50, {"contact_id": contact}),
        ("hoist", "equipment", 100, {}),
        ("person", "person", 80, {"metadata": '{"trade": "Carpentry"}', "contact_id": contact}),
        ("vague", "subcontractor", None, {"metadata": "{}"}),
    ):
        await world.add(
            "oe_resources_resource",
            **{"metadata": "{}", "id": PLANNED[name], "code": f"R-P-{name}", "name": f"Plan {name}"} | more,
            resource_type=kind,
            status="active",
            capacity_percent=capacity,
        )
    await world.fill("oe_schedule_schedule", id=PLANNED["schedule"], name="Plan", status="draft", **mine)
    # A preview reads the whole schedule of a booked activity, and the saved one must see two tasks only.
    await world.fill("oe_schedule_schedule", id=PLANNED["island"], name="Apart", status="draft", **mine)
    labour = [
        {"type": "labor", "trade": "Carpentry", "hours": 160},
        {"type": "crew", "allocation_pct": 50},
        {"type": "material", "hours": 9},
    ]
    for name, start, end, more in (
        ("first", "2042-05-05", "2042-05-06", {"resources": json.dumps(labour), "progress_pct": "0"}),
        ("next", "2042-05-07", "2042-05-08T00:00:00", {"activity_code": "A-2"}),
        ("late", "2042-06-20", "2042-06-25", {"total_float": 4}),
        ("circle", "2042-05-12", "2042-05-13", {}),
        ("back", "2042-05-12", "2042-05-13", {}),
        ("begun", "2042-05-12", "2042-05-16", {"progress_pct": "40", "resources": json.dumps(labour)}),
        ("apart", "2044-05-02", "2044-05-04T17:00:00", {}),
    ):
        await world.fill(
            "oe_schedule_activity",
            **{
                "id": PLANNED[name],
                "schedule_id": PLANNED["island" if name == "apart" else "schedule"],
                "name": f"Work {name}",
                "progress_pct": "0",
            }
            | {"start_date": start, "end_date": end, "status": "not_started", "activity_type": "task"}
            | {"dependencies": "[]", "resources": "[]", "boq_position_ids": "[]"}
            | more,
        )
    for before, after, kind, lag in (
        ("first", "next", "FS", 0),
        ("circle", "back", "FS", 0),
        ("back", "circle", "SS", 1),
    ):
        await world.fill(
            "oe_schedule_relationship",
            schedule_id=PLANNED["schedule"],
            predecessor_id=PLANNED[before],
            successor_id=PLANNED[after],
            relationship_type=kind,
            lag_days=lag,
        )
    for name, resource, project, activity, start, end, percent, priority, status in (
        ("alone", "crew", "mine", None, (2042, 5, 5, 6), (2042, 5, 7), 80, 1, "confirmed"),
        ("of_first", "crew", "mine", "first", (2042, 5, 5, 7), (2042, 5, 6, 17), 50, 3, "confirmed"),
        ("too_much", "small", "mine", None, (2042, 5, 6, 7), (2042, 5, 7), 75, 2, "proposed"),
        ("elsewhere", "crew", "own", None, (2042, 5, 19, 7), (2042, 5, 21), 60, 3, "confirmed"),
        ("fixed", "crew", "mine", None, (2042, 5, 20, 7), (2042, 5, 22), 70, 3, "in_progress"),
        ("of_apart", "hoist", "mine", "apart", (2044, 5, 2, 8), (2044, 5, 4, 17), 60, 3, "confirmed"),
        ("steady", "hoist", "mine", None, (2044, 5, 2, 6), (2044, 5, 4, 18), 80, 1, "confirmed"),
    ):
        await world.add(
            "oe_resources_assignment",
            id=PLANNED[name],
            resource_id=PLANNED[resource],
            project_id=world.projects[project],
            activity_id=PLANNED[activity] if activity else None,
            start_at=datetime(*start, tzinfo=UTC),
            end_at=datetime(*end, tzinfo=UTC),
            allocation_percent=percent,
            priority=priority,
            status=status,
        )
    await world.add(
        "oe_resources_availability_window",
        id=PLANNED["window"],
        resource_id=PLANNED["crew"],
        window_type="holiday",
        start_at=datetime(2042, 5, 9, tzinfo=UTC),
        end_at=datetime(2042, 5, 10, tzinfo=UTC),
        recurrence_rule="FREQ=WEEKLY;INTERVAL=2",
    )
    await world.fill("oe_teams_roster_member", id=PLANNED["member"], display_name="Ida", contact_id=contact, **mine)
    await world.fill(
        "oe_staffing_file", id=PLANNED["file"], roster_member_id=PLANNED["member"], status="active", **mine
    )
    await world.fill(
        "oe_staffing_leave",
        id=PLANNED["leave"],
        personnel_file_id=PLANNED["file"],
        leave_type="annual",
        from_date=date(2042, 5, 12),
        to_date=date(2042, 5, 14),
        status="approved",
        **mine,
    )
    # A project has one plan, and the cases of staffing may have seeded it.
    plan = await world.db.fetchval("SELECT id FROM oe_staffing_plan WHERE project_id = $1", mine["project_id"])
    if plan is None:
        plan = await world.fill("oe_staffing_plan", id=PLANNED["plan"], status="draft", catalogue_version=1, **mine)
    await world.fill(
        "oe_staffing_position",
        id=PLANNED["position"],
        plan_id=plan,
        role_code="Rigger",
        title="Night shift",
        fte=Decimal("0.5"),
        headcount=3,
        entry_date=date(2042, 5, 7),
        exit_date=date(2042, 5, 21),
        status="open",
        **mine,
    )
    window = {"start": "2044-05-02", "end": "2044-05-20", "project_id": None, "max_delay_days": 30}
    only = {"moves": [], "unresolved": [], "projects": [], "affected_project_ids": [world.projects["mine"]]}
    for name, hash_ in (("ready", fingerprint()), ("odd", "cd" * 32)):
        await world.add(
            "oe_resources_levelling_scenario",
            id=PLANNED[name],
            name=f"Abgleich {name}",
            status="preview",
            params=json.dumps(window),
            base_hash=hash_,
            result=levelled(world, **only),
            changes="{}",
            created_by=world.people["ann"],
        )


async def leave(world: World) -> None:
    for table in (
        "oe_staffing_position",
        "oe_staffing_plan",
        "oe_staffing_leave",
        "oe_staffing_file",
        "oe_teams_roster_member",
        "oe_schedule_activity",
        "oe_schedule_schedule",
        "oe_resources_levelling_scenario",
        "oe_resources_availability_window",
        "oe_resources_assignment",
        "oe_resources_resource",
        "oe_contacts_contact",
    ):
        if table == "oe_schedule_activity":
            await world.db.execute("DELETE FROM oe_schedule_relationship WHERE schedule_id = $1", PLANNED["schedule"])
        await world.db.execute(f"DELETE FROM {table} WHERE id = ANY($1)", list(PLANNED.values()))


WORKFORCE, PREVIEW = _PORTFOLIO + "workforce-demand", _PORTFOLIO + "leveling/preview"
NEW_SCENARIO, APPLY = SCENARIOS.rstrip("/"), SCENARIO + "/apply"
WEEKS = "?start=2042-05-07&weeks=4"
SPAN = {"start": "2042-05-05", "end": "2042-05-31"}
QUERY |= {WORKFORCE: WEEKS}
#: Python reads the activities of a finding in no order.
UNORDERED = {"GET " + WORKFORCE}
BASE |= {"POST " + APPLY: SCENARIOS + PLANNED["ready"] + "/apply"}
BODY |= {"POST " + PREVIEW: SPAN, "POST " + NEW_SCENARIO: {"name": "May", **SPAN}}


def trade(body: Any, name: str) -> dict[str, Any]:
    return next(row for row in body["trades"] if row["trade"] == name)


def behind(body: Any) -> list[dict[str, Any]]:
    return [one for row in body["trades"] for cell in row["cells"] for one in cell["contributors"]]


CASES += [
    Case(
        "labour by trade, of my projects",
        WORKFORCE + WEEKS,
        unordered=True,
        check=lambda body: (
            [week["start"] for week in body["weeks"]] == ["2042-05-05", "2042-05-12", "2042-05-19", "2042-05-26"]
            and float(trade(body, "carpentry")["peak_demand_fte"]) >= 4
            and trade(body, "rigger")["label"] == "Rigger"
            and trade(body, "")["unassigned"]
            and {row["element_ref"] for row in body["findings"]} >= {PLANNED["first"], PLANNED["begun"]}
            and body["capacity_unknown"] >= 1
        ),
    ),
    Case(
        "labour by trade, someone outside",
        WORKFORCE + WEEKS,
        who="stranger",
        unordered=True,
        check=lambda body: (
            any(one.get("masked") and one["name"] == "" for one in behind(body))
            and PLANNED["first"] not in {row["element_ref"] for row in body["findings"]}
        ),
    ),
    Case("labour by trade, administrator", WORKFORCE + WEEKS, who="admin", unordered=True),
    Case("labour by trade, a viewer", WORKFORCE + WEEKS, who="viewer", unordered=True),
    Case("labour by trade, twelve weeks", WORKFORCE + "?start=2042-04-30", check=lambda body: len(body["weeks"]) == 12),
    Case("labour by trade in German", WORKFORCE + WEEKS, headers={"Accept-Language": "de"}, unordered=True),
    Case("labour by trade, no start", WORKFORCE, expect=422, by="python"),
    *(
        Case(f"labour by trade, {query}", WORKFORCE + query, expect=422, by="python")
        for query in ("?start=x", "?start=2042-05-07&weeks=0", "?start=2042-05-07&weeks=53")
    ),
    Case("no sign-in labour by trade", WORKFORCE + WEEKS, who=None, expect=401),
]


def reasons(body: Any) -> dict[str, str]:
    return {row["task_id"]: row["reason"] for row in body["unresolved"]}


def moved(body: Any) -> set[str]:
    return {row["task_id"] for row in body["moves"]}


CASES += [
    post(
        "level every project",
        PREVIEW,
        SPAN,
        200,
        who="admin",
        leaves={},
        check=lambda body: (
            {f"act:{PLANNED['first']}", f"act:{PLANNED['next']}"} <= moved(body)
            and reasons(body)[f"asg:{PLANNED['too_much']}"] == "exceeds_capacity"
            and reasons(body)[f"act:{PLANNED['circle']}"] == "cycle"
            and len(body["findings"]) >= 2
            and body["can_apply"]
        ),
    ),
    post("level every project, mine alone are named", PREVIEW, SPAN, 200, leaves={}),
    post(
        "level, someone outside",
        PREVIEW,
        SPAN,
        200,
        who="stranger",
        leaves={},
        check=lambda body: f"act:{PLANNED['first']}" not in moved(body) and not body["can_apply"],
    ),
    post("level, a viewer", PREVIEW, SPAN, 200, who="viewer", leaves={}, check=lambda body: not body["can_apply"]),
    post(
        "level one project",
        PREVIEW,
        {**SPAN, "project_id": "{mine}", "max_delay_days": 20},
        200,
        leaves={},
        check=lambda body: f"act:{PLANNED['first']}" in moved(body) and body["can_apply"],
    ),
    post(
        "level, one project first",
        PREVIEW,
        {**SPAN, "project_priority": ["{own}", "{mine}"]},
        200,
        who="admin",
        leaves={},
        check=lambda body: [one["rank"] for one in body["projects"]][:2] == [0, 1],
    ),
    post(
        "level with a day to spare",
        PREVIEW,
        {**SPAN, "max_delay_days": 1},
        200,
        who="admin",
        leaves={},
        check=lambda body: f"act:{PLANNED['first']}" not in moved(body),
    ),
    post(
        "level a quiet year",
        PREVIEW,
        {"start": "2043-05-04", "end": "2043-05-31", "max_delay_days": 5},
        200,
        leaves={},
        check=lambda body: body["moves"] == [] and body["resources"] == [],
    ),
    post("level a foreign project", PREVIEW, {**SPAN, "project_id": "{foreign}"}, 404, who="stranger", leaves={}),
    post("level, ends first", PREVIEW, {"start": "2042-05-05", "end": "2042-05-01"}, 422, by="python", leaves={}),
    post("level, no end", PREVIEW, {"start": "2042-05-05"}, 422, by="python", leaves={}),
    post("level, no day to spare", PREVIEW, {**SPAN, "max_delay_days": 0}, 422, by="python", leaves={}),
    post("no sign-in level", PREVIEW, SPAN, 401, who=None, leaves={}),
]

MADE = {"INSERT oe_resources_levelling_scenario": 1}
CASES += [
    post(
        "save a levelling",
        NEW_SCENARIO,
        {"name": " Mai Ü ", **SPAN, "project_id": "{mine}"},
        leaves=MADE,
        check=lambda body: body["name"] == "Mai Ü" and body["can_apply"] and not body["stale"],
    ),
    post(
        "save a levelling without a name to speak of",
        NEW_SCENARIO,
        {"name": "  ", **SPAN},
        who="admin",
        leaves=MADE,
        check=lambda body: body["name"] == "Levelling" and body["status"] == "preview",
    ),
    post("save a levelling, no name", NEW_SCENARIO, SPAN, 422, by="python", leaves={}),
    post("save a levelling, a viewer", NEW_SCENARIO, {"name": "x", **SPAN}, 403, who="viewer", leaves={}),
    post(
        "save a levelling of a foreign project",
        NEW_SCENARIO,
        {"name": "x", **SPAN, "project_id": "{foreign}"},
        404,
        who="stranger",
        leaves={},
    ),
    Case(
        "a levelling that still fits",
        SCENARIOS + PLANNED["ready"],
        check=lambda body: not body["stale"] and body["can_apply"],
    ),
    Case(
        "a levelling the plan has left behind",
        SCENARIOS + PLANNED["odd"],
        who="admin",
        check=lambda body: body["stale"] and not body["can_apply"],
    ),
]


def apply(label: str, record: str, expect: int = 200, **how: Any) -> Case:
    return Case(f"apply a levelling, {label}", SCENARIOS + record + "/apply", method="POST", expect=expect, **how)


CASES += [
    apply(
        "of my own",
        PLANNED["ready"],
        leaves=UNDONE,
        check=lambda body: body["status"] == "applied" and body["changed_rows"] == 2 and body["can_apply"],
    ),
    apply("administrator", PLANNED["ready"], who="admin", leaves=UNDONE),
    apply("the plan changed", PLANNED["odd"], 409, leaves={}, check=lambda body: body["detail"]["code"] == "stale"),
    apply("already applied", "{applied_mine}", 409, who="admin", leaves={}),
    apply("already taken back", "{undone}", 409, who="admin", leaves={}),
    apply("unknown", "{nowhere}", 404, who="admin", by="python", leaves={}),
    apply("a foreign one", "{levelled_foreign}", 404, who="stranger", by="python", leaves={}),
    apply("a viewer", PLANNED["ready"], 403, who="viewer", leaves={}),
]
