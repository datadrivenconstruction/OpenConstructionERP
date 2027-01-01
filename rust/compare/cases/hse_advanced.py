"""HSE advanced: the registers, one record of each, the two boards of a project."""

import json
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
ATTENDANCE = "oe_hse_advanced_toolbox_attendance"
TOPIC, TEMPLATE = "oe_hse_advanced_toolbox_topic", "oe_hse_advanced_jsa_template"
ACTION = "oe_hse_corrective_action"
TABLES = [ATTENDANCE, FINDING, INVESTIGATION, ACTION, *ROWS, INCIDENT]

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
    await to_write(world)
    await to_tell(world)


WRITE_ID = "7c5e0000-0000-4000-8002-0000000000{:02d}"
A_TOPIC, A_TEMPLATE, A_PPE, A_CERT = (WRITE_ID.format(at) for at in range(1, 5))
PROJECTS = ("own", "shared", "company", "foreign", "archived")


async def to_write(world: World) -> None:
    """One record of each kind to change, in every project where the kind has one."""
    then = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
    stamps = {"created_at": then, "updated_at": then}
    for number, project in enumerate(PROJECTS):
        of = {"project_id": world.projects[project], **stamps}
        world.objects[f"talk_{project}"] = await world.add(
            TALK,
            topic_code="T-1",
            topic_title="Absturz",
            conducted_at=then,
            language="de",
            attendance_count=1,
            notes="",
            **of,
        )
        for name, status in (("jsa", "approved"), ("draft", "draft"), ("review", "under_review")):
            world.objects[f"{name}_{project}"] = await world.add(
                JSA,
                task_description="Schalung",
                work_date="2026-02-03",
                status=status,
                hazards="[]",
                required_ppe="[]",
                risk_score=0,
                **of,
            )
        for name, status in (
            ("ptw", "active"),
            ("asked", "requested"),
            ("closed", "closed"),
            ("suspended", "suspended"),
        ):
            world.objects[f"{name}_{project}"] = await a_permit(world, f"W-{number}-{name}", status=status, **of)
        world.objects[f"ready_{project}"] = await a_permit(world, f"W-{number}-ready", **READY, **of)
    for project in PROJECTS:
        await to_edit(world, project, then)
        await to_investigate(world, project, then)
    await world.add(
        ATTENDANCE,
        toolbox_talk_id=world.objects["talk_shared"],
        attendee_name="Jörg",
        attendee_role="worker",
        attendance_status="present",
        **stamps,
    )
    await world.add(
        TOPIC,
        id=A_TOPIC,
        code="W-TOPIC",
        title="Leitern",
        content="",
        category="general",
        language="de",
        duration_minutes=10,
        version="1.0",
        is_active=True,
        **stamps,
    )
    await world.add(
        TEMPLATE,
        id=A_TEMPLATE,
        trade="writing",
        name="Dach",
        task_description="Dach decken",
        hazards_json='[{"step": "1"}]',
        required_ppe_json='["Helm"]',
        region="DE",
        is_active=True,
        version=2,
        **stamps,
    )
    await world.add(PPE, id=A_PPE, ppe_type="helmet", issued_at=then, status="issued", size="M", **stamps)
    await world.add(
        "oe_hse_advanced_certification",
        id=A_CERT,
        cert_type="first_aid",
        issue_date=then.date(),
        valid_until=(then + timedelta(days=365)).date(),
        status="valid",
        owner_name="J. Doe",
        **stamps,
    )


#: Approved, its time still to come, with all that hot work asks for.
READY = {
    "status": "approved",
    "work_end": datetime(2099, 1, 1, tzinfo=UTC),
    "prereq_jsa_approved": True,
    "prereq_fire_watch_assigned": True,
    "prereq_extinguisher_present": True,
}
WHYS = [{"why": f"Warum {at}", "answer": f"Darum {at}"} for at in range(3)]


async def a_permit(world: World, number: str, **values: Any) -> str:
    then = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
    base = {
        "permit_type": "hot_work",
        "description": "",
        "work_start": then,
        "work_end": then + timedelta(days=1),
        "conditions": "",
        "closure_checklist_passed": False,
        "closure_notes": "",
        "prereq_jsa_approved": False,
        "prereq_supervisor_present": False,
        "prereq_fire_watch_assigned": False,
        "prereq_extinguisher_present": False,
        "prereq_atmospheric_test_passed": False,
        "created_at": then,
        "updated_at": then,
    }
    return await world.add(PTW, permit_number=number, **{**base, **values})


async def to_tell(world: World) -> None:
    """Records whose change is refused for one reason each, and an action that came from an incident."""
    then = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
    stamps = {"created_at": then, "updated_at": then}
    shared = {"project_id": world.projects["shared"]}
    objects = world.objects
    locked = {"permit_type": "lockout_tagout", "prereq_fire_watch_assigned": False}
    for name, values in (
        ("paused", {"status": "suspended"}),
        ("bound", {"jsa_id": objects["jsa_shared"]}),
        ("unbound", {"jsa_id": objects["draft_shared"]}),
        ("locked", locked),
        ("bare", {"prereq_fire_watch_assigned": False, "prereq_jsa_approved": False}),
        ("over", {"work_end": then + timedelta(days=1)}),
        ("own_wish", {"status": "requested", "applicant_id": world.people["manager"]}),
        ("wish_of_ann", {"status": "requested", "applicant_id": world.people["ann"]}),
    ):
        objects[name] = await a_permit(world, f"W-{name}", **{**READY, **shared, **values})
    for name, status in (("going", "in_progress"), ("late", "overdue"), ("dropped", "cancelled")):
        objects[name] = await world.add(
            CAPA,
            source_type="audit",
            title="Netz",
            description="",
            target_date=then.date(),
            status=status,
            verification_notes="",
            **shared,
            **stamps,
        )
    own = {"project_id": world.projects["own"]}
    incident = await world.add(
        INCIDENT,
        incident_number="W-told",
        title="told",
        incident_date="2026-02-03",
        incident_type="injury",
        severity="minor",
        description="?",
        days_lost=0,
        reported_to_regulator=False,
        status="reported",
        created_by=world.people["lead"],
        **own,
        **stamps,
    )
    # It holds the chain the case sends: Python may read the row before the change is committed.
    objects["from_incident"] = await world.add(
        CAPA,
        source_type="incident",
        source_ref=incident,
        title="Sturz vom Dach",
        description="Netz fehlte",
        owner_user_id=world.people["ann"],
        target_date=then.date(),
        status="open",
        verification_notes="",
        root_cause_category="material",
        five_whys=json.dumps(WHYS),
        **own,
        **stamps,
    )
    # The standard cases copy one template into every project.
    places = ("own", "shared", "company", "foreign", "archived", "unknown")
    objects |= {f"tpl_id_{place}": A_TEMPLATE for place in places}
    for name, values in (
        ("retired", {"is_active": False}),
        ("scored", {"hazards_json": json.dumps(SCORED)}),
        ("odd", {"hazards_json": '[{"severity": "high"}]'}),
    ):
        base = {"hazards_json": "[]", "required_ppe_json": "[]", "is_active": True}
        objects[name] = await world.add(
            TEMPLATE,
            trade="writing",
            name=name,
            task_description="Mauern",
            version=1,
            **{**base, **values},
            **stamps,
        )


SCORED = [{"severity": 9, "likelihood": 3, "z": "ü"}, {"severity": 0, "likelihood": None}, {"severity": 2}]


