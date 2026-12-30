"""HSE advanced: the registers, one record of each, the two boards of a project."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.hse_advanced import CASES as LISTED
from generated.hse_advanced import ROWS
from kit import UNKNOWN, Case, World, put

ROOT = "/api/v1/hse-advanced/"
AUDIT, CAPA, JSA, PTW = (f"oe_hse_advanced_{name}" for name in ("audit", "capa", "jsa", "ptw"))
TALK, CERT, PPE = (f"oe_hse_advanced_{name}" for name in ("toolbox_talk", "certification", "ppe_issue"))
FINDING, INVESTIGATION = "oe_hse_advanced_audit_finding", "oe_hse_advanced_incident_investigation"
INCIDENT = "oe_safety_incident"
TABLES = [FINDING, INVESTIGATION, *ROWS, INCIDENT]

# A column the generator fills with an object holds a list in the application.
for at, row in enumerate(ROWS[CAPA]):
    row["five_whys"] = (None, "[]", '[{"why": "ü", "depth": 2}]')[at % 3]

MINE = "7c5e0000-0000-4000-8001-0000000000{:02d}"


async def seed(world: World) -> None:
    await put(world, ROWS)
    now = datetime.now(UTC)
    mine = world.projects["mine"]

    async def like(table: str, **values: Any) -> None:
        await put(world, {table: [{**ROWS[table][0], "id": str(uuid.uuid4()), **values}]})

    # The boards of one project: permits at work, asked for and closed, scores, talks, certificates.
    for at, (status, start, end, changed) in enumerate(
        (
            ("active", -1, 1, 0),
            ("active", -48, -24, 0),
            ("requested", 1, 2, 0),
            ("closed", -5, -4, 0),
            ("closed", -80, -70, 72),
        )
    ):
        await like(
            PTW,
            project_id=mine,
            permit_number=f"M-{at}",
            status=status,
            permit_type=("hot_work", "confined_space", "work_at_height", "other", "lifting")[at],
            work_start=now + timedelta(hours=start),
            work_end=now + timedelta(hours=end),
            updated_at=now - timedelta(hours=changed),
            prereq_jsa_approved=at % 2 == 0,
            prereq_supervisor_present=at % 3 == 0,
            prereq_fire_watch_assigned=True,
            prereq_extinguisher_present=False,
            prereq_atmospheric_test_passed=at == 1,
            id=MINE.format(at),
        )
    for at, (score, most) in enumerate(((2, 3), (1, 1), (5, 0), (None, 4), (7, 9))):
        await like(
            AUDIT,
            project_id=mine,
            status="completed",
            conducted_at=now - timedelta(days=at),
            score_total=None if score is None else Decimal(score),
            max_score=Decimal(most),
        )
    for status in ("open", "open", "overdue", "closed"):
        await like(CAPA, project_id=mine, status=status)
    await like(TALK, project_id=mine, conducted_at=now)
    await like(TALK, project_id=mine, conducted_at=now - timedelta(days=45))
    for days, status in ((0, "valid"), (30, "valid"), (31, "valid"), (-1, "valid"), (3, "revoked")):
        await like(CERT, status=status, valid_until=(now + timedelta(days=days)).date())

    audits = ROWS[AUDIT]
    for at, audit in enumerate((audits[0], audits[0], audits[10])):
        await world.add(
            FINDING,
            audit_id=audit["id"],
            item_description=f"Gerüst {at}",
            category="other",
            severity="low",
            is_passed=at % 2 == 0,
            evidence_url=None if at else "a",
        )
    for at, (project, status) in enumerate(
        (
            ("mine", "in_progress"),
            ("mine", "completed"),
            ("foreign", "in_progress"),
            (None, "in_progress"),
            ("shared", "completed"),
        )
    ):
        incident = str(uuid.uuid4())
        if project:
            await world.add(
                INCIDENT,
                id=incident,
                project_id=world.projects[project],
                incident_number=f"H-{at}",
                title="hse",
                incident_date="2026-01-02",
                incident_type="injury",
                severity="minor",
                description="?",
                days_lost=0,
                reported_to_regulator=False,
                status="reported",
                created_at=now - timedelta(days=900 + at),
            )
        await world.add(
            INVESTIGATION,
            id=MINE.format(20 + at),
            incident_ref=incident,
            started_at=now - timedelta(days=at),
            completed_at=now if status == "completed" else None,
            method="5_whys",
            findings="ü",
            recommendations="",
            status=status,
        )
        world.objects[f"incident{at}"] = incident


# The cases for roles need an investigation of a project that everybody here may open.
BASE = {f"{ROOT}investigations/{{item_id}}": f"{ROOT}investigations/{MINE.format(24)}"}


def records(path: str, table: str, tail: str = "") -> list[Case]:
    """One record of each project, and who may read it."""
    what = path + tail
    rows = ROWS[table]
    shared, own, foreign, archived = (ROOT + path + rows[at]["id"] + tail for at in (0, 5, 10, 15))
    return [
        Case(f"{what}, of a shared project", shared),
        Case(f"{what}, of the own project", own, who="lead"),
        Case(f"{what}, of a foreign project", foreign, who="stranger", expect=404),
        Case(f"{what}, of another member of a company", foreign, who="lead", expect=404),
        Case(f"{what}, of the default company", foreign, who="clerk"),
        Case(f"{what}, of a foreign project, administrator", foreign, who="admin"),
        Case(f"{what}, of an archived project", archived, who="lead"),
        Case(f"{what}, no sign-in", foreign, who=None, expect=401),
        Case(f"{what}, a role that is none", shared, who="nobody", expect=403),
        Case(f"{what}, unknown", ROOT + path + UNKNOWN + tail, expect=404, by="python"),
        Case(f"{what}, an id that is none", ROOT + path + "nothing" + tail, expect=0, by="python"),
    ]


BOARD, DASHBOARD = ROOT + "permits/dashboard/", ROOT + "dashboard/project/"
INVESTIGATIONS = ROOT + "investigations/"


def board(body: dict[str, Any]) -> bool:
    return [len(body[key]) for key in ("active", "pending", "closed_today")] == [1, 1, 1]


def figures(body: dict[str, Any]) -> bool:
    keys = ("active_permits", "open_capas", "overdue_capas", "audits_completed", "avg_audit_score")
    return [body[key] for key in keys] == [2, 2, 1, 5, 81.48]


def found(count: int):  # noqa: ANN201
    return lambda body: len(body) == count


CASES = [
    Case("the escalation matrix", "/api/v1/hse-advanced/incident-escalation-matrix"),
    Case("the escalation matrix of osha", "/api/v1/hse-advanced/incident-escalation-matrix?regime=osha"),
    Case("the escalation matrix of hse_uk", "/api/v1/hse-advanced/incident-escalation-matrix?regime=hse_uk"),
    Case("the escalation matrix of dguv", "/api/v1/hse-advanced/incident-escalation-matrix?regime=dguv"),
    Case("the escalation matrix of iso45001", "/api/v1/hse-advanced/incident-escalation-matrix?regime=iso45001"),
    Case(
        "the escalation matrix, no such regime",
        "/api/v1/hse-advanced/incident-escalation-matrix?regime=x",
        expect=422,
        by="python",
    ),
    Case(
        "the escalation matrix, a role without the permission",
        "/api/v1/hse-advanced/incident-escalation-matrix",
        who="nobody",
        expect=403,
    ),
    Case("the escalation matrix, no sign-in", "/api/v1/hse-advanced/incident-escalation-matrix", who=None, expect=401),
    *LISTED,
    *records("audits/", AUDIT),
    *records("audits/", AUDIT, "/findings"),
    *records("capas/", CAPA),
    *records("jsa/", JSA),
    *records("permits/", PTW),
    *records("permits/", PTW, "/prerequisites"),
    *records("toolbox-talks/", TALK),
    *(Case(f"prerequisites, type {at}", f"{ROOT}permits/{MINE.format(at)}/prerequisites") for at in range(5)),
    Case("investigations of a project", INVESTIGATIONS + "?project_id={mine}", check=found(2)),
    Case("investigations by status", INVESTIGATIONS + "?project_id={mine}&status=completed", check=found(1)),
    Case("investigations, a page", INVESTIGATIONS + "?project_id={mine}&limit=1&offset=1", check=found(1)),
    Case("investigations of a project without incidents", INVESTIGATIONS + "?project_id={company}", who="lead"),
    Case("investigations without a project", INVESTIGATIONS, check=found(0)),
    Case("investigations of a foreign project", INVESTIGATIONS + "?project_id={foreign}", who="stranger", expect=404),
    Case("investigations, a role that is none", INVESTIGATIONS + "?project_id={mine}", who="nobody", expect=403),
    Case("investigations of one incident", INVESTIGATIONS + "?incident_ref={incident0}", by="python"),
    Case("investigations, limit too large", INVESTIGATIONS + "?project_id={mine}&limit=201", expect=422, by="python"),
    Case("an investigation", INVESTIGATIONS + MINE.format(20)),
    Case("an investigation of a foreign project", INVESTIGATIONS + MINE.format(22), who="stranger", expect=404),
    Case("an investigation, a role that is none", INVESTIGATIONS + MINE.format(20), who="nobody", expect=403),
    Case("an investigation without its incident", INVESTIGATIONS + MINE.format(23), by="python"),
    Case("an unknown investigation", INVESTIGATIONS + UNKNOWN, expect=404, by="python"),
    Case("permit board", BOARD + "{mine}", check=board),
    Case("permit board of a shared project", BOARD + "{shared}"),
    Case("permit board of an empty project", BOARD + "{company}", who="lead"),
    Case("safety figures", DASHBOARD + "{mine}", check=figures),
    Case("safety figures of a shared project", DASHBOARD + "{shared}"),
    Case("safety figures of an empty project", DASHBOARD + "{company}", who="lead"),
]

EMPTY = [
    Case(f"no {what}", f"{ROOT}{what}/?project_id={{shared}}", check=found(0))
    for what in ("audits", "capas", "jsa", "permits", "toolbox-talks", "investigations")
] + [Case(f"no {what}", ROOT + what + "/", check=found(0)) for what in ("certifications", "ppe-issues")]
