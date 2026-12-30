"""Commissioning: systems with their readiness, checklists, items, issues and project figures."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = [
    "oe_commissioning_issue",
    "oe_commissioning_checklist_item",
    "oe_commissioning_checklist",
    "oe_commissioning_system",
]
ROOT = "/api/v1/commissioning/"
STATS, SYSTEMS = ROOT + "stats", ROOT + "systems"
START = datetime(2026, 5, 4, 8, 0, 0, 230000, tzinfo=UTC)
ID = "c0310000-0000-4000-8000-{:012d}"
UNKNOWN = ID.format(999)


async def seed(world: World) -> None:
    shared, own, foreign = world.projects["shared"], world.projects["own"], world.projects["foreign"]
    record = json.dumps({"b": 1, "a": {"z": None, "share": 0.5}})
    # 1 two thirds passed, 2 all passed, 3 only not applicable, 4 nothing to test.
    for number, project, name, kind, state in (
        (1, shared, "Boiler «Ü»", "hvac", "functional_testing"),
        (2, shared, "Air handling", "hvac", "commissioned"),
        (3, shared, "Chiller", "electrical", "not_started"),
        (4, shared, "Drainage", "plumbing", "not_started"),
        (5, own, "Own system", "hvac", "not_started"),
        (6, foreign, "Foreign system", "hvac", "not_started"),
    ):
        await world.add(
            "oe_commissioning_system",
            id=ID.format(number),
            project_id=project,
            name=name,
            system_type=kind,
            tag=None if number % 2 else "T-1",
            location="Level 1" if number == 1 else None,
            status=state,
            commissioned_at="2026-05-01T10:00:00+00:00" if number == 2 else None,
            commissioned_by=world.people["manager"] if number == 2 else None,
            metadata=record,
        )
    for number, system, kind, title, minutes in (
        (11, 1, "functional", "Run test", 1),
        (12, 1, "prefunctional", "Installation", 2),
        (13, 1, "functional", "Second run", 0),
        (14, 2, "functional", "Air test", 0),
        (15, 3, "functional", "Skipped", 0),
    ):
        await world.add(
            "oe_commissioning_checklist",
            id=ID.format(number),
            system_id=ID.format(system),
            kind=kind,
            title=title,
            stage_code="L4" if number == 11 else None,
            metadata=record,
            created_at=START + timedelta(minutes=minutes),
        )
    for number, checklist, sequence, state in (
        (21, 11, 2, "pass"),
        (22, 11, 1, "pending"),
        (23, 13, 0, "pass"),
        (24, 11, 3, "na"),
        (25, 12, 0, "fail"),
        (26, 14, 0, "pass"),
        (27, 15, 0, "na"),
    ):
        verified = state != "pending"
        await world.add(
            "oe_commissioning_checklist_item",
            id=ID.format(number),
            checklist_id=ID.format(checklist),
            sequence=sequence,
            description=f"Check {number}",
            status=state,
            result_note="Gemessen «Ü»\n" if number == 21 else None,
            verified_by=world.people["ann"] if verified else None,
            verified_at="2026-05-02T09:30:00+00:00" if verified else None,
            metadata=record,
        )
    for number, system, severity, state, minutes in (
        (31, 1, "low", "open", 1),
        (32, 1, "critical", "closed", 2),
        (33, 1, "medium", "open", 3),
        (34, 3, "critical", "open", 0),
    ):
        await world.add(
            "oe_commissioning_issue",
            id=ID.format(number),
            system_id=ID.format(system),
            description=f"Issue {number}",
            severity=severity,
            status=state,
            resolution="Fixed" if state == "closed" else None,
            raised_by=world.people["ann"],
            closed_by=world.people["ben"] if state == "closed" else None,
            closed_at="2026-05-03T11:00:00+00:00" if state == "closed" else None,
            metadata=record,
            created_at=START + timedelta(minutes=minutes),
        )


def ids(*numbers: int):  # noqa: ANN201
    return lambda body: [item["id"] for item in body] == [ID.format(n) for n in numbers]


def by_project(what: str, path: str) -> list[Case]:
    query = "?project_id={shared}"
    return [
        Case(f"{what}, German", path + query, headers={"Accept-Language": "de"}),
        Case(f"{what} of a foreign project", path + "?project_id={foreign}", who="stranger", expect=404),
        Case(f"{what} without a project", path, expect=422, by="python"),
        Case(f"{what} of a project that is none", path + "?project_id=nothing", expect=422, by="python"),
        Case(f"{what} without sign-in", path + query, who=None, expect=401),
    ]


def by_record(what: str, path: str) -> list[Case]:
    """The cases of a path with one id; `path` has `{}` where the id goes."""
    return [
        Case(f"{what} of an unknown id", path.format(UNKNOWN), expect=404, by="python"),
        Case(f"{what} of an id that is none", path.format("nothing"), expect=0, by="python"),
    ]


ONE = SYSTEMS + "/{}"
READY = ONE + "/readiness/"
CHECKLISTS = ONE + "/checklists/"
ITEMS = ROOT + "checklists/{}/items/"
ISSUES = ONE + "/issues/"


def level(passed: float, verdict: str):  # noqa: ANN201
    return lambda body: body["readiness_pct"] == passed and body["readiness_level"] == verdict


EMPTY = [
    Case("no systems", SYSTEMS + "?project_id={shared}", check=lambda body: body == []),
    Case("no figures", STATS + "?project_id={shared}", check=lambda body: body["total_systems"] == 0),
]
CASES = []
for tail in ("", "/"):
    CASES += [
        Case(
            f"figures{tail}",
            STATS + tail + "?project_id={shared}",
            check=lambda body: body["total_systems"] == 4 and body["average_readiness_pct"] == 41.67,
        ),
        *by_project(f"figures{tail}", STATS + tail),
        Case(f"systems by name{tail}", SYSTEMS + tail + "?project_id={shared}", check=ids(2, 1, 3, 4)),
        *by_project(f"systems{tail}", SYSTEMS + tail),
    ]
PAGE = SYSTEMS + "?project_id={shared}&"
CASES += [
    Case("systems of one status", PAGE + "status=not_started", check=ids(3, 4)),
    Case("systems of one type", PAGE + "type=hvac", check=ids(2, 1)),
    Case("systems of no status", PAGE + "status=", check=ids()),
    Case("a page of systems", PAGE + "offset=1&limit=2", check=ids(1, 3)),
    Case("a page past the end", PAGE + "offset=9", check=ids()),
    Case("a limit too large", PAGE + "limit=101", expect=422, by="python"),
    Case("a negative offset", PAGE + "offset=-1", expect=422, by="python"),
    Case("one system, two thirds passed", ONE.format(ID.format(1)), check=lambda b: b["readiness"]["applicable"] == 3),
    Case("one system, German", ONE.format(ID.format(1)), headers={"Accept-Language": "de"}),
    Case("one system without sign-in", ONE.format(ID.format(1)), who=None, expect=401),
    Case("a foreign system", ONE.format(ID.format(6)), who="stranger", expect=404),
    *by_record("system", ONE),
    Case("readiness amber", READY.format(ID.format(1)), check=level(66.67, "amber")),
    Case("readiness green", READY.format(ID.format(2)), check=level(100.0, "green")),
    Case("readiness with all not applicable", READY.format(ID.format(3)), check=level(0.0, "red")),
    Case("readiness with nothing to test", READY.format(ID.format(4)), check=level(0.0, "red")),
    Case("readiness of a foreign system", READY.format(ID.format(6)), who="stranger", expect=404),
    *by_record("readiness", READY),
    Case("checklists by kind and age", CHECKLISTS.format(ID.format(1)), check=ids(13, 11, 12)),
    Case("checklists of one kind", CHECKLISTS.format(ID.format(1)) + "?kind=prefunctional", check=ids(12)),
    Case("no checklists", CHECKLISTS.format(ID.format(4)), check=ids()),
    Case("checklists of a foreign system", CHECKLISTS.format(ID.format(6)), who="stranger", expect=404),
    *by_record("checklists", CHECKLISTS),
    Case("items by sequence", ITEMS.format(ID.format(11)), check=ids(22, 21, 24)),
    Case("items of a foreign checklist", ITEMS.format(ID.format(11)), who="stranger", expect=404),
    *by_record("items", ITEMS),
    Case("open issues first, newest first", ISSUES.format(ID.format(1)), check=ids(32, 33, 31)),
    Case("open issues only", ISSUES.format(ID.format(1)) + "?status=open", check=ids(33, 31)),
    Case("issues of a foreign system", ISSUES.format(ID.format(6)), who="stranger", expect=404),
    *by_record("issues", ISSUES),
]
