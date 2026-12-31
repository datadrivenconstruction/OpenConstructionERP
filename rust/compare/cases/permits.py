"""Applications to the authorities and the register of conditions, with what each caller may do."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import catalogues
from kit import Case, World

TABLES = [
    "oe_permits_condition_discharge",
    "oe_permits_condition_evidence",
    "oe_permits_condition",
    "oe_permits_permit",
    "oe_permits_application",
    "oe_permits_requirement",
    "oe_permits_roadmap",
    *catalogues.TABLES,
]
CHANGES = "/api/v1/permits/catalogues/{}/diff"
OWN = "9e4a0000-0000-4000-8099-00000000000{}"
BASE = {"/api/v1/permits/catalogues/{catalogue_id}/diff": CHANGES.format(OWN.format(1)) + "?from=1&to=2"}
API = "/api/v1/permits/projects/"
SHARED = API + "{shared}/"
MINE = API + "{mine}/"
NOBODY = "00000000-0000-4000-8000-000000000000"
LARGE = [
    MINE + "applications",
    MINE + "conditions",
    MINE + "conditions?limit=50",
    MINE + "conditions/{condition_id_mine}",
]
STATES = [
    "open",
    "evidence_submitted",
    "discharge_applied",
    "discharged",
    "in_compliance",
    "breach",
    "not_triggered",
    "waived",
    "superseded",
]
STEPS = [
    "planned",
    "preparing",
    "internal_review",
    "submitted",
    "validated",
    "under_review",
    "info_requested",
    "decided",
    "withdrawn",
]


def at(minute: int) -> datetime:
    return datetime(2026, 1, 5, 8, 0, 0, 120 if minute % 2 else 0, tzinfo=UTC) + timedelta(minutes=minute)


async def seed(world: World) -> None:
    ann, ben, manager = world.people["ann"], world.people["ben"], world.people["manager"]
    await catalogues.seed(world, "permit_type", OWN)
    count = 0

    async def add(table: str, project: str, **values: Any) -> str:
        nonlocal count
        count += 1
        return await world.add(table, project_id=world.projects[project], **{"created_at": at(count), **values})

    async def roadmap(project: str, internal_review: bool) -> str:
        fields = {"catalogue_source": "shipped", "catalogue_id": "neutral", "catalogue_version": 1, "jurisdiction": ""}
        fields |= {"status": "draft", "roadmap_area_code": "", "conditions_area_code": "", "escalation_days": 7}
        fields |= {"buffer_days": 14, "consumed_change_request_ids": "[]", "internal_review": internal_review}
        await add("oe_permits_roadmap", project, **fields)
        return await requirement(project)

    async def requirement(project: str) -> str:
        fields = {"permit_type_code": "building", "title": "", "applicable": True, "applicability_rationale": ""}
        fields |= {"applicant_role": "owner", "applicant_source": "catalogue", "applicant_rationale": ""}
        fields |= {"applicant_party": "", "clock_variant": "", "governance_area_code": "", "conflict_accepted": False}
        return await add("oe_permits_requirement", project, **fields, proposed_from_route="", sort_order=0)

    async def application(project: str, of: str, attempt: int, **values: Any) -> str:
        fields = {"kind": "new", "discharges_condition_ids": "[]", "applicant_role": "", "applicant_source": ""}
        fields |= {"authority_name": "", "authority_reference": "", "review_cycle_ids": "[]", "status": "planned"}
        fields |= {"requirement_id": of, "attempt": attempt, "appeal_note": "", **values}
        return await add("oe_permits_application", project, **fields)

    async def permit(project: str, of: str, **values: Any) -> str:
        number = f"{count:012}"
        fields = {"application_id": NOBODY, "decision_id": "00000000-0000-4000-8000-" + number, "scope": "full"}
        fields |= {"permit_type_code": "building", "status": "in_force", "reference": "", "revocable": False}
        return await add("oe_permits_permit", project, requirement_id=of, security_currency="", **fields | values)

    async def condition(project: str, of: str, number: str, **values: Any) -> str:
        fields = {"text": f"Auflage {number}", "text_hash": "", "kind": "obligation", "national_kind": ""}
        fields |= {"trigger": "before_start", "stage_ref": "", "event_text": "", "topic": "other", "purpose": ""}
        fields |= {"responsible_party": "", "requires_authority_approval": False, "evidence_required": ""}
        fields |= {"status": "open", "source": "manual", "text_span": "", "source_passage": "", "confirmed": True}
        fields |= {"breach_ref_kind": "", "breach_note": "", "number": number, "permit_id": of, **values}
        return await add("oe_permits_condition", project, **fields)

    async def evidence(project: str, of: str, **values: Any) -> str:
        fields = {"kind": "photo", "ref_id": "", "content_hash": "", "note": "", "condition_id": of, **values}
        return await add("oe_permits_condition_evidence", project, **fields)

    async def revision(title: str, code: str) -> str:
        container = await world.add(
            "oe_cde_container",
            project_id=world.projects["mine"],
            container_code=f"PERMIT-{count}-{code}",
            title=title,
            cde_state="wip",
            metadata="{}",
        )
        return await world.add(
            "oe_cde_revision",
            container_id=container,
            revision_code=code,
            revision_number=1,
            is_preliminary=False,
            file_name="n.pdf",
            status="draft",
            metadata="{}",
        )

    kept = {}
    building = await roadmap("shared", True)
    for attempt, status in enumerate(STEPS, 1):
        await application("shared", building, attempt, status=status)
    other = await requirement("shared")
    await application(
        "shared",
        other,
        1,
        kind="discharge_of_conditions",
        parent_permit_id=NOBODY,
        discharges_condition_ids=f'["{NOBODY}"]',
        applicant_role="contractor",
        applicant_source="roadmap",
        authority_name="Bauaufsicht „Mitte“",
        authority_reference="BA-1",
        submitted_at=date(2026, 1, 2),
        received_at=date(2026, 1, 3),
        validated_at=date(2026, 1, 4),
        review_cycle_ids='["c-1", "c-2"]',
        submission_id=NOBODY,
        cde_container_id=NOBODY,
        approval_instance_id=NOBODY,
        status="submitted",
        appeal_note="",
    )
    first = await permit("shared", building, reference="B-2026/1")
    second = await permit("shared", other, permit_type_code="water", status="superseded")
    for number, status in enumerate(STATES):
        await condition("shared", second, f"S{number}", status=status, trigger="ongoing", topic="noise")
        await condition("shared", second, f"T{number}", status=status, owner_user_id=ann, due_date=date(2026, 5, 31))
    full = await condition(
        "shared",
        first,
        "1.10",
        text="Baustelle sichern\nvor Beginn",
        kind="suspensive",
        national_kind="aufschiebende Bedingung",
        trigger="before_occupation",
        stage_ref="A",
        event_text="Abnahme",
        due_date=date(2026, 6, 1),
        topic="fire",
        purpose="restoration",
        owner_user_id=manager,
        evidence_submitted_by=ben,
        responsible_party="Bau AG",
        requires_authority_approval=True,
        evidence_required="Protokoll",
        requirement_id=NOBODY,
        hse_override=False,
        status="evidence_submitted",
        source="ai",
        confidence="0.9000",
        text_span="10-20",
        source_passage="…",
        gate_condition_id=NOBODY,
        original_id=NOBODY,
        breach_ref_kind="ncr",
        breach_ref_id=NOBODY,
        breach_note="x",
    )
    await condition("shared", first, "2", confirmed=False, source="ai", confidence="0.0000", due_date=date(2026, 1, 1))
    checked = await condition("shared", first, "3", status="evidence_submitted", owner_user_id=ben)
    looked = await condition("shared", first, "4", owner_user_id=ben, hse_override=True, trigger="")
    known = await revision("Prüfbericht", "P01")
    # The document belongs to another project, so its title stays out.
    await evidence("shared", full, kind="cde_revision", ref_id=known, added_by=ann, content_hash="c" * 64, note="ok")
    await evidence("shared", full, kind="cde_revision", ref_id="lost", added_by=ann)
    await evidence("shared", full, kind="link", ref_id=known)
    await evidence("shared", checked, kind="link", ref_id="https://example.com/a", added_by=manager)
    await evidence("shared", looked, kind="cde_revision", ref_id=known.upper())
    snapshot = '[{"kind": "link", "ref_id": "z", "added_at": null}]'
    await add(
        "oe_permits_condition_discharge",
        "shared",
        condition_id=checked,
        mode="self_certified",
        decided_by=manager,
        discharge_application_id=NOBODY,
        verifier_user_id=manager,
        discharged_on=date(2026, 3, 1),
        document_revision_id=NOBODY,
        note="„gut“",
        evidence_snapshot=snapshot,
        carried_from_id=NOBODY,
    )
    fields = {"mode": "not_triggered", "discharged_on": date(2026, 2, 1), "note": "", "evidence_snapshot": "[]"}
    await add("oe_permits_condition_discharge", "shared", condition_id=checked, **fields)
    kept |= {"shared": full, "checked": checked, "looked": looked}
    for project in ("own", "company", "archived", "foreign"):
        needed = await roadmap(project, False)
        for attempt, status in enumerate(STEPS, 1):
            await application(project, needed, attempt, status=status)
        kept[project] = await condition(project, await permit(project, needed), "1")
        await evidence(project, kept[project])
    needed = await roadmap("mine", False)
    many = await permit("mine", needed)
    for number in range(min(world.scale, 5000)):
        await application("mine", needed, number + 1, status=STEPS[number % 9])
        row = await condition("mine", many, f"{number:05}", status=STATES[number % 9], due_date=date(2026, 5, 1))
        await evidence("mine", row, added_by=ann)
        kept["mine"] = row
    titled = await condition("mine", many, "with a document")
    await evidence("mine", titled, kind="cde_revision", ref_id=known)
    await evidence("mine", titled, kind="cde_revision", ref_id=await revision("", "P02"), added_by=ann)
    await evidence("mine", titled, kind="link", ref_id=known, added_by=ann)
    kept["titled"] = titled
    world.objects |= {f"condition_id_{name}": row for name, row in kept.items()}
    standing = {"shared": first, "closed": second}
    for project in ("own", "mine", "company", "archived", "foreign"):
        standing[project] = await world.db.fetchval(
            "SELECT id FROM oe_permits_permit WHERE project_id = $1 ORDER BY created_at LIMIT 1",
            world.projects[project],
        )
    standing["halted"] = await permit("shared", building, status="suspended", security_amount=Decimal("1500.5"))
    standing["lapsed"] = await permit("shared", building, status="lapsed", valid_until=date(2026, 9, 1))
    world.objects |= {f"permit_id_{name}": row for name, row in standing.items()}


DAY = "conditions?today=2026-06-01"
EMPTY = [
    Case("no applications", SHARED + "applications", check=lambda body: body["items"] == [] and body["limit"] == 0),
    Case("no conditions", SHARED + "conditions", check=lambda body: body["total"] == 0),
]
CASES = [
    Case("applications", SHARED + "applications", check=lambda body: body["total"] == 10),
    Case("applications, viewer", SHARED + "applications", who="viewer"),
    Case("applications, manager", SHARED + "applications", who="manager"),
    Case("applications, admin", SHARED + "applications", who="admin"),
    Case("applications without an internal review", API + "{own}/applications", who="lead"),
    Case("applications of nothing", SHARED + "applications?requirement_id=" + NOBODY, check=lambda b: b["total"] == 0),
    Case("applications of no requirement", SHARED + "applications?requirement_id=x", expect=422, by="python"),
    Case("applications, stranger", SHARED + "applications", who="stranger", expect=404),
    Case("conditions", SHARED + DAY, check=lambda body: body["total"] == 21),
    Case("conditions today", SHARED + "conditions", check=lambda body: body["total"] == 21),
    Case("conditions, viewer", SHARED + DAY, who="viewer"),
    Case("conditions, manager", SHARED + DAY, who="manager"),
    Case("conditions with proposals", SHARED + DAY + "&include_proposals=true", check=lambda body: body["total"] == 22),
    Case("conditions, a page", SHARED + DAY + "&offset=2&limit=3", check=lambda b: len(b["items"]) == b["limit"] == 3),
    Case("conditions past the end", SHARED + DAY + "&offset=50", check=lambda body: body["items"] == []),
    Case("conditions past the end by page", SHARED + DAY + "&offset=50&limit=5", check=lambda body: body["limit"] == 5),
    Case("conditions before the start", SHARED + DAY + "&view=before_start"),
    Case("conditions before occupation", SHARED + DAY + "&view=before_occupation", check=lambda b: b["total"] == 1),
    Case("conditions on safety", SHARED + DAY + "&view=ongoing_hse"),
    Case("conditions overdue by view", SHARED + DAY + "&view=overdue", check=lambda body: body["total"] == 4),
    Case("conditions of mine", SHARED + DAY + "&view=mine", check=lambda body: body["total"] == 8),
    Case("conditions by an unknown view", SHARED + DAY + "&view=all", expect=422, by="python"),
    Case("conditions not overdue", SHARED + DAY + "&overdue=false", check=lambda body: body["total"] == 17),
    Case("conditions on safety by flag", SHARED + DAY + "&hse=true&state=open"),
    Case("conditions by two texts", SHARED + DAY + "&trigger=ongoing&topic=noise", check=lambda b: b["total"] == 9),
    Case("conditions without a trigger", SHARED + DAY + "&trigger=", check=lambda body: body["total"] == 1),
    Case("conditions of an owner", SHARED + DAY + "&owner_user_id=" + NOBODY, check=lambda body: body["total"] == 0),
    Case("conditions on no day", SHARED + "conditions?today=soon", expect=422, by="python"),
    Case("conditions, too many", SHARED + "conditions?limit=1001", expect=422, by="python"),
    Case("conditions, stranger", SHARED + "conditions", who="stranger", expect=404),
    Case(
        "one condition",
        SHARED + "conditions/{condition_id_shared}",
        check=lambda body: (
            [row["ref_title"] for row in body["evidence"]] == [None, None, None] and body["confidence"] == "0.9000"
        ),
    ),
    Case(
        "a condition with documents",
        MINE + "conditions/{condition_id_titled}",
        check=lambda body: [row["ref_title"] for row in body["evidence"]] == ["Prüfbericht", None, "Prüfbericht"],
    ),
    Case("one condition, its owner", SHARED + "conditions/{condition_id_shared}", who="manager"),
    Case(
        "a discharged condition",
        SHARED + "conditions/{condition_id_checked}",
        check=lambda b: len(b["discharges"]) == 2,
    ),
    Case("a discharged condition, manager", SHARED + "conditions/{condition_id_checked}", who="manager"),
    Case("a discharged condition, viewer", SHARED + "conditions/{condition_id_checked}", who="viewer"),
    Case("a reference spelled otherwise", SHARED + "conditions/{condition_id_looked}", by="python"),
    Case("a condition of another project", SHARED + "conditions/{condition_id_own}", expect=404, by="python"),
    Case("no condition", SHARED + "conditions/" + NOBODY, expect=404, by="python"),
    Case("one condition, stranger", SHARED + "conditions/{condition_id_shared}", who="stranger", expect=404),
]
CASES += [
    *catalogues.changed(CHANGES, OWN, "permit_types", "condition_kinds"),
    catalogues.another_kind(CHANGES, OWN),
    Case("changes without the permission", CHANGES.format(OWN.format(1)) + "?from=1&to=2", who="nobody", expect=403),
]

PERMITS = SHARED + "permits/"
BODY = {"POST " + API + "{project_id}/permits/{permit_id}/transition": {"target": "suspended"}}


def move(name: str, permit: str, target: str, expect: int = 200, **more: Any) -> Case:
    body = {"target": target} | more.pop("body", {})
    return Case(name, PERMITS + permit + "/transition", "manager", method="POST", body=body, expect=expect, **more)


ONCE = {"UPDATE oe_permits_permit": 1}
CASES += [
    move("suspend with a reason", "{permit_id_shared}", "suspended", body={"reason": " Baustopp „Nord“ "}),
    move("suspend without a reason", "{permit_id_shared}", "suspended", body={"reason": "  "}),
    move("revoke", "{permit_id_shared}", "revoked"),
    move("expire", "{permit_id_shared}", "expired"),
    move("lapse", "{permit_id_shared}", "lapsed"),
    move("lift a suspension", "{permit_id_halted}", "in_force"),
    move("revoke a suspended one", "{permit_id_halted}", "revoked"),
    move("a lapsed one back without a decision", "{permit_id_lapsed}", "in_force", 422, by="python"),
    move("a superseded one", "{permit_id_closed}", "suspended", 409, by="python"),
    move("to where it is", "{permit_id_shared}", "in_force", 409, by="python"),
    move("to a status that is none", "{permit_id_shared}", "superseded", 422, by="python"),
    move("with a field too many", "{permit_id_shared}", "revoked", 422, body={"note": "x"}, by="python"),
    move("a permit of another project", "{permit_id_own}", "revoked", 404, by="python"),
    move("no permit", NOBODY, "revoked", 404, by="python"),
    move("suspend twice", "{permit_id_shared}", "suspended", again=409),
    move("suspend four at once", "{permit_id_shared}", "suspended", together=4, statuses=(200, 409)),
]

BOOKS = "/api/v1/permits/catalogues"
CASES[:0] = [
    Case("permit type catalogues", BOOKS, check=lambda b: b["total"] == len(b["items"])),
    Case("permit type catalogues, a role without the permission", BOOKS, who="nobody", expect=403),
    Case("the neutral catalogue", BOOKS + "/shipped/neutral", check=lambda b: b["id"] == "neutral"),
    Case("a catalogue that is none", BOOKS + "/shipped/no-such", expect=404, by="python"),
]