async def to_edit(world: World, project: str, then: datetime) -> None:
    """An audit with a finding, and corrective actions, of one project."""
    of = {"project_id": world.projects[project], "created_at": then, "updated_at": then}
    audit = world.objects[f"audit_{project}"] = await world.add(
        AUDIT, audit_type="internal", conducted_at=then, status="in_progress", summary="Runde", **of
    )
    world.objects[f"finding_{project}"] = await world.add(
        FINDING,
        audit_id=audit,
        item_description="Kabel",
        category="electrical",
        severity="med",
        is_passed=False,
        created_at=then,
        updated_at=then,
    )
    for name, status in (("capa", "open"), ("done", "completed")):
        world.objects[f"{name}_{project}"] = await world.add(
            CAPA,
            source_type="audit",
            title="Gelaender",
            description="",
            target_date=then.date(),
            status=status,
            verification_notes="ok",
            **of,
        )
    world.objects[f"kept_{project}"] = await world.add(
        JSA,
        task_description="Alt",
        work_date="2026-02-03",
        status="archived",
        hazards="[]",
        required_ppe="[]",
        risk_score=0,
        **of,
    )


async def to_investigate(world: World, project: str, then: datetime) -> None:
    """An incident of one project, with an investigation in progress and a completed one."""
    stamps = {"created_at": then, "updated_at": then}
    # The shared project has its one incident already, and other checks count what is in it.
    if project == "shared":
        incident = world.objects["incident4"]
    else:
        incident = await world.add(
            INCIDENT,
            project_id=world.projects[project],
            incident_number=f"W-{project}",
            title="write",
            incident_date="2026-02-03",
            incident_type="injury",
            severity="minor",
            description="?",
            days_lost=0,
            reported_to_regulator=False,
            status="reported",
            **stamps,
        )
    world.objects[f"incident_{project}"] = incident
    for name, status in (("inv", "in_progress"), ("ended", "completed")):
        world.objects[f"{name}_{project}"] = await world.add(
            INVESTIGATION,
            incident_ref=incident,
            started_at=then,
            completed_at=then if status == "completed" else None,
            method="5_whys",
            findings="Sturz",
            recommendations="",
            status=status,
            **stamps,
        )


# The cases for roles need an investigation of a project that everybody here may open.
BASE = {f"GET {ROOT}investigations/{{item_id}}": f"{ROOT}investigations/{MINE.format(24)}"}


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


TOPICS, TEMPLATES, ANALYSES = ROOT + "toolbox-topics/", ROOT + "jsa-templates/", ROOT + "jsa/"
ISSUES, CERTIFICATES = ROOT + "ppe-issues/", ROOT + "certifications/"
TALK_OF, PERMIT_OF = ROOT + "toolbox-talks/{talk_shared}", ROOT + "permits/{ptw_shared}"
PREREQUISITES = ROOT + "permits/{asked_shared}/prerequisites"

RECORDS = {
    ROOT + "toolbox-talks/{item_id}": "talk",
    ROOT + "jsa/{item_id}/activate": "jsa",
    ROOT + "jsa/{item_id}/archive": "jsa",
    ROOT + "permits/{item_id}/suspend": "ptw",
    ROOT + "permits/{item_id}/cancel": "ptw",
    "PATCH " + ROOT + "permits/{item_id}/prerequisites": "asked",
    "PATCH " + ROOT + "audits/{item_id}": "audit",
    "DELETE " + ROOT + "audits/{item_id}": "audit",
    "POST " + ROOT + "audits/{item_id}/findings": "audit",
    ROOT + "audit-findings/{finding_id}": "finding",
    "PATCH " + ROOT + "permits/{item_id}": "asked",
    "DELETE " + ROOT + "permits/{item_id}": "ptw",
    "PATCH " + ROOT + "jsa/{item_id}": "draft",
    "DELETE " + ROOT + "jsa/{item_id}": "draft",
    "PATCH " + ROOT + "capas/{item_id}": "capa",
    "DELETE " + ROOT + "capas/{item_id}": "capa",
    "PATCH " + ROOT + "investigations/{item_id}": "inv",
    ROOT + "investigations/{item_id}/complete": "inv",
    ROOT + "investigations/{item_id}/abandon": "inv",
    ROOT + "toolbox-talks/{item_id}/attendance": "talk",
    ROOT + "capas/{item_id}/cancel": "capa",
    ROOT + "jsa/{item_id}/submit": "draft",
    ROOT + "jsa/{item_id}/approve": "review",
    ROOT + "permits/{item_id}/approve": "asked",
    ROOT + "permits/{item_id}/activate": "ready",
    ROOT + "permits/{item_id}/close": "ptw",
    ROOT + "capas/{item_id}/escalate": "capa",
    ROOT + "capas/{item_id}/complete": "capa",
    ROOT + "capas/{item_id}/five-whys": "capa",
    ROOT + "capas/{item_id}/effectiveness": "done",
}
#: Python asks for no project of a finding that is not there, and removes nothing.
MISSING = {
    "DELETE " + ROOT + "audit-findings/{finding_id}": 204,
    "GET " + ROOT + "toolbox-talks/{item_id}": "python",
}
NEW_TOPIC = {"code": "W-NEW", "title": "Gerüst"}
NEW_TEMPLATE = {"trade": "writing", "name": "Wand", "task_description": "Mauern"}
NEW_ANALYSIS = {
    "project_id": "{project_id}",
    "task_description": "Aushub",
    "work_date": "2026-03-04",
    "hazards": [{"step": "1", "hazard": "Einsturz", "severity": 4, "likelihood": 3}],
}
BODY = {
    "POST " + TOPICS: NEW_TOPIC,
    "PATCH " + ROOT + "toolbox-topics/{item_id}": {"title": "Leitern und Tritte"},
    "POST " + TEMPLATES: NEW_TEMPLATE,
    "PATCH " + ROOT + "jsa-templates/{tpl_id}": {"name": "Dachstuhl"},
    "PATCH " + ROOT + "ppe-issues/{item_id}": {"size": "L"},
    "PATCH " + ROOT + "certifications/{item_id}": {"status": "revoked"},
    "PATCH " + ROOT + "toolbox-talks/{item_id}": {"notes": "Regen"},
    "POST " + ANALYSES: NEW_ANALYSIS,
    "PATCH " + ROOT + "permits/{item_id}/prerequisites": {"prereq_supervisor_present": True},
    "POST " + ROOT + "audits/": {"project_id": "{project_id}", "conducted_at": "2026-03-04T08:00:00Z"},
    "PATCH " + ROOT + "audits/{item_id}": {"summary": "Nachkontrolle"},
    "POST " + ROOT + "audits/{item_id}/findings": {"item_description": "Stolperkante"},
    "PATCH " + ROOT + "permits/{item_id}": {"location": "Schacht 2"},
    "PATCH " + ROOT + "jsa/{item_id}": {"location": "Achse B"},
    "PATCH " + ROOT + "capas/{item_id}": {"description": "Netz spannen"},
    "POST " + ROOT + "investigations/": {"incident_ref": "{incident_shared}", "started_at": "2026-03-04T08:00:00Z"},
    "PATCH " + ROOT + "investigations/{item_id}": {"findings": "Leiter"},
    "POST " + ROOT + "corrective-actions/": {"incident_id": "{incident_shared}", "description": "Netz"},
    "POST " + ROOT + "toolbox-talks/{item_id}/attendance": [{"attendee_name": "Ada"}],
    "POST " + ROOT + "jsa-templates/{tpl_id}/clone": {"project_id": "{project_id}", "work_date": "2026-03-04"},
    "POST " + ROOT + "permits/{item_id}/approve": {"conditions": "Wache"},
    "POST " + ROOT + "permits/{item_id}/close": {"closure_notes": "geprüft"},
    "POST " + ROOT + "capas/{item_id}/complete": {"verification_notes": "geprüft"},
    "POST " + ROOT + "capas/{item_id}/five-whys": {"steps": WHYS},
    "POST " + ROOT + "capas/{item_id}/effectiveness": {"effective": True},
}


def made(table: str, count: int = 1) -> dict[str, int]:
    return {f"INSERT {table}": count}


def changed(table: str, count: int = 1) -> dict[str, int]:
    return {f"UPDATE {table}": count}


def gone(table: str) -> dict[str, int]:
    return {f"DELETE {table}": 1}


def write(method: str, name: str, path: str, expect: int, body: Any = None, **how: Any) -> Case:
    how.setdefault("leaves", {})
    how.setdefault("who", "manager")
    return Case(name, path, method=method, expect=expect, body=body, **how)


def topic(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", made(TOPIC) if expect == 201 and how.keys().isdisjoint(("again", "together")) else {})
    return write("POST", f"a topic, {name}", TOPICS, expect, body, **how)


def a_template(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    if expect == 201 and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", made(TEMPLATE))
    return write("POST", f"a template, {name}", TEMPLATES, expect, body, **how)


def analysis(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    if expect == 201 and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", made(JSA))
    return write(
        "POST", f"an analysis, {name}", ANALYSES, expect, {**NEW_ANALYSIS, "project_id": "{shared}", **body}, **how
    )


def edit(name: str, path: str, table: str, body: Any, expect: int = 200, **how: Any) -> Case:
    # Of requests at once only the end counts, one change per row.
    if expect == 200 and body and "again" not in how:
        how.setdefault("leaves", changed(table))
    return write("PATCH", name, path, expect, body, **how)


def delete(name: str, path: str, table: str, expect: int = 204, **how: Any) -> Case:
    if expect == 204 and how.keys().isdisjoint(("together",)):
        how.setdefault("leaves", gone(table))
    return write("DELETE", name, path, expect, **how)


def step(name: str, path: str, table: str, expect: int = 200, **how: Any) -> Case:
    if expect == 200 and "again" not in how:
        how.setdefault("leaves", changed(table))
    return write("POST", name, path, expect, **how)


def removals(what: str, root: str, row: str, table: str) -> list[Case]:
    """What every delete of a record without a project is asked."""
    return [
        delete(f"{what}", root + row, table),
        delete(f"{what}, unknown", root + UNKNOWN, table, 404),
        delete(f"{what}, twice", root + row, table, again=404),
        delete(f"{what}, at once", root + row, table, 0, together=4, statuses=(204, 404), leaves=gone(table)),
    ]


TOPIC_AT, TEMPLATE_AT = TOPICS + A_TOPIC, TEMPLATES + A_TEMPLATE
ISSUE_AT, CERTIFICATE_AT = ISSUES + A_PPE, CERTIFICATES + A_CERT
CERT_TABLE = "oe_hse_advanced_certification"

WRITES = [
    topic("the defaults", NEW_TOPIC, check=lambda body: body["duration_minutes"] == 5 and body["is_active"]),
    topic(
        "every field",
        {
            "code": " W-2 ",
            "title": "Высота",
            "content": 'a\n"b"',
            "category": "regulatory",
            "language": "ru",
            "duration_minutes": 240,
            "version": "2",
            "is_active": False,
        },
    ),
    topic("a code that is taken", {"code": "W-TOPIC", "title": "x"}, 409),
    topic("a code that is taken, German", {"code": "W-TOPIC", "title": "x"}, 409, headers={"Accept-Language": "de"}),
    topic("too long a time", {**NEW_TOPIC, "duration_minutes": 241}, 422, by="python"),
    topic("no such category", {**NEW_TOPIC, "category": "x"}, 422, by="python"),
    topic("no title", {"code": "W-3"}, 422, by="python"),
    topic("sent twice", NEW_TOPIC, again=409, leaves=made(TOPIC)),
    topic("sent at once", NEW_TOPIC, 0, together=4, statuses=(201, 409), leaves=made(TOPIC)),
    edit("a topic", TOPIC_AT, TOPIC, {"title": "Neu", "duration_minutes": 15, "is_active": False}),
    edit("a topic with what it has", TOPIC_AT, TOPIC, {"title": "Leitern"}),
    edit("a topic, nothing", TOPIC_AT, TOPIC, {}, check=lambda body: body["title"] == "Leitern"),
    edit("a topic, a null", TOPIC_AT, TOPIC, {"title": None}, 0, by="python"),
    edit("a topic, unknown", TOPICS + UNKNOWN, TOPIC, {"title": "x"}, 404),
    edit("a topic, at once", TOPIC_AT, TOPIC, {"title": "x"}, together=4),
    delete("a topic", TOPIC_AT, TOPIC),
    delete("a topic that is not there", TOPICS + UNKNOWN, TOPIC, leaves={}),
    delete("a topic, twice", TOPIC_AT, TOPIC, again=204, leaves=gone(TOPIC)),
    a_template("the defaults", NEW_TEMPLATE, check=lambda body: body["version"] == 1 and body["hazards_json"] == []),
    a_template(
        "every field",
        {
            **NEW_TEMPLATE,
            "hazards": [{"z": " ü ", "a": 1.5}, {}],
            "required_ppe": [" Helm ", ""],
            "region": " AT ",
            "is_active": False,
            "version": 7,
        },
    ),
    a_template("a list that is null", {**NEW_TEMPLATE, "hazards": None}, 0, by="python"),
    a_template("a hazard that is none", {**NEW_TEMPLATE, "hazards": ["x"]}, 0, by="python"),
    a_template("version zero", {**NEW_TEMPLATE, "version": 0}, 422, by="python"),
    a_template("sent twice", NEW_TEMPLATE, again=201, leaves=made(TEMPLATE, 2)),
    a_template("sent at once", NEW_TEMPLATE, together=4, leaves=made(TEMPLATE, 4)),
    edit("a template", TEMPLATE_AT, TEMPLATE, {"hazards": [{"step": "2"}], "required_ppe": [], "region": None}),
    edit(
        "a template, lists that are null",
        TEMPLATE_AT,
        TEMPLATE,
        {"hazards": None, "required_ppe": None},
        leaves={},
        check=lambda body: body["required_ppe_json"] == ["Helm"],
    ),
    edit("a template, a null name", TEMPLATE_AT, TEMPLATE, {"name": None}, 0, by="python"),
    edit("a template, unknown", TEMPLATES + UNKNOWN, TEMPLATE, {"name": "x"}, 404),
    edit("a template, at once", TEMPLATE_AT, TEMPLATE, {"version": 3}, together=4),
    *removals("a template", TEMPLATES, A_TEMPLATE, TEMPLATE),
    edit("an issue", ISSUE_AT, PPE, {"size": " XL ", "brand": "B", "serial": "S-1", "status": "lost"}),
    edit("an issue, nulls", ISSUE_AT, PPE, {"size": None, "brand": None}),
    edit("an issue, a null state", ISSUE_AT, PPE, {"status": None}, 0, by="python"),
    edit("an issue, a date", ISSUE_AT, PPE, {"valid_until": "2027-01-01"}, by="python"),
    edit("an issue, unknown", ISSUES + UNKNOWN, PPE, {"size": "S"}, 404),
    edit("an issue, at once", ISSUE_AT, PPE, {"size": "S"}, together=4),
    step("an issue returned", ISSUE_AT + "/return", PPE, check=lambda body: body["status"] == "returned"),
    step("an issue returned, unknown", ISSUES + UNKNOWN + "/return", PPE, 404),
    step("an issue returned twice", ISSUE_AT + "/return", PPE, again=200, leaves=changed(PPE, 2)),
    step("an issue returned at once", ISSUE_AT + "/return", PPE, together=4),
    *removals("an issue", ISSUES, A_PPE, PPE),
    edit(
        "a certificate",
        CERTIFICATE_AT,
        CERT_TABLE,
        {"owner_name": "A", "owner_company": None, "issued_by": "TÜV", "document_url": "x", "status": "expired"},
    ),
    edit("a certificate, a date", CERTIFICATE_AT, CERT_TABLE, {"valid_until": "2027-01-01"}, by="python"),
    edit("a certificate, a null state", CERTIFICATE_AT, CERT_TABLE, {"status": None}, 0, by="python"),
    edit("a certificate, unknown", CERTIFICATES + UNKNOWN, CERT_TABLE, {"status": "valid"}, 404),
    *removals("a certificate", CERTIFICATES, A_CERT, CERT_TABLE),
    edit("a talk", TALK_OF, TALK, {"topic_title": " Neu ", "notes": "n", "language": "fr"}),
    edit("a talk, nothing", TALK_OF, TALK, {}),
    edit("a talk, a null", TALK_OF, TALK, {"notes": None}, 0, by="python"),
    edit("a talk, unknown", ROOT + "toolbox-talks/" + UNKNOWN, TALK, {"notes": "x"}, 404),
    edit(
        "a talk of a foreign project", ROOT + "toolbox-talks/{talk_foreign}", TALK, {"notes": "x"}, 404, who="stranger"
    ),
    edit("a talk, at once", TALK_OF, TALK, {"notes": "x"}, together=4),
    delete("a talk", TALK_OF, TALK, leaves={**gone(TALK), **gone(ATTENDANCE)}),
    delete("a talk, unknown", ROOT + "toolbox-talks/" + UNKNOWN, TALK, 404),
    delete("a talk of a foreign project", ROOT + "toolbox-talks/{talk_foreign}", TALK, 404, who="stranger"),
    delete("a talk, twice", ROOT + "toolbox-talks/{talk_own}", TALK, again=404, who="lead"),
    analysis("the defaults", {}, check=lambda body: (body["risk_score"], body["status"]) == (12, "draft")),
    analysis(
        "every field",
        {
            "location": " Achse A ",
            "prepared_by": None,
            "status": "active",
            "required_ppe": [" Helm "],
            "hazards": [{"step": " 1 ", "hazard": "h", "controls": "c", "other": 1}],
        },
    ),
    analysis("no hazards", {"hazards": []}, check=lambda body: body["risk_score"] == 0),
    analysis("a severity too large", {"hazards": [{"step": "1", "hazard": "h", "severity": 6}]}, 422, by="python"),
    analysis("a date that is none", {"work_date": "2026-02-30"}, by="python"),
    analysis("an unknown preparer", {"prepared_by": UNKNOWN}, 0, by="python"),
    analysis("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    analysis("an unknown project", {"project_id": UNKNOWN}, 404),
    analysis("sent twice", {}, again=201, leaves=made(JSA, 2)),
    analysis("sent at once", {}, together=4, leaves=made(JSA, 4)),
    step("activated", ROOT + "jsa/{jsa_shared}/activate", JSA),
    step("activated too early", ROOT + "jsa/{draft_shared}/activate", JSA, 409),
    step(
        "activated too early, German",
        ROOT + "jsa/{draft_shared}/activate",
        JSA,
        409,
        headers={"Accept-Language": "de"},
    ),
    step("activated, unknown", ANALYSES + UNKNOWN + "/activate", JSA, 404),
    step("activated, foreign project", ROOT + "jsa/{jsa_foreign}/activate", JSA, 404, who="stranger"),
    step("activated twice", ROOT + "jsa/{jsa_shared}/activate", JSA, again=409, leaves=changed(JSA)),
    step(
        "activated at once",
        ROOT + "jsa/{jsa_shared}/activate",
        JSA,
        0,
        together=4,
        statuses=(200, 409),
        leaves=changed(JSA),
    ),
    step("archived", ROOT + "jsa/{draft_shared}/archive", JSA),
    step("archived, unknown", ANALYSES + UNKNOWN + "/archive", JSA, 404),
    step("archived, foreign project", ROOT + "jsa/{jsa_foreign}/archive", JSA, 404, who="stranger"),
    step("archived twice", ROOT + "jsa/{jsa_shared}/archive", JSA, again=409, leaves=changed(JSA)),
    step("suspended", PERMIT_OF + "/suspend", PTW),
    step("suspended before work", ROOT + "permits/{asked_shared}/suspend", PTW, 409),
    step("suspended, unknown", ROOT + "permits/" + UNKNOWN + "/suspend", PTW, 404),
    step("suspended, foreign project", ROOT + "permits/{ptw_foreign}/suspend", PTW, 404, who="stranger"),
    step("suspended twice", PERMIT_OF + "/suspend", PTW, again=409, leaves=changed(PTW)),
    step("cancelled", PERMIT_OF + "/cancel", PTW),
    step("cancelled after closing", ROOT + "permits/{closed_shared}/cancel", PTW, 409),
    step("cancelled, unknown", ROOT + "permits/" + UNKNOWN + "/cancel", PTW, 404),
    step("cancelled, foreign project", ROOT + "permits/{ptw_foreign}/cancel", PTW, 404, who="stranger"),
    step("cancelled at once", PERMIT_OF + "/cancel", PTW, 0, together=4, statuses=(200, 409), leaves=changed(PTW)),
    edit("prerequisites", PREREQUISITES, PTW, {"prereq_jsa_approved": True, "prereq_fire_watch_assigned": False}),
    edit("prerequisites, nothing", PREREQUISITES, PTW, {}),
    edit("prerequisites, nulls", PREREQUISITES, PTW, {"prereq_jsa_approved": None}, leaves={}),
    edit("prerequisites of work under way", PERMIT_OF + "/prerequisites", PTW, {"prereq_jsa_approved": True}, 409),
    edit("prerequisites, unknown", ROOT + "permits/" + UNKNOWN + "/prerequisites", PTW, {}, 404),
    edit(
        "prerequisites, foreign project",
        ROOT + "permits/{asked_foreign}/prerequisites",
        PTW,
        {},
        404,
        who="stranger",
    ),
    edit("prerequisites, at once", PREREQUISITES, PTW, {"prereq_jsa_approved": True}, together=4),
]
CASES += WRITES

LOG = "oe_activity_log"
AUDITS, PERMITS, CAPAS = ROOT + "audits/", ROOT + "permits/", ROOT + "capas/"
AUDIT_AT, PERMIT_AT = AUDITS + "{audit_shared}", PERMITS + "{asked_shared}"
ANALYSIS_AT, CAPA_AT = ANALYSES + "{draft_shared}", CAPAS + "{capa_shared}"
FINDINGS_AT = AUDIT_AT + "/findings"
NEW_AUDIT = {"project_id": "{shared}", "conducted_at": "2026-03-04T08:30:00Z"}


def noted(name: str, path: str, table: str, body: Any, **how: Any) -> Case:
    """An edit that leaves its line in the history."""
    how.setdefault("leaves", {**changed(table), **made(LOG)})
    return write("PATCH", name, path, 200, body, **how)


def dropped(name: str, path: str, table: str, more: dict[str, int] | None = None, **how: Any) -> Case:
    how.setdefault("leaves", {**gone(table), **made(LOG), **(more or {})})
    return write("DELETE", name, path, 204, **how)


def audit_of(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    if expect == 201 and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", made(AUDIT))
    return write("POST", f"an audit, {name}", AUDITS, expect, {**NEW_AUDIT, **body}, **how)


def finding(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    if expect == 201 and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", made(FINDING))
    body = {"item_description": "Loch", **body}
    return write("POST", f"a finding, {name}", how.pop("path", FINDINGS_AT), expect, body, **how)


def refusals(what: str, root: str, row: str, table: str, body: Any) -> list[Case]:
    """What every edit and delete of a record of a project is asked."""
    foreign = root + "{" + row + "_foreign}"
    return [
        edit(f"{what}, unknown", root + UNKNOWN, table, body, 404),
        edit(f"{what}, foreign project", foreign, table, body, 404, who="stranger"),
        delete(f"{what}, unknown", root + UNKNOWN, table, 404),
        delete(f"{what}, foreign project", foreign, table, 404, who="stranger"),
    ]


WRITES_OF_PROJECTS = [
    audit_of("the defaults", {}, check=lambda body: (body["status"], body["score_total"]) == ("scheduled", None)),
    audit_of(
        "every field",
        {
            "audit_type": "site_walk",
            "conducted_at": "2026-03-04T08:30:05.25+00:00",
            "conducted_by": None,
            "status": "in_progress",
            "summary": " Ü ",
            "checklist_template_ref": UNKNOWN,
        },
    ),
    audit_of("another time zone", {"conducted_at": "2026-03-04T08:30:00+02:00"}, by="python"),
    audit_of("no time", {"conducted_at": None}, 422, by="python"),
    audit_of("no such type", {"audit_type": "x"}, 422, by="python"),
    audit_of("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    audit_of("sent twice", {}, again=201, leaves=made(AUDIT, 2)),
    audit_of("sent at once", {}, together=4, leaves=made(AUDIT, 4)),
    noted(
        "an audit",
        AUDIT_AT,
        AUDIT,
        {"audit_type": "external", "score_total": "88.505", "max_score": 100, "status": "completed", "summary": "s"},
    ),
    noted("an audit, its time", AUDIT_AT, AUDIT, {"conducted_at": "2026-01-02T03:04:05Z", "score_total": None}),
    noted("an audit with what it has", AUDIT_AT, AUDIT, {"summary": "Runde"}),
    edit("an audit, nothing", AUDIT_AT, AUDIT, {}),
    edit("an audit, a score too large", AUDIT_AT, AUDIT, {"score_total": 1000}, 422, by="python"),
    edit("an audit, a null state", AUDIT_AT, AUDIT, {"status": None}, 0, by="python"),
    noted(
        "an audit, at once", AUDIT_AT, AUDIT, {"summary": "x"}, together=4, leaves={**changed(AUDIT), **made(LOG, 4)}
    ),
    *refusals("an audit", AUDITS, "audit", AUDIT, {"summary": "x"}),
    dropped("an audit", AUDIT_AT, AUDIT, gone(FINDING)),
    dropped("an audit, twice", AUDIT_AT, AUDIT, gone(FINDING), again=404),
    finding("the defaults", {}, check=lambda body: (body["category"], body["is_passed"]) == ("other", True)),
    finding(
        "every field",
        {"category": "PPE", "severity": "critical", "is_passed": False, "evidence_url": " https://example.org/a "},
    ),
    finding("a path as evidence", {"evidence_url": "/files/a.jpg"}),
    finding("empty evidence", {"evidence_url": "  "}, check=lambda body: body["evidence_url"] is None),
    finding("another scheme", {"evidence_url": "javascript:x"}, 422, by="python"),
    finding("no text", {"item_description": ""}, 422, by="python"),
    finding("an unknown audit", {}, 404, path=AUDITS + UNKNOWN + "/findings"),
    finding("a foreign project", {}, 404, path=AUDITS + "{audit_foreign}/findings", who="stranger"),
    finding("sent twice", {}, again=201, leaves=made(FINDING, 2)),
    finding("sent at once", {}, together=4, leaves=made(FINDING, 4)),
    delete("a finding", ROOT + "audit-findings/{finding_shared}", FINDING),
    delete("a finding that is not there", ROOT + "audit-findings/" + UNKNOWN, FINDING, leaves={}),
    delete("a finding, foreign project", ROOT + "audit-findings/{finding_foreign}", FINDING, 404, who="stranger"),
    delete("a finding, twice", ROOT + "audit-findings/{finding_shared}", FINDING, again=204, leaves=gone(FINDING)),
    noted(
        "a permit",
        PERMIT_AT,
        PTW,
        {"description": " d ", "location": None, "supervisor_id": None, "conditions": "c", "jsa_id": None},
    ),
    noted(
        "a permit under way goes back",
        PERMITS + "{suspended_shared}",
        PTW,
        {"conditions": "neu"},
        check=lambda body: body["status"] == "requested",
    ),
    edit("a permit, nothing", PERMIT_AT, PTW, {}),
    edit("a permit, new times", PERMIT_AT, PTW, {"work_end": "2030-01-01T00:00:00Z"}, 0, by="python", leaves=None),
    edit("a permit, a linked analysis", PERMIT_AT, PTW, {"jsa_id": "{draft_shared}"}, by="python", leaves=None),
    edit("a permit, a null description", PERMIT_AT, PTW, {"description": None}, 0, by="python"),
    edit("a permit at work", PERMITS + "{ptw_shared}", PTW, {"conditions": "x"}, 409),
    edit(
        "a permit at work, German",
        PERMITS + "{ptw_shared}",
        PTW,
        {"conditions": "x"},
        409,
        headers={"Accept-Language": "de"},
    ),
    noted(
        "a permit, at once", PERMIT_AT, PTW, {"conditions": "x"}, together=4, leaves={**changed(PTW), **made(LOG, 4)}
    ),
    *refusals("a permit", PERMITS, "asked", PTW, {"conditions": "x"}),
    dropped("a permit", PERMIT_AT, PTW),
    dropped("a permit, twice", PERMIT_AT, PTW, again=404),
    noted(
        "an analysis",
        ANALYSIS_AT,
        JSA,
        {
            "task_description": " Neu ",
            "location": None,
            "work_date": "2026-05-06",
            "hazards": [{"step": "1", "hazard": "h", "severity": 5, "likelihood": 5}],
            "required_ppe": ["Helm"],
            "status": "under_review",
        },
        check=lambda body: body["risk_score"] == 25,
    ),
    noted("an analysis, no hazards", ANALYSIS_AT, JSA, {"hazards": []}),
    noted("an approved analysis, its state", ANALYSES + "{jsa_shared}", JSA, {"status": "draft"}),
    edit("an approved analysis, its text", ANALYSES + "{jsa_shared}", JSA, {"location": "x"}, 409),
    edit("an analysis, nothing", ANALYSIS_AT, JSA, {}),
    edit("an analysis, a null state", ANALYSIS_AT, JSA, {"status": None}, 0, by="python"),
    *refusals("an analysis", ANALYSES, "draft", JSA, {"location": "x"}),
    dropped("an analysis", ANALYSIS_AT, JSA, changed(PTW)),
    dropped("an analysis, twice", ANALYSIS_AT, JSA, changed(PTW), again=404),
    delete("an approved analysis", ANALYSES + "{jsa_shared}", JSA, 409),
    delete("an archived analysis", ANALYSES + "{kept_shared}", JSA, 409),
    noted(
        "an action",
        CAPA_AT,
        CAPA,
        {
            "title": "T",
            "description": "d",
            "owner_user_id": None,
            "target_date": "2027-01-31",
            "status": "in_progress",
            "verification_notes": "n",
            "root_cause_category": "method",
        },
    ),
    edit("an action, nothing", CAPA_AT, CAPA, {}),
    edit("an action, completed by an edit", CAPA_AT, CAPA, {"status": "completed"}, 409),
    edit("an action, cancelled by an edit", CAPA_AT, CAPA, {"status": "cancelled"}, 409),
    edit("an action, escalated by an edit", CAPA_AT, CAPA, {"status": "overdue"}, 409),
    edit("a closed action, reopened", CAPAS + "{done_shared}", CAPA, {"status": "open"}, 409),
    edit("a closed action, its notes", CAPAS + "{done_shared}", CAPA, {"verification_notes": "x"}, 409),
    edit("a closed action, its cause", CAPAS + "{done_shared}", CAPA, {"root_cause_category": "method"}, 409),
    noted(
        "a closed action, what it has",
        CAPAS + "{done_shared}",
        CAPA,
        {"verification_notes": "ok", "status": "completed"},
    ),
    edit("an action, a null date", CAPA_AT, CAPA, {"target_date": None}, 0, by="python"),
    *refusals("an action", CAPAS, "capa", CAPA, {"title": "x"}),
    dropped("an action", CAPA_AT, CAPA),
    dropped("an action, twice", CAPA_AT, CAPA, again=404),
    delete("a closed action", CAPAS + "{done_shared}", CAPA, 409),
]
CASES += WRITES_OF_PROJECTS

ACTIONS, INVESTIGATION_AT = ROOT + "corrective-actions/", INVESTIGATIONS + "{inv_shared}"
ENDED_AT = INVESTIGATIONS + "{ended_shared}"
ATTENDANCE_AT = ROOT + "toolbox-talks/{talk_shared}/attendance"
NEW_INVESTIGATION = {"incident_ref": "{incident_shared}", "started_at": "2026-03-04T08:30:00Z"}
NEW_ACTION = {"incident_id": "{incident_shared}", "description": "Netz"}


def investigation_of(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    if expect == 201 and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", made(INVESTIGATION))
    body = {**NEW_INVESTIGATION, **body}
    return write("POST", f"an investigation, {name}", INVESTIGATIONS, expect, body, **how)


def action_of(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    if expect == 201 and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", made(ACTION))
    return write("POST", f"an incident action, {name}", ACTIONS, expect, {**NEW_ACTION, **body}, **how)


def attendance(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    if expect == 200 and how.keys().isdisjoint(("again", "together", "alone")):
        how.setdefault("leaves", {**made(ATTENDANCE, len(body)), **changed(TALK)})
    return write("POST", f"attendance, {name}", how.pop("path", ATTENDANCE_AT), expect, body, **how)


def moves(name: str, path: str, table: str, expect: int = 200, **how: Any) -> Case:
    """A change of state, with its line in the history."""
    if expect == 200 and how.keys().isdisjoint(("together",)):
        how.setdefault("leaves", {**changed(table), **made(LOG)})
    return write("POST", name, path, expect, **how)


def ending(verb: str) -> list[Case]:
    at = INVESTIGATION_AT + "/" + verb
    return [
        moves(f"{verb}", at, INVESTIGATION, check=lambda body: body["completed_at"] is not None),
        moves(f"{verb}, ended already", ENDED_AT + "/" + verb, INVESTIGATION, 409),
        moves(f"{verb}, ended, German", ENDED_AT + "/" + verb, INVESTIGATION, 409, headers={"Accept-Language": "de"}),
        moves(f"{verb}, unknown", INVESTIGATIONS + UNKNOWN + "/" + verb, INVESTIGATION, 404),
        moves(f"{verb}, foreign", INVESTIGATIONS + "{inv_foreign}/" + verb, INVESTIGATION, 404, who="stranger"),
        moves(f"{verb}, twice", at, INVESTIGATION, again=409),
        moves(
            f"{verb}, at once",
            at,
            INVESTIGATION,
            0,
            together=4,
            statuses=(200, 409),
            python_repeats=True,
            leaves={**changed(INVESTIGATION), **made(LOG)},
        ),
    ]


WRITES_OF_INCIDENTS = [
    investigation_of(
        "the defaults", {}, check=lambda body: (body["method"], body["status"]) == ("5_whys", "in_progress")
    ),
    investigation_of(
        "every field",
        {
            "investigation_lead": None,
            "started_at": "2026-03-04T08:30:05.25+00:00",
            "method": "fishbone",
            "findings": " Ü ",
            "recommendations": "r",
            "status": "completed",
            "report_url": "https://example.org/r.pdf",
        },
    ),
    investigation_of("an incident that is not there", {"incident_ref": UNKNOWN}),
    investigation_of("a foreign incident", {"incident_ref": "{incident_foreign}"}, 404, who="stranger"),
    investigation_of("a lead who is not there", {"investigation_lead": UNKNOWN}, 0, by="python", leaves=None),
    investigation_of("no time", {"started_at": None}, 422, by="python"),
    investigation_of("no such method", {"method": "x"}, 422, by="python"),
    investigation_of("another scheme", {"report_url": "javascript:x"}, 422, by="python"),
    investigation_of("sent twice", {}, again=201, leaves=made(INVESTIGATION, 2)),
    investigation_of("sent at once", {}, together=4, leaves=made(INVESTIGATION, 4)),
    edit(
        "an investigation, every field",
        INVESTIGATION_AT,
        INVESTIGATION,
        {
            "investigation_lead": None,
            "completed_at": "2026-03-05T10:00:00Z",
            "method": "swot",
            "findings": " f ",
            "recommendations": "r",
            "status": "in_progress",
            "report_url": None,
        },
    ),
    edit("an investigation, what it has", INVESTIGATION_AT, INVESTIGATION, {"findings": "Sturz"}),
    edit("an investigation, nothing", INVESTIGATION_AT, INVESTIGATION, {}),
    edit("an investigation, a null method", INVESTIGATION_AT, INVESTIGATION, {"method": None}, 0, by="python"),
    edit("a completed investigation, its text", ENDED_AT, INVESTIGATION, {"findings": "x"}, 409),
    edit(
        "a completed investigation, German",
        ENDED_AT,
        INVESTIGATION,
        {"findings": "x"},
        409,
        headers={"Accept-Language": "de"},
    ),
    edit("a completed investigation, reopened", ENDED_AT, INVESTIGATION, {"status": "in_progress"}),
    edit("an investigation, unknown", INVESTIGATIONS + UNKNOWN, INVESTIGATION, {"findings": "x"}, 404),
    edit(
        "an investigation, foreign",
        INVESTIGATIONS + "{inv_foreign}",
        INVESTIGATION,
        {"findings": "x"},
        404,
        who="stranger",
    ),
    edit("an investigation, at once", INVESTIGATION_AT, INVESTIGATION, {"findings": "x"}, together=4),
    *ending("complete"),
    *ending("abandon"),
    action_of("the defaults", {}, check=lambda body: (body["status"], body["due_date"]) == ("pending", None)),
    action_of(
        "every field",
        {"description": " d ", "assigned_to_user_id": None, "due_date": "2027-01-31", "status": "closed"},
        check=lambda body: body["status"] == "pending",
    ),
    action_of("an incident that is not there", {"incident_id": UNKNOWN}),
    action_of("a foreign incident", {"incident_id": "{incident_foreign}"}, 404, who="stranger"),
    action_of("no text", {"description": " "}, 422, by="python"),
    action_of("no such state", {"status": "x"}, 422, by="python"),
    action_of("sent twice", {}, again=201, leaves=made(ACTION, 2)),
    action_of("sent at once", {}, together=4, leaves=made(ACTION, 4)),
    attendance("one", [{"attendee_name": "Ada"}]),
    attendance(
        "every field",
        [
            {
                "attendee_name": "Bö",
                "attendee_company": "C",
                "attendee_role": "foreman",
                "signature_ref": "s",
                "signed_at": "2026-03-04T08:30:00Z",
                "attendance_status": "late",
            },
            {"attendee_name": "Cy", "attendee_company": None, "attendance_status": "absent"},
        ],
    ),
    attendance("nobody", [], leaves=changed(TALK)),
    attendance("no name", [{"attendee_name": ""}], 422, by="python"),
    attendance("no such role", [{"attendee_name": "a", "attendee_role": "boss"}], 422, by="python"),
    attendance("no list", {"attendee_name": "a"}, 422, by="python", leaves={}),
    attendance(
        "an unknown talk",
        [{"attendee_name": "a"}],
        404,
        path=ROOT + "toolbox-talks/" + UNKNOWN + "/attendance",
    ),
    attendance(
        "a foreign talk",
        [{"attendee_name": "a"}],
        404,
        path=ROOT + "toolbox-talks/{talk_foreign}/attendance",
        who="stranger",
    ),
    attendance("sent twice", [{"attendee_name": "a"}], again=200, leaves={**made(ATTENDANCE, 2), **changed(TALK, 2)}),
    # Python counts from the number it read, so of several at once it loses some.
    attendance(
        "sent at once",
        [{"attendee_name": "a"}],
        together=4,
        alone=(200, 200, 200, 200),
        leaves={**made(ATTENDANCE, 4), **changed(TALK)},
    ),
    moves("cancel an action", CAPA_AT + "/cancel", CAPA, check=lambda body: body["status"] == "cancelled"),
    moves("cancel a closed action", CAPAS + "{done_shared}/cancel", CAPA, 409),
    moves(
        "cancel a closed action, German",
        CAPAS + "{done_shared}/cancel",
        CAPA,
        409,
        headers={"Accept-Language": "de"},
    ),
    moves("cancel an unknown action", CAPAS + UNKNOWN + "/cancel", CAPA, 404),
    moves("cancel a foreign action", CAPAS + "{capa_foreign}/cancel", CAPA, 404, who="stranger"),
    moves("cancel an action, twice", CAPA_AT + "/cancel", CAPA, again=409),
    moves(
        "cancel an action, at once",
        CAPA_AT + "/cancel",
        CAPA,
        0,
        together=4,
        statuses=(200, 409),
        python_repeats=True,
        leaves={**changed(CAPA), **made(LOG)},
    ),
]
CASES += WRITES_OF_INCIDENTS

DELIVERY = "oe_integrations_delivery"
GERMAN = {"Accept-Language": "de"}


def heard(count: int = 1) -> dict[str, int]:
    """What the webhook of the comparison leaves for so many events."""
    return {**made(DELIVERY, count), **changed(DELIVERY, count)}


def told(name: str, path: str, table: str, body: Any = None, expect: int = 200, events: int = 1, **how: Any) -> Case:
    """A change of a record with the events it is heard as."""
    if expect == 200 and how.keys().isdisjoint(("again", "together")):
        how.setdefault("leaves", {**changed(table), **heard(events)})
    return write("POST", name, path, expect, body, **how)


def transition(
    verb: str, what: str, ready: str, wrong: str, table: str, body: Any = None, events: int = 1, logged: bool = False
) -> list[Case]:
    """What every change of state is asked. `ready` may take the step, `wrong` may not."""
    root = {JSA: ANALYSES, PTW: ROOT + "permits/", CAPA: CAPAS}[table]
    log = made(LOG) if logged else {}
    at, name = f"{root}{{{ready}_shared}}/{verb}", f"{verb} {what}"
    return [
        told(name, at, table, body, leaves={**changed(table), **log, **heard(events)}),
        told(f"{name}, wrong state", f"{root}{{{wrong}_shared}}/{verb}", table, body, 409),
        told(f"{name}, wrong state, German", f"{root}{{{wrong}_shared}}/{verb}", table, body, 409, headers=GERMAN),
        told(f"{name}, unknown", f"{root}{UNKNOWN}/{verb}", table, body, 404),
        told(f"{name}, foreign", f"{root}{{{ready}_foreign}}/{verb}", table, body, 404, who="stranger"),
        told(f"{name}, a viewer", at, table, body, 403, who="viewer", by="python"),
        told(f"{name}, twice", at, table, body, again=409, leaves={**changed(table), **log, **heard(events)}),
        told(
            f"{name}, at once",
            at,
            table,
            body,
            0,
            together=4,
            statuses=(200, 409),
            python_repeats=True,
            leaves={**changed(table), **log, **made(DELIVERY, events)},
        ),
    ]


PERMITS_AT = ROOT + "permits/"
WHYS_AT, EFFECT_AT = CAPA_AT + "/five-whys", CAPAS + "{done_shared}/effectiveness"
CLONE_AT = TEMPLATE_AT + "/clone"


def cloned(name: str, body: Any, expect: int = 201, path: str = CLONE_AT, **how: Any) -> Case:
    if expect == 201:
        how.setdefault("leaves", {**made(JSA), **heard()})
    base = {"project_id": "{shared}", "work_date": "2026-03-04"}
    return write("POST", f"a template cloned, {name}", path, expect, {**base, **body}, **how)


def effect(name: str, body: Any, notes: str, status: str = "completed") -> Case:
    return told(
        f"effectiveness, {name}",
        EFFECT_AT,
        CAPA,
        body,
        check=lambda answer: (answer["verification_notes"], answer["status"]) == (notes, status),
    )


WRITES_WITH_EVENTS = [
    *transition("submit", "an analysis", "draft", "jsa", JSA),
    *transition("approve", "an analysis", "review", "draft", JSA),
    *transition("approve", "a permit", "asked", "ptw", PTW, {}),
    *transition("activate", "a permit", "ready", "asked", PTW),
    *transition("close", "a permit", "ptw", "closed", PTW, {}, events=2),
    *transition("escalate", "an action", "capa", "done", CAPA, logged=True),
    *transition("complete", "an action", "capa", "done", CAPA, {}, events=3, logged=True),
    told(
        "approve a permit, conditions kept as sent",
        PERMITS_AT + "{asked_shared}/approve",
        PTW,
        {"conditions": " Wache \n"},
        check=lambda body: body["conditions"] == " Wache \n" and body["approved_at"] is not None,
    ),
    told(
        "approve a permit, null conditions",
        PERMITS_AT + "{asked_shared}/approve",
        PTW,
        {"conditions": None},
        422,
        by="python",
    ),
    told(
        "approve a permit, too long",
        PERMITS_AT + "{asked_shared}/approve",
        PTW,
        {"conditions": "x" * 5001},
        422,
        by="python",
    ),
    told("approve a permit asked for by another", PERMITS_AT + "{wish_of_ann}/approve", PTW, {}),
    told("approve a permit one asked for", PERMITS_AT + "{own_wish}/approve", PTW, {}, 409, by="python"),
    told("activate a suspended permit", PERMITS_AT + "{paused}/activate", PTW),
    told("activate with an approved analysis", PERMITS_AT + "{bound}/activate", PTW),
    told("activate with a draft analysis", PERMITS_AT + "{unbound}/activate", PTW, None, 409),
    told("activate without a supervisor", PERMITS_AT + "{locked}/activate", PTW, None, 409),
    told("activate without two things", PERMITS_AT + "{bare}/activate", PTW, None, 409, headers=GERMAN),
    told("activate after the time", PERMITS_AT + "{over}/activate", PTW, None, 409, by="python"),
    Case(
        "prerequisites of a lockout",
        PERMITS_AT + "{locked}/prerequisites",
        check=lambda body: body["prereqs_missing"] == ["prereq_supervisor_present"],
    ),
    told(
        "close a suspended permit, notes kept as sent",
        PERMITS_AT + "{suspended_shared}/close",
        PTW,
        {"closure_checklist_passed": True, "closure_notes": " ü "},
        events=2,
        check=lambda body: body["closure_checklist_passed"] and body["closure_notes"] == " ü ",
    ),
    told(
        "close a permit, not checked", PERMITS_AT + "{ptw_shared}/close", PTW, {"closure_checklist_passed": False}, 422
    ),
    told(
        "close a permit, null notes", PERMITS_AT + "{ptw_shared}/close", PTW, {"closure_notes": None}, 422, by="python"
    ),
    told(
        "escalate an action in progress",
        CAPAS + "{going}/escalate",
        CAPA,
        leaves={**changed(CAPA), **made(LOG), **heard()},
    ),
    told("escalate an overdue action", CAPAS + "{late}/escalate", CAPA, None, 409),
    told(
        "complete an overdue action, notes kept as sent",
        CAPAS + "{late}/complete",
        CAPA,
        {"verification_notes": " ok "},
        leaves={**changed(CAPA), **made(LOG), **heard(3)},
        check=lambda body: body["verification_notes"] == " ok " and body["completed_at"] is not None,
    ),
    told("complete a cancelled action", CAPAS + "{dropped}/complete", CAPA, {}, 409),
    told("complete an action, null notes", CAPA_AT + "/complete", CAPA, {"verification_notes": None}, 422, by="python"),
    told("whys, three", WHYS_AT, CAPA, {"steps": WHYS}, check=lambda body: body["five_whys"] == WHYS),
    told(
        "whys, ten with a cause",
        WHYS_AT,
        CAPA,
        {"steps": [{"why": f" w{at} ", "answer": "a", "more": 1} for at in range(10)], "root_cause_category": "method"},
        check=lambda body: body["five_whys"][0] == {"why": "w0", "answer": "a"},
    ),
    told(
        "whys of an incident, with the mirrored record and two notifications",
        CAPAS + "{from_incident}/five-whys",
        CAPA,
        {"steps": WHYS, "root_cause_category": "material"},
        who="lead",
        leaves={
            **changed(CAPA),
            **made("oe_qms_ncr"),
            **made("oe_notifications_notification", 2),
            **made(LOG),
            **heard(4),
        },
    ),
    told("whys, two", WHYS_AT, CAPA, {"steps": WHYS[:2]}, 422),
    told("whys, none", WHYS_AT, CAPA, {}, 422),
    told("whys, eleven", WHYS_AT, CAPA, {"steps": [WHYS[0]] * 11}, 422),
    told("whys, an empty answer", WHYS_AT, CAPA, {"steps": [{"why": "w", "answer": " "}] * 3}, 422, by="python"),
    told("whys, no such cause", WHYS_AT, CAPA, {"steps": WHYS, "root_cause_category": "x"}, 422, by="python"),
    told("whys of a completed action", CAPAS + "{done_shared}/five-whys", CAPA, {"steps": WHYS}, 409),
    told("whys of a cancelled action", CAPAS + "{dropped}/five-whys", CAPA, {"steps": WHYS}, 409, headers=GERMAN),
    told("whys, unknown", CAPAS + UNKNOWN + "/five-whys", CAPA, {"steps": WHYS}, 404),
    told("whys, foreign", CAPAS + "{capa_foreign}/five-whys", CAPA, {"steps": WHYS}, 404, who="stranger"),
    told("whys, a viewer", WHYS_AT, CAPA, {"steps": WHYS}, 403, who="viewer", by="python"),
    told("whys, twice", WHYS_AT, CAPA, {"steps": WHYS}, again=200, leaves={**changed(CAPA, 2), **heard(2)}),
    told("whys, at once", WHYS_AT, CAPA, {"steps": WHYS}, together=4, leaves={**changed(CAPA), **made(DELIVERY, 4)}),
    effect("the defaults", {}, "ok"),
    effect("with notes", {"notes": " gut "}, "ok\n[Effective: gut]"),
    effect("not effective", {"effective": False}, "ok\n[Effectiveness check failed]", "in_progress"),
    effect(
        "not effective, with notes",
        {"effective": False, "notes": "Riss"},
        "ok\n[Effectiveness check failed: Riss]",
        "in_progress",
    ),
    told("effectiveness of an open action", CAPA_AT + "/effectiveness", CAPA, {}, 409),
    told("effectiveness of an open action, German", CAPA_AT + "/effectiveness", CAPA, {}, 409, headers=GERMAN),
    told("effectiveness, null notes", EFFECT_AT, CAPA, {"notes": None}, 422, by="python"),
    told("effectiveness, unknown", CAPAS + UNKNOWN + "/effectiveness", CAPA, {}, 404),
    told("effectiveness, foreign", CAPAS + "{done_foreign}/effectiveness", CAPA, {}, 404, who="stranger"),
    told("effectiveness, a viewer", EFFECT_AT, CAPA, {}, 403, who="viewer", by="python"),
    told("not effective, twice", EFFECT_AT, CAPA, {"effective": False}, again=409, leaves={**changed(CAPA), **heard()}),
    told("effectiveness, at once", EFFECT_AT, CAPA, {}, together=4, leaves={**changed(CAPA), **made(DELIVERY, 4)}),
    cloned("the defaults", {}, check=lambda body: (body["risk_score"], body["status"]) == (1, "draft")),
    cloned("every field", {"location": " Achse B ", "prepared_by": None}, check=lambda b: b["location"] == "Achse B"),
    cloned("with scores", {}, path=TEMPLATES + "{scored}/clone", check=lambda body: body["risk_score"] == 15),
    cloned("a level that is a word", {}, path=TEMPLATES + "{odd}/clone", by="python"),
    cloned("a day that is none", {"work_date": "2026-02-30"}, check=lambda body: body["work_date"] == "2026-02-30"),
    cloned("no date", {"work_date": "4.3.2026"}, 422, by="python"),
    cloned("inactive", {}, 400, path=TEMPLATES + "{retired}/clone"),
    cloned("inactive, German", {}, 400, path=TEMPLATES + "{retired}/clone", headers=GERMAN),
    cloned("unknown", {}, 404, path=TEMPLATES + UNKNOWN + "/clone"),
    cloned("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    cloned("a viewer", {}, 403, who="viewer", by="python"),
    cloned("twice", {}, again=201, leaves={**made(JSA, 2), **heard(2)}),
    cloned("at once", {}, together=4, leaves={**made(JSA, 4), **made(DELIVERY, 4)}),
]
CASES += WRITES_WITH_EVENTS

EMPTY = [
    Case(f"no {what}", f"{ROOT}{what}/?project_id={{shared}}", check=found(0))
    for what in ("audits", "capas", "jsa", "permits", "toolbox-talks", "investigations")
] + [Case(f"no {what}", ROOT + what + "/", check=found(0)) for what in ("certifications", "ppe-issues")]


# A create answers its lists as they were written, not in the order jsonb keeps.
MIXED = [{"zz": 1, "a": "ü"}]
CASES += [
    a_template("hazards in the order sent", {**NEW_TEMPLATE, "hazards": MIXED}),
    edit("a template, hazards in the order sent", TEMPLATE_AT, TEMPLATE, {"hazards": MIXED}),
    analysis("hazards in the order of the schema", {"hazards": [{"likelihood": 2, "hazard": "x", "step": "1"}]}),
    noted(
        "an analysis, hazards in the order of the schema", ANALYSIS_AT, JSA, {"hazards": [{"hazard": "x", "step": "1"}]}
    ),
]
CASES += [
    Case("actions without a project", ACTIONS, check=lambda body: body == []),
    Case("actions of a project", ACTIONS + "?project_id={shared}"),
    Case("actions of a project by state", ACTIONS + "?project_id={shared}&status=pending&limit=2&offset=1"),
    Case("actions of one incident", ACTIONS + "?incident_id={incident_shared}"),
    Case("actions of an incident nobody has", ACTIONS + "?incident_id={nothing}", check=lambda body: body == []),
    Case("actions of somebody else's project", ACTIONS + "?project_id={shared}", who="stranger", expect=404),
    Case("too many actions", ACTIONS + "?limit=201", expect=422, by="python"),
]
