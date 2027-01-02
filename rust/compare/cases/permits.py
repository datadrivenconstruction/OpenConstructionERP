"""Applications to the authorities and the register of conditions, with what each caller may do."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import catalogues
from kit import Case, Reader, World, for_project

TABLES = [
    "oe_permits_condition_discharge",
    "oe_permits_condition_evidence",
    "oe_permits_condition",
    "oe_permits_permit",
    "oe_permits_application",
    "oe_permits_requirement",
    "oe_permits_roadmap",
    "oe_project_route_assessment",
    "oe_approval_routes_route",
    "oe_requirements_item",
    "oe_requirements_set",
    "oe_governance_document",
    "oe_governance_area",
    "oe_governance_gate",
    "oe_governance_model",
    *catalogues.TABLES,
]
CHANGES = "/api/v1/permits/catalogues/{}/diff"
OWN = "9e4a0000-0000-4000-8099-00000000000{}"
BASE = {"/api/v1/permits/catalogues/{catalogue_id}/diff": CHANGES.format(OWN.format(1)) + "?from=1&to=2"}
#: A catalogue belongs to its author.
# Python writes the state of a condition before who sent its evidence.
IN_STEPS = {
    "POST /api/v1/permits/projects/{project_id}/conditions/{condition_id}/submit-evidence",
    "POST /api/v1/permits/projects/{project_id}/permits/{permit_id}/interruption",
    "POST /api/v1/permits/projects/{project_id}/applications/{application_id}/decision",
    "PUT /api/v1/permits/projects/{project_id}/roadmap",
    "POST /api/v1/permits/projects/{project_id}/decisions/{decision_id}/correct",
}
#: Python tries the delivery of its events well after the answer.
LATE_EVENTS = {"POST /api/v1/permits/projects/{project_id}/conditions/escalate"}
READERS = dict.fromkeys(
    ("/api/v1/permits/catalogues/{catalogue_id}", "/api/v1/permits/catalogues/{catalogue_id}/diff"),
    Reader(("ann",), refused=404, admin=False, by="rust"),
) | {
    "PATCH /api/v1/permits/catalogues/{catalogue_id}": Reader((), refused=404, by="rust"),
    # Nobody is responsible for this requirement, so only who holds permits.manage may change it.
    "PATCH /api/v1/permits/projects/{project_id}/requirements/{requirement_id}": Reader(
        ("superuser", "manager", "lead", "clerk", "stranger")
    ),
}
API = "/api/v1/permits/projects/"
PROJECTS = ("shared", "own", "company", "archived", "foreign")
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
    sound = {"id": "d_sound", "version": 1, "labels": {"en": "Own"}}
    await catalogues.add(world, OWN.format(6), "ann", "permit_type", "d_sound", draft=sound, versions=(catalogues.OLD,))
    written = {"id": "e_admin", "version": 1, "labels": {"en": "Admin"}}
    await catalogues.add(world, OWN.format(7), "admin", "permit_type", "e_admin", draft=written)
    await catalogues.add(world, OWN.format(8), "admin", "permit_type", "f_retired", draft=written, state="retired")
    model = {"catalogue_source": "shipped", "catalogue_id": "neutral", "catalogue_version": 1}
    await world.fill("oe_governance_model", project_id=world.projects["own"], **model)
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

    async def requirement(project: str, **values: Any) -> str:
        fields = {"permit_type_code": "building_permit", "title": "", "applicable": True, "applicability_rationale": ""}
        fields |= {"applicant_role": "owner", "applicant_source": "catalogue", "applicant_rationale": ""}
        fields |= {"applicant_party": "", "clock_variant": "", "governance_area_code": "", "conflict_accepted": False}
        fields |= {"proposed_from_route": "", "sort_order": 0, **values}
        return await add("oe_permits_requirement", project, **fields)

    async def application(project: str, of: str, attempt: int, **values: Any) -> str:
        fields = {"kind": "new", "discharges_condition_ids": "[]", "applicant_role": "", "applicant_source": ""}
        fields |= {"authority_name": "", "authority_reference": "", "review_cycle_ids": "[]", "status": "planned"}
        fields |= {"requirement_id": of, "attempt": attempt, "appeal_note": "", **values}
        return await add("oe_permits_application", project, **fields)

    async def permit(project: str, of: str, **values: Any) -> str:
        number = f"{count:012}"
        fields = {"application_id": NOBODY, "decision_id": "00000000-0000-4000-8000-" + number, "scope": "full"}
        fields |= {"permit_type_code": "building_permit", "status": "in_force", "reference": "", "revocable": False}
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
    filed = {}
    for attempt, status in enumerate(STEPS, 1):
        filed[f"{status}_shared"] = await application("shared", building, attempt, status=status)
    other = await requirement("shared")
    filed["discharge"] = await application(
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
    second = await permit("shared", other, permit_type_code="water_permit", status="superseded")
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
            filed[f"{status}_{project}"] = await application(project, needed, attempt, status=status)
        kept[project] = await condition(project, await permit(project, needed), "1")
        await evidence(project, kept[project])
    needed = await roadmap("mine", False)
    many = await permit(
        "mine",
        needed,
        start_notified_at=date(2026, 2, 1),
        paused_since=date(2026, 3, 1),
        valid_until=date(2026, 9, 30),
    )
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
    # Records every write can work on: an open ongoing condition with a piece of evidence, and a proposal.
    for project in ("shared", "own", "company", "archived", "foreign"):
        work = await condition(project, standing[project], "W1", trigger="ongoing")
        world.objects[f"work_id_{project}"] = work
        world.objects[f"piece_id_{project}"] = await evidence(project, work)
        draft_of = await condition(project, standing[project], "W2", confirmed=False, source="ai_extracted")
        world.objects[f"draft_id_{project}"] = draft_of
        world.objects[f"assignee_{project}"] = world.people["admin"]
        world.objects[f"free_id_{project}"] = await requirement(project)
        about = {"application_id": filed[f"decided_{project}"], "outcome": "granted", "conditions_pending": True}
        world.objects[f"follows_id_{project}"] = await world.fill(
            "oe_permits_decision", project_id=world.projects[project], **about, revision=1, scope_activity_ids="[]"
        )
        paused = {"start_notified_at": date(2026, 2, 1), "paused_since": date(2026, 3, 1)}
        world.objects[f"rest_id_{project}"] = await permit(project, await requirement(project), **paused)
        works = {"start_notified_at": date(2026, 2, 1)}
        world.objects[f"works_id_{project}"] = await permit(project, await requirement(project), **works)
        world.objects[f"push_id_{project}"] = await requirement(project, needed_by_date=date(2027, 1, 15))
    world.objects |= {"before_id": await requirement("shared"), "busy_id": building}
    world.objects["waits_id"] = await requirement("shared")
    for project in ("shared", "own", "company", "archived", "foreign"):
        found = {"work_type": "new_build", "criteria": "{}", "determined_route": "full_permit", "status": "confirmed"}
        world.objects[f"assessed_id_{project}"] = await world.fill(
            "oe_project_route_assessment", project_id=world.projects[project], **found, metadata="{}"
        )
    for key, kind in (("usable_id", "permit_application"), ("foreign_kind_id", "invoice")):
        about = {"project_id": world.projects["shared"], "name": key, "target_kind": kind, "is_active": True}
        world.objects[key] = await world.fill("oe_approval_routes_route", **about)
    edge = {"requirement_id": world.objects["waits_id"], "depends_on_id": world.objects["before_id"]}
    await add("oe_permits_requirement_dependency", "shared", **edge, dep_type="submitted")
    world.objects |= {f"filed_{name}": row for name, row in filed.items()}
    for project in ("shared", "own", "company", "archived", "foreign"):
        world.objects[f"application_id_{project}"] = filed[f"submitted_{project}"]


DAY = "conditions?today=2026-06-01"
EMPTY = [
    Case("no roadmap", SHARED + "roadmap", expect=404),
    Case("no roadmap, German", SHARED + "roadmap", headers={"Accept-Language": "de"}, expect=404),
    Case("no permits", SHARED + "permits", check=lambda body: body["items"] == [] and body["limit"] == 0),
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
    Case("conditions", SHARED + DAY, check=lambda body: body["total"] == 22),
    Case("conditions today", SHARED + "conditions", check=lambda body: body["total"] == 22),
    Case("conditions, viewer", SHARED + DAY, who="viewer"),
    Case("conditions, manager", SHARED + DAY, who="manager"),
    Case("conditions with proposals", SHARED + DAY + "&include_proposals=true", check=lambda body: body["total"] == 24),
    Case("conditions, a page", SHARED + DAY + "&offset=2&limit=3", check=lambda b: len(b["items"]) == b["limit"] == 3),
    Case("conditions past the end", SHARED + DAY + "&offset=50", check=lambda body: body["items"] == []),
    Case("conditions past the end by page", SHARED + DAY + "&offset=50&limit=5", check=lambda body: body["limit"] == 5),
    Case("conditions before the start", SHARED + DAY + "&view=before_start"),
    Case("conditions before occupation", SHARED + DAY + "&view=before_occupation", check=lambda b: b["total"] == 1),
    Case("conditions on safety", SHARED + DAY + "&view=ongoing_hse"),
    Case("conditions overdue by view", SHARED + DAY + "&view=overdue", check=lambda body: body["total"] == 4),
    Case("conditions of mine", SHARED + DAY + "&view=mine", check=lambda body: body["total"] == 8),
    Case("conditions by an unknown view", SHARED + DAY + "&view=all", expect=422, by="python"),
    Case("conditions not overdue", SHARED + DAY + "&overdue=false", check=lambda body: body["total"] == 18),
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


def document(status: str, read_only: bool, container: str | None) -> Any:
    """The register that hosts permits, in the phase model of the project "own"."""

    async def change(world: World) -> None:
        project = world.projects["own"]
        await world.db.execute("DELETE FROM oe_governance_document WHERE project_id = $1", project)
        await world.db.execute("DELETE FROM oe_governance_area WHERE project_id = $1", project)
        area = await world.fill("oe_governance_area", project_id=project, code="scope")
        await world.fill(
            "oe_governance_document",
            project_id=project,
            area_id=area,
            doc_type="approval_conditions_register",
            required_at_gates="[]",
            status=status,
            read_only=read_only,
            container_id=container,
        )

    return change


async def gate(world: World) -> None:
    fields = {"catalogue_id": "neutral", "code": "strategy_to_brief", "status": "open"}
    await world.fill("oe_governance_gate", project_id=world.projects["own"], **fields)


def publishes(reason: str | None, state: str = "draft") -> Any:
    def check(body: dict[str, Any]) -> bool:
        return body["can"]["publish_frame_document"]["reason"] == reason and body["state"] == state

    return check


ROADMAP, OWNED = SHARED + "roadmap", API + "{own}/roadmap"
CASES += [
    Case("roadmap", ROADMAP, check=lambda body: body["state"] == "draft" and not body["gates_in_use"]),
    Case("roadmap, viewer", ROADMAP, who="viewer"),
    Case("roadmap, manager", ROADMAP, who="manager", check=publishes("frame_document_not_found")),
    Case("roadmap, stranger", ROADMAP, who="stranger", expect=404),
    Case("roadmap, a role without the permission", ROADMAP, who="nobody", expect=403),
    Case("a model without the register", OWNED, who="lead", check=lambda body: not body["gates_in_use"]),
    Case("a model with a gate", OWNED, who="lead", before=gate, check=lambda body: body["gates_in_use"]),
    Case(
        "a register without a container",
        OWNED,
        who="lead",
        before=document("draft", False, None),
        check=publishes("frame_document_without_container"),
    ),
    Case(
        "a register that is read only",
        OWNED,
        who="lead",
        before=document("draft", True, NOBODY),
        check=publishes("frame_document_read_only"),
    ),
    Case(
        "a binding register",
        OWNED,
        who="lead",
        before=document("binding", False, NOBODY),
        check=publishes(None, "agreed"),
    ),
]

REGISTER = SHARED + "permits"
CASES += [
    Case("permits", REGISTER + "?today=2026-01-01", check=lambda body: body["total"] == 6),
    Case("permits today", REGISTER),
    Case("permits, viewer", REGISTER + "?today=2026-01-01", who="viewer"),
    Case("permits, manager", REGISTER + "?today=2026-01-01", who="manager"),
    Case("permits, admin", REGISTER + "?today=2026-01-01", who="admin"),
    *[Case(f"permits on {day}", REGISTER + f"?today={day}") for day in ("2026-06-10", "2026-08-05", "2026-08-25")],
    Case("permits after the lapse", REGISTER + "?today=2026-09-05"),
    Case("a started and interrupted permit", MINE + "permits?today=2026-09-01"),
    Case("permits of no day", REGISTER + "?today=soon", expect=422, by="python"),
    Case("permits, stranger", REGISTER, who="stranger", expect=404),
    Case("permits, a role without the permission", REGISTER, who="nobody", expect=403),
]


def own(number: int) -> str:
    return BOOKS + "/" + OWN.format(number)


def draft(name: str, body: dict[str, Any], expect: int = 201, **more: Any) -> Case:
    return Case(name, BOOKS, "admin", method="POST", body=body, expect=expect, **more)


def change(name: str, number: int, body: dict[str, Any], expect: int = 200, **more: Any) -> Case:
    more.setdefault("who", "admin")
    return Case(name, own(number), method="PATCH", body=body, expect=expect, **more)


ADDED = {"INSERT oe_governance_catalogue": 1}
EDITED = {"UPDATE oe_governance_catalogue": 1}
COPY = {"code": "site_copy", "name": "Copy", "based_on_source": "shipped", "based_on_id": "neutral"}
CASES += [
    Case("an own catalogue", own(6), check=lambda body: body["validation_errors"] == []),
    Case("an own catalogue with errors", own(1), by="python"),
    Case("somebody else's catalogue", own(4), expect=404),
    Case("a catalogue of another kind", own(5), expect=404),
    Case("an own catalogue of somebody else, admin", own(6), who="admin", expect=404),
    Case("no own catalogue", BOOKS + "/" + NOBODY, expect=404),
    Case("an own catalogue, a role without the permission", own(6), who="nobody", expect=403),
    draft("a new catalogue", {"code": "site_new", "name": " Neu «Ü» "}, leaves=ADDED),
    draft("a copy of a shipped one", COPY, leaves=ADDED),
    draft("a copy of a version that is gone", COPY | {"code": "x1", "based_on_version": 99}, 0, by="python"),
    draft("a copy of nothing", COPY | {"code": "x2", "based_on_id": "no-such"}, 0, by="python"),
    draft("a code that is taken", {"code": "e_admin", "name": "Again"}, 409, by="python"),
    draft("a code with a space", {"code": "a b", "name": "n"}, 422, by="python"),
    draft("a field too many", {"code": "x3", "name": "n", "state": "published"}, 422, by="python"),
    draft("the same catalogue twice", {"code": "site_twice", "name": "n"}, again=409, leaves=ADDED),
    draft(
        "four of one code at once",
        {"code": "site_race", "name": "n"},
        together=4,
        statuses=(201, 409),
        leaves=ADDED,
    ),
    Case("a new catalogue, manager", BOOKS, "manager", method="POST", body=COPY, expect=403),
    change("rename a draft", 7, {"name": "Renamed"}, leaves=EDITED),
    change(
        "a new body",
        7,
        {"body": {"version": 1, "id": "other", "labels": {"de": "Neu"}}},
        leaves=EDITED,
        check=lambda body: body["draft_body"]["id"] == "e_admin",
    ),
    change("a body with errors", 7, {"body": {"version": 1}}, by="python", leaves=EDITED),
    change("rename a retired one", 8, {"name": "n"}, 409, by="python"),
    change("rename somebody else's", 6, {"name": "n"}, 404),
    change("rename one that is none", 9, {"name": "n"}, 404),
    change("rename, manager", 7, {"name": "n"}, 403, who="manager"),
    change("rename four at once", 7, {"name": "Together"}, together=4, leaves=EDITED, python_repeats=True),
]


# ── the writes of a condition ──────────────────────────────────────────

ONE = API + "{project_id}/conditions/"
OF_PERMIT = API + "{project_id}/permits/{permit_id}/"
PROPOSAL = {"number": "P1", "text": "Lärm messen", "kind": "obligation", "confidence": "0.8"}
WRITES_OF_A_CONDITION = {
    "POST " + OF_PERMIT + "conditions": (None, {"number": "9.9", "text": "Neu", "kind": "obligation"}),
    "POST " + OF_PERMIT + "condition-proposals": (None, {"proposals": [PROPOSAL]}),
    "POST " + ONE + "assign": (ONE + "assign", {"condition_ids": ["{work_id}"], "owner_user_id": "{assignee}"}),
    "PATCH " + ONE + "{condition_id}": (ONE + "{work_id}", {"responsible_party": "Bau AG"}),
    "POST " + ONE + "{condition_id}/evidence": (ONE + "{work_id}/evidence", {"kind": "photo", "ref_id": "p-1"}),
    "DELETE " + ONE + "{condition_id}/evidence/{evidence_id}": (ONE + "{work_id}/evidence/{piece_id}", None),
    "POST " + ONE + "{condition_id}/submit-evidence": (ONE + "{work_id}/submit-evidence", None),
    "POST " + ONE + "{condition_id}/discharge": (ONE + "{work_id}/discharge", {"mode": "not_triggered"}),
    "POST " + ONE + "{condition_id}/breach": (ONE + "{work_id}/breach", {"note": "Zaun fehlt"}),
    "POST " + ONE + "{condition_id}/in-compliance": (ONE + "{work_id}/in-compliance", {"note": "ok"}),
    "POST " + ONE + "{condition_id}/confirm": (ONE + "{draft_id}/confirm", {"accept": True}),
}
RECORDS = {key: path for key, (path, _) in WRITES_OF_A_CONDITION.items() if path}
BODY |= {key: body for key, (_, body) in WRITES_OF_A_CONDITION.items() if body}


def write(
    name: str, path: str, body: Any = None, expect: int = 200, who: str = "manager", method: str = "POST", **more: Any
) -> Case:
    return Case(name, SHARED + path, who, method=method, body=body, expect=expect, **more)


WORK, FULL, CHECKED = (
    "conditions/{work_id_shared}",
    "conditions/{condition_id_shared}",
    "conditions/{condition_id_checked}",
)
DRAFT, ON_PERMIT = "conditions/{draft_id_shared}", "permits/{permit_id_shared}/"
NEW = {
    "number": " 7.1 ",
    "text": "  Zaun  stellen\n",
    "kind": "suspensive",
    "national_kind": "Auflage",
    "trigger": "by_date",
    "due_date": "2026-09-01",
    "stage_ref": "A",
    "event_text": "Abnahme",
    "topic": "noise",
    "purpose": "security",
    "owner_user_id": "{assignee_shared}",
    "responsible_party": "Bau AG",
    "requires_authority_approval": True,
    "evidence_required": "Foto",
    "hse_relevant": False,
}
PLAIN = {"number": "7.2", "text": "Neu", "kind": "information"}
CASES += [
    write("enter a condition", ON_PERMIT + "conditions", NEW, 201),
    write("enter a condition with the defaults", ON_PERMIT + "conditions", PLAIN, 201),
    write("enter it twice", ON_PERMIT + "conditions", PLAIN, 201, again=409),
    write("enter it four at once", ON_PERMIT + "conditions", PLAIN, 201, together=4, statuses=(201, 409)),
    write("a number that is taken", ON_PERMIT + "conditions", PLAIN | {"number": "1.10"}, 409, by="python"),
    write("by date without a date", ON_PERMIT + "conditions", PLAIN | {"trigger": "by_date"}, 422, by="python"),
    write("a gate condition", ON_PERMIT + "conditions", PLAIN | {"gate_condition_id": NOBODY}, 404, by="python"),
    write("an owner from outside", ON_PERMIT + "conditions", PLAIN | {"owner_user_id": NOBODY}, 422, by="python"),
    write("a condition on no permit", f"permits/{NOBODY}/conditions", PLAIN, 404, by="python"),
    write("a condition by an editor", ON_PERMIT + "conditions", PLAIN, 403, "ann"),
    write(
        "propose two", ON_PERMIT + "condition-proposals", {"proposals": [PROPOSAL, PROPOSAL | {"number": "P2"}]}, 201
    ),
    write(
        "propose without a confidence",
        ON_PERMIT + "condition-proposals",
        {"proposals": [PLAIN]},
        422,
        by="python",
    ),
    write(
        "propose more than certain",
        ON_PERMIT + "condition-proposals",
        {"proposals": [PROPOSAL | {"confidence": "1.1"}]},
        422,
        by="python",
    ),
    write("propose nothing", ON_PERMIT + "condition-proposals", {"proposals": []}, 422, by="python"),
    write("accept a proposal", DRAFT + "/confirm", {"accept": True}, again=409),
    write("reject a proposal", DRAFT + "/confirm", {"accept": False}),
    write("confirm what is confirmed", WORK + "/confirm", {"accept": True}, 409, by="python"),
    write("change a condition", WORK, {"text": " Neu ", "due_date": "2026-10-01", "topic": "fire"}, method="PATCH"),
    write("change the owner", WORK, {"owner_user_id": "{assignee_shared}"}, method="PATCH"),
    write("clear the owner", CHECKED, {"owner_user_id": None}, 409, method="PATCH", by="python"),
    write("change nothing", WORK, {}, method="PATCH", leaves={"INSERT oe_activity_log": 1}),
    write("clear a kind", WORK, {"kind": None}, 422, method="PATCH", by="python"),
    write("a gate field by an editor", WORK, {"kind": "suspensive"}, 403, "ann", method="PATCH", by="python"),
    write("a text that is frozen", CHECKED, {"text": "x"}, 409, method="PATCH", by="python"),
    write("change somebody else's", CHECKED, {"responsible_party": "x"}, 403, "ann", method="PATCH", by="python"),
    write("change one of another project", "conditions/{work_id_own}", {}, 404, method="PATCH", by="python"),
    write(
        "assign two",
        "conditions/assign",
        {"condition_ids": ["{work_id_shared}", "{draft_id_shared}"], "owner_user_id": "{assignee_shared}"},
    ),
    write(
        "assign a condition that is none",
        "conditions/assign",
        {"condition_ids": [NOBODY], "owner_user_id": "{assignee_shared}"},
        404,
        by="python",
    ),
    write("evidence with a note", WORK + "/evidence", {"kind": "report", "note": " Protokoll "}, 201),
    write("evidence that says nothing", WORK + "/evidence", {"kind": "photo"}, 422, by="python"),
    write("a link without a record", WORK + "/evidence", {"kind": "inspection"}, 422, by="python"),
    write("a link to nothing", WORK + "/evidence", {"kind": "inspection", "ref_id": NOBODY}, 404, by="python"),
    write("remove evidence", WORK + "/evidence/{piece_id_shared}", None, 204, method="DELETE", again=404),
    write("remove the last evidence", CHECKED + "/evidence/" + NOBODY, None, 404, method="DELETE", by="python"),
    write("submit the evidence", WORK + "/submit-evidence", again=409),
    write("submit what is submitted", CHECKED + "/submit-evidence", None, 409, by="python"),
    write(
        "certify",
        CHECKED + "/discharge",
        {"mode": "self_certified", "note": " gut ", "on_date": "2026-05-01"},
        who="admin",
    ),
    write("certify as the owner", CHECKED + "/discharge", {"mode": "self_certified"}, 403, "ben", by="python"),
    write("not triggered", WORK + "/discharge", {"mode": "not_triggered"}),
    write("waived without a document", WORK + "/discharge", {"mode": "waived_by_authority"}, 422, by="python"),
    write("discharged without application", WORK + "/discharge", {"mode": "authority_discharged"}, 422, by="python"),
    write(
        "discharged in the future",
        WORK + "/discharge",
        {"mode": "not_triggered", "on_date": "2099-01-01"},
        422,
        by="python",
    ),
    write("a breach", WORK + "/breach", {"note": ""}),
    write("a breach of an owned one", "conditions/{condition_id_mine}/breach", {}, 404, by="python"),
    write("a breach of a record that is none", WORK + "/breach", {"ref_kind": "inspection"}, 422, by="python"),
    write("a breach of what is not ongoing", FULL + "/breach", {}, 422, by="python"),
    write("back in compliance", WORK + "/in-compliance", {"note": " ok "}),
    write("comply twice", WORK + "/in-compliance", {}, again=409),
]


# Notices of work and the requirements of a roadmap that nothing binds.
NEEDED = API + "{project_id}/requirements/"
FREE, WAITS = "requirements/{free_id_shared}", "requirements/{waits_id}"
RECORDS |= {
    "POST " + OF_PERMIT + "resumption": API + "{project_id}/permits/{rest_id}/resumption",
    "PUT " + NEEDED + "{requirement_id}/dependencies": NEEDED + "{free_id}/dependencies",
    "DELETE " + NEEDED + "{requirement_id}": NEEDED + "{free_id}",
}
BODY |= {
    "POST " + OF_PERMIT + "start-notice": {"on_date": "2026-03-02"},
    "POST " + OF_PERMIT + "resumption": {"on_date": "2026-03-02"},
    "PUT " + NEEDED + "{requirement_id}/dependencies": {"dependencies": []},
}


def worked(started: str | None, paused: str | None = None, ends: str | None = "2026-12-01") -> Any:
    days = [day and date.fromisoformat(day) for day in (started, paused, ends)]

    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_permits_permit SET start_notified_at = $2, paused_since = $3, valid_until = $4 WHERE id = $1",
            world.objects["permit_id_shared"],
            *days,
        )

    return change


async def bound(world: World) -> None:
    project = world.projects["shared"]
    await world.db.execute("UPDATE oe_permits_roadmap SET status = 'agreed' WHERE project_id = $1", project)


def waits(name: str, rows: Any, expect: int = 200, where: str = FREE, **more: Any) -> Case:
    return write(name, where + "/dependencies", {"dependencies": rows}, expect, method="PUT", **more)


def drop(name: str, where: str, expect: int = 204, **more: Any) -> Case:
    return write(name, where, None, expect, method="DELETE", **more)


START, RESUME = ON_PERMIT + "start-notice", ON_PERMIT + "resumption"
LOGGED = {"INSERT oe_activity_log": 1}
PAUSED = worked("2026-02-01", "2026-03-01")
EDGE = "oe_permits_requirement_dependency"
CASES += [
    write(
        "work starts",
        START,
        {"on_date": "2026-03-02"},
        before=worked(None),
        check=lambda b: b["start_notified_at"] == "2026-03-02" and b["valid_until"] is None,
        leaves=ONCE | LOGGED,
    ),
    write("work starts twice", START, {"on_date": "2026-03-02"}, again=409),
    write("work starts some day", START, {"on_date": "2099-01-01"}, 422, by="python"),
    write("work starts on no day", START, {}, 422, by="python"),
    write(
        "work starts under a suspended permit",
        "permits/{permit_id_halted}/start-notice",
        {"on_date": "2026-03-02"},
        409,
        by="python",
    ),
    write(
        "work starts without a permit", f"permits/{NOBODY}/start-notice", {"on_date": "2026-03-02"}, 404, by="python"
    ),
    write("work starts, no right", START, {"on_date": "2026-03-02"}, 403, who="viewer"),
    write(
        "work goes on",
        RESUME,
        {"on_date": "2026-03-01"},
        before=PAUSED,
        check=lambda b: b["paused_since"] is None and b["valid_until"] is None,
        leaves=ONCE | LOGGED,
    ),
    write("work goes on today", RESUME, {}, before=PAUSED, leaves=ONCE | LOGGED),
    write("work goes on before it stopped", RESUME, {"on_date": "2026-02-28"}, 422, before=PAUSED, by="python"),
    write("work goes on that never stopped", RESUME, {}, 409, before=worked("2026-02-01"), by="python"),
    write("work goes on, no right", RESUME, {}, 403, who="viewer", before=PAUSED),
    waits(
        "wait for two",
        [{"depends_on_id": "{before_id}"}, {"depends_on_id": "{waits_id}", "on": "submitted"}],
        check=lambda b: [row["on"] for row in b["items"]] == ["granted", "submitted"] and b["total"] == 2,
        leaves={f"INSERT {EDGE}": 2} | LOGGED,
    ),
    waits(
        "wait for another",
        [{"depends_on_id": "{free_id_shared}"}],
        where=WAITS,
        leaves={f"DELETE {EDGE}": 1, f"INSERT {EDGE}": 1} | LOGGED,
    ),
    waits("wait for nothing", [], where=WAITS, check=lambda b: b["limit"] == 0, leaves={f"DELETE {EDGE}": 1} | LOGGED),
    waits("wait for itself", [{"depends_on_id": "{free_id_shared}"}], 422, by="python"),
    waits("wait in a circle", [{"depends_on_id": "{waits_id}"}], 422, where="requirements/{before_id}", by="python"),
    waits("wait twice for one", [{"depends_on_id": "{before_id}"}] * 2, 422, by="python"),
    waits("wait for one of another project", [{"depends_on_id": "{free_id_own}"}], 404, by="python"),
    waits("wait in another way", [{"depends_on_id": "{before_id}", "on": "asked"}], 422, by="python"),
    waits("wait, a bound roadmap", [], before=bound, by="python"),
    waits("wait, no right", [], 403, who="viewer"),
    drop("take out a requirement", FREE, leaves={"DELETE oe_permits_requirement": 1} | LOGGED),
    drop("take out a requirement twice", FREE, again=404),
    drop("take out a requirement with applications", "requirements/{busy_id}", 409, by="python"),
    drop("take out no requirement", f"requirements/{NOBODY}", 404, by="python"),
    drop("take out by no change request", FREE + "?change_request_id=x", 422, by="python"),
    drop("take out a requirement, no right", FREE, 403, who="viewer"),
]


# ── the life of an application ─────────────────────────────────────────

ROUTE, CYCLE, PACKAGE, PAPER, NOTICE, WORKS = (f"9e4a0000-0000-4000-8098-00000000000{number}" for number in range(1, 7))
#: A programme of its own for every project.
PLANS = {name: f"9e4a0000-0000-4000-8097-00000000000{number}" for number, name in enumerate(PROJECTS, 1)}
FILED = API + "{project_id}/applications/"
RECORDS |= {
    "PATCH " + FILED + "{application_id}": FILED + "{filed_preparing}",
    "POST " + FILED + "{application_id}/transition": FILED + "{filed_preparing}/transition",
}
BODY |= {
    "PATCH " + FILED + "{application_id}": {"authority_reference": "BA-7"},
    "POST " + FILED + "{application_id}/transition": {"target": "withdrawn"},
}
STEPPED = {"UPDATE oe_permits_application": 1} | LOGGED


async def arrive(world: World) -> None:
    """What an application can name: a review cycle, a submission and a container, and the release route."""
    shared = {"project_id": world.projects["shared"]}
    await world.fill("oe_review_authority_cycle", id=CYCLE, **shared, status="approved")
    profile = await world.fill("oe_authority_submission_profile", id=PACKAGE, name="Permits")
    await world.fill("oe_authority_submission_submission", id=PACKAGE, **shared, profile_id=profile)
    await world.fill("oe_cde_container", id=PAPER, **shared, container_code="PERMIT-FILE", cde_state="wip")
    kind = {"target_kind": "permit_application", "is_active": True}
    await world.fill("oe_approval_routes_route", id=ROUTE, **shared, name="Freigabe", **kind)
    await world.fill("oe_approval_routes_step", route_id=ROUTE, ordinal=1, mode="all")
    await world.fill("oe_cde_revision", id=NOTICE, container_id=PAPER, revision_code="P01", revision_number=1)
    # Newer than what other modules plan in the same projects.
    newest = datetime(2035, 1, 1, tzinfo=UTC)
    for name, plan in PLANS.items():
        about = {"project_id": world.projects[name], "name": "Permits", "status": "draft", "created_at": newest}
        await world.fill("oe_schedule_schedule", id=plan, **about)
    days = {"start_date": "2026-10-05", "end_date": "2026-10-09", "late_start": "2026-10-05", "wbs_code": "1"}
    lists = {"dependencies": "[]", "resources": "[]", "boq_position_ids": "[]"}
    about = {"name": "Rohbau", "status": "not_started", "activity_type": "task", "progress_pct": "0", **days, **lists}
    await world.fill("oe_schedule_activity", id=WORKS, schedule_id=PLANS["shared"], **about)


async def leave(world: World) -> None:
    for table, key in (
        ("oe_schedule_activity", WORKS),
        *(("oe_schedule_schedule", plan) for plan in PLANS.values()),
        ("oe_cde_revision", NOTICE),
        ("oe_approval_routes_route", ROUTE),
        ("oe_cde_container", PAPER),
        ("oe_authority_submission_submission", PACKAGE),
        ("oe_authority_submission_profile", PACKAGE),
        ("oe_review_authority_cycle", CYCLE),
    ):
        await world.db.execute(f"DELETE FROM {table} WHERE id = $1", key)


def filed(status: str, /, **columns: Any) -> Any:
    """The application of this status in the project "shared", with other values behind it."""

    async def change(world: World) -> None:
        sets = ", ".join(f"{name} = ${number}" for number, name in enumerate(columns, 2))
        key = world.objects[f"filed_{status}"]
        await world.db.execute(f"UPDATE oe_permits_application SET {sets} WHERE id = $1", key, *columns.values())

    return change


def patch(name: str, body: Any, expect: int = 200, which: str = "{filed_preparing_shared}", **more: Any) -> Case:
    return write(name, "applications/" + which, body, expect, method="PATCH", **more)


def go(name: str, which: str, target: str, expect: int = 200, where: str = SHARED, **more: Any) -> Case:
    who = more.pop("who", "manager" if where == SHARED else "lead")
    body = {"target": target} | more.pop("body", {})
    path = where + "applications/" + which + "/transition"
    return Case(name, path, who, method="POST", body=body, expect=expect, **more)


async def routed(world: World) -> None:
    project = world.projects["shared"]
    await world.db.execute("UPDATE oe_permits_roadmap SET approval_route_id = $2 WHERE project_id = $1", project, ROUTE)


def released(status: str) -> Any:
    """An application under internal review, whose approval stands like this."""

    async def change(world: World) -> None:
        key = world.objects["filed_internal_review_shared"]
        await world.db.execute("DELETE FROM oe_approval_routes_instance WHERE route_id = $1", ROUTE)
        about = {"target_kind": "permit_application", "target_id": key, "started_by": world.people["ann"]}
        run = await world.fill("oe_approval_routes_instance", route_id=ROUTE, **about, status=status)
        await filed("internal_review_shared", approval_instance_id=run)(world)

    return change


def depends(on: str, status: str | None, outcome: str | None = None, permit: bool = False) -> Any:
    """The requirement of the applications waits for another one, which has come this far."""

    async def change(world: World) -> None:
        project, other = world.projects["shared"], world.objects["before_id"]
        edge = {"requirement_id": world.objects["busy_id"], "depends_on_id": other, "dep_type": on}
        await world.fill("oe_permits_requirement_dependency", project_id=project, **edge)
        if status is None:
            return
        lists = {"discharges_condition_ids": "[]", "review_cycle_ids": "[]"}
        about = {"project_id": project, "requirement_id": other}
        filing = await world.fill("oe_permits_application", **about, kind="new", attempt=1, status=status, **lists)
        if outcome is not None:
            granted = {"application_id": filing, "outcome": outcome, "revision": 1}
            await world.fill("oe_permits_decision", project_id=project, **granted)
        if permit:
            await world.fill("oe_permits_permit", **about, application_id=filing, decision_id=CYCLE, status="in_force")

    return change


def speaks(status: str, conditions: str) -> Any:
    """The discharge application names two conditions, which stand like this."""

    async def change(world: World) -> None:
        keys = [world.objects["condition_id_looked"], world.objects["condition_id_checked"]]
        named = "[" + ", ".join(f'"{key}"' for key in keys) + "]"
        await filed("discharge", status=status, discharges_condition_ids=named, approval_instance_id=None)(world)
        await world.db.execute("UPDATE oe_permits_condition SET status = $2 WHERE id = ANY($1)", keys, conditions)

    return change


RELEASED = "{filed_internal_review_shared}"
CASES += [
    patch(
        "a filing with all of it",
        {
            "authority_name": " Bauaufsicht „Süd“ ",
            "authority_reference": "BA-7",
            "submitted_at": "2026-02-01",
            "received_at": "2026-02-02",
            "validated_at": None,
            "review_cycle_ids": [CYCLE],
            "submission_id": PACKAGE,
            "cde_container_id": PAPER,
            "appeal_note": "",
        },
        check=lambda b: b["authority_name"] == "Bauaufsicht „Süd“" and b["review_cycle_ids"] == [CYCLE],
        leaves=STEPPED,
    ),
    patch("a filing with nothing new", {}, leaves=LOGGED),
    patch("a filing without its links", {"submission_id": None, "review_cycle_ids": []}, which="{filed_discharge}"),
    patch("an appeal against a decision", {"appeal_note": "Widerspruch"}, which="{filed_decided_shared}"),
    patch("a decided filing", {"authority_name": "x"}, 409, which="{filed_decided_shared}", by="python"),
    patch("a filing received some day", {"received_at": "2099-01-01"}, 422, by="python"),
    patch("a filing with a foreign cycle", {"review_cycle_ids": [NOBODY]}, 404, by="python"),
    patch("a filing with no submission", {"submission_id": NOBODY}, 404, by="python"),
    patch("a filing without a name", {"authority_name": None}, 422, by="python"),
    patch("a filing with a field too many", {"status": "decided"}, 422, by="python"),
    patch("a filing of another project", {}, 404, which="{filed_preparing_own}", by="python"),
    patch("no filing", {}, 404, which=NOBODY, by="python"),
    patch("a filing, no right", {"authority_name": "x"}, 403, who="viewer"),
    go("prepare", "{filed_planned_shared}", "preparing", leaves=STEPPED),
    go("prepare, an editor", "{filed_planned_shared}", "preparing", who="ann", body={"reason": " los "}),
    go("ask for the release", "{filed_preparing_shared}", "internal_review", leaves=STEPPED),
    go(
        "ask for the release on a route",
        "{filed_preparing_shared}",
        "internal_review",
        before=routed,
        check=lambda b: b["state"] == "internal_review" and b["approval_instance_id"] is not None,
    ),
    go("release without a route", RELEASED, "submitted", check=lambda b: b["submitted_at"] == b["received_at"]),
    go("release without a route, an editor", RELEASED, "submitted", 403, who="ann", by="python"),
    go("release what is approved", RELEASED, "submitted", who="ann", before=released("approved")),
    go("release what still runs", RELEASED, "submitted", 409, before=released("pending"), by="python"),
    go("send back", RELEASED, "preparing", body={"reason": "Plan fehlt"}),
    go("file past the release", "{filed_preparing_shared}", "submitted", 409, by="python"),
    go(
        "file on a day",
        "{filed_preparing_own}",
        "submitted",
        where=API + "{own}/",
        body={"on_date": "2026-03-02"},
        check=lambda b: b["submitted_at"] == b["received_at"] == "2026-03-02",
    ),
    go("review without a release", "{filed_preparing_own}", "internal_review", 409, where=API + "{own}/", by="python"),
    go("file before another", RELEASED, "submitted", 422, before=depends("submitted", "preparing"), by="python"),
    go("file after another is filed", RELEASED, "submitted", before=depends("submitted", "validated")),
    go("file before a grant", RELEASED, "submitted", 422, before=depends("granted", "validated"), by="python"),
    go("file after a grant", RELEASED, "submitted", before=depends("granted", "decided", "granted", True)),
    go(
        "file after a grant without a permit",
        RELEASED,
        "submitted",
        422,
        before=depends("granted", "decided", "granted"),
        by="python",
    ),
    go("complete", "{filed_submitted_shared}", "validated", body={"on_date": "2026-03-02"}, leaves=STEPPED),
    go("review begins", "{filed_validated_shared}", "under_review"),
    go("questions", "{filed_under_review_shared}", "info_requested"),
    go("answers", "{filed_info_requested_shared}", "under_review"),
    go("withdraw", "{filed_submitted_shared}", "withdrawn", body={"reason": "Neuplanung"}, again=409),
    go("withdraw a decided one", "{filed_decided_shared}", "withdrawn", 409, by="python"),
    go("withdraw four at once", "{filed_submitted_shared}", "withdrawn", together=4, statuses=(200, 409)),
    go("ask for a discharge", "{filed_discharge}", "submitted", before=speaks("internal_review", "open")),
    go(
        "ask for a discharge with proof",
        "{filed_discharge}",
        "submitted",
        before=speaks("internal_review", "evidence_submitted"),
    ),
    go(
        "ask no longer for a discharge",
        "{filed_discharge}",
        "withdrawn",
        before=speaks("submitted", "discharge_applied"),
    ),
    go("decide by hand", "{filed_submitted_shared}", "decided", 422, by="python"),
    go("complete some day", "{filed_submitted_shared}", "validated", 422, body={"on_date": "2099-01-01"}, by="python"),
    go("a step of no application", NOBODY, "withdrawn", 404, by="python"),
    go("a step of another project", "{filed_submitted_own}", "withdrawn", 404, by="python"),
    go("a step, no right", "{filed_submitted_shared}", "withdrawn", 403, who="viewer"),
]


def late(owner: str | None, hse: bool = False, paused: str | None = None) -> Any:
    """The project "own" with one overdue condition, an area with this owner and a permit that ran out."""

    async def change(world: World) -> None:
        project, lead = world.projects["own"], world.people["lead"]
        await world.db.execute("DELETE FROM oe_governance_area WHERE project_id = $1", project)
        person = world.people[owner] if owner else None
        await world.fill(
            "oe_governance_area", project_id=project, code="cost" if hse else "scope", owner_user_id=person
        )
        code = "cost" if hse else ""
        await world.db.execute(
            "UPDATE oe_permits_roadmap SET conditions_area_code = $2 WHERE project_id = $1", project, code
        )
        await world.db.execute(
            "UPDATE oe_permits_condition SET due_date = $2, owner_user_id = $3, topic = $4 WHERE id = $1",
            world.objects["condition_id_own"],
            date(2026, 2, 1),
            lead,
            "noise" if hse else "design",
        )
        await world.db.execute(
            "UPDATE oe_permits_permit SET valid_until = $2, start_notified_at = $3, paused_since = $4 WHERE id = $1",
            world.objects["permit_id_own"],
            date(2026, 2, 1),
            paused and date(2026, 1, 1),
            paused and date.fromisoformat(paused),
        )

    return change


def sweep(name: str, where: str = API + "{own}/", who: str = "lead", expect: int = 200, **more: Any) -> Case:
    return Case(name, where + "conditions/escalate", who, method="POST", expect=expect, **more)


def swept(**counts: int) -> Any:
    found = {"notified": 0, "escalated": 0, "unescalated": 0, "lapsed": 0} | counts
    return lambda body: {name: len(rows) for name, rows in body.items()} == found


CASES += [
    sweep(
        "overdue, to the owner of the area",
        before=late("manager"),
        check=swept(notified=1, escalated=1, lapsed=1),
        again=200,
    ),
    sweep("overdue, on noise", before=late("ann", hse=True), check=swept(notified=1, escalated=1, lapsed=1)),
    sweep("overdue, an area without an owner", before=late(None), check=swept(notified=1, unescalated=1, lapsed=1)),
    sweep(
        "overdue, work that stopped",
        before=late("manager", paused="2026-01-15"),
        check=swept(notified=1, escalated=1, lapsed=1),
    ),
    sweep("nothing overdue", check=swept(), leaves={}),
    sweep("overdue without stage gates", SHARED, "manager", check=swept(notified=5, unescalated=5)),
    sweep("overdue, no right", SHARED, "ann", 403),
    sweep("overdue, stranger", SHARED, "stranger", 404),
]


# ── what reads the types of the catalogue ──────────────────────────────

REQUIRED = API + "{project_id}/requirements"
RECORDS |= {
    "PATCH " + REQUIRED + "/{requirement_id}": REQUIRED + "/{free_id}",
    "POST " + FILED + "{application_id}/clock-events": FILED + "{filed_submitted}/clock-events",
    "POST " + OF_PERMIT + "interruption": API + "{project_id}/permits/{works_id}/interruption",
    "POST " + API + "{project_id}/decisions/{decision_id}/complete-register": API
    + "{project_id}/decisions/{follows_id}/complete-register",
}
BODY |= {
    "PATCH " + REQUIRED + "/{requirement_id}": {"title": "Bauantrag"},
    "POST " + API + "{project_id}/applications": {"requirement_id": "{free_id}"},
    "POST " + FILED + "{application_id}/clock-events": {"kind": "stop", "at": "2026-03-02"},
    "POST " + OF_PERMIT + "interruption": {"on_date": "2026-03-02"},
}
NEEDS = SHARED + "requirements"


def typed(catalogue: str, code: str, then: Any = None) -> Any:
    """The roadmap of "shared" on another catalogue, with its first requirement and permit of this type."""

    async def change(world: World) -> None:
        project = world.projects["shared"]
        await world.db.execute(
            "UPDATE oe_permits_roadmap SET catalogue_id = $2 WHERE project_id = $1", project, catalogue
        )
        for table, key in (("requirement", "busy_id"), ("permit", "permit_id_shared")):
            sql = f"UPDATE oe_permits_{table} SET permit_type_code = $2 WHERE id = $1"
            await world.db.execute(sql, world.objects[key], code)
        if then is not None:
            await then(world)

    return change


def needed(name: str, body: Any, expect: int = 200, which: str = "{free_id_shared}", **more: Any) -> Case:
    return write(name, "requirements/" + which, body, expect, method="PATCH", **more)


def answers(key: str) -> Any:
    """The requirement that nobody has filed for belongs to this person."""

    async def change(world: World) -> None:
        sql = "UPDATE oe_permits_requirement SET responsible_user_id = $2 WHERE id = $1"
        await world.db.execute(sql, world.objects["free_id_shared"], world.people[key])

    return change


async def done(world: World) -> None:
    """The applications of the first requirement are through, and its permit is in force."""
    sql = "UPDATE oe_permits_application SET status = 'decided' WHERE requirement_id = $1"
    await world.db.execute(sql, world.objects["busy_id"])
    await world.db.execute("DELETE FROM oe_permits_decision WHERE id = $1", world.objects["follows_id_shared"])
    newest = await world.db.fetchval(
        "SELECT id FROM oe_permits_application WHERE requirement_id = $1 ORDER BY attempt DESC LIMIT 1",
        world.objects["busy_id"],
    )
    about = {"application_id": newest, "outcome": "granted", "revision": 1, "scope_activity_ids": "[]"}
    await world.fill("oe_permits_decision", project_id=world.projects["shared"], **about)


def ticked(*kinds: str) -> Any:
    async def change(world: World) -> None:
        about = {"project_id": world.projects["shared"], "application_id": world.objects["filed_submitted_shared"]}
        for number, kind in enumerate(kinds, 1):
            await world.fill("oe_permits_clock_event", **about, kind=kind, event_date=date(2026, 2, number))

    return change


def tick(name: str, kind: str, expect: int = 201, which: str = "{filed_submitted_shared}", **more: Any) -> Case:
    body = {"kind": kind, "at": "2026-03-02"} | more.pop("body", {})
    return write(name, "applications/" + which + "/clock-events", body, expect, **more)


def apply(name: str, body: Any, expect: int = 201, **more: Any) -> Case:
    return write(name, "applications", body, expect, **more)


def follows(outcome: str, scope: str = "full", purposes: tuple[str, ...] = ()) -> Any:
    """The decision whose conditions follow has a permit with these conditions."""

    async def change(world: World) -> None:
        key, project = world.objects["follows_id_shared"], world.projects["shared"]
        await world.db.execute("UPDATE oe_permits_decision SET outcome = $2 WHERE id = $1", key, outcome)
        about = {"project_id": project, "requirement_id": world.objects["busy_id"], "decision_id": key}
        about |= {"application_id": world.objects["filed_decided_shared"], "status": "in_force", "scope": scope}
        permit = await world.fill("oe_permits_permit", **about, permit_type_code="building_permit")
        for number, purpose in enumerate(purposes):
            row = {"number": str(number), "kind": "obligation", "purpose": purpose, "status": "open"}
            await world.fill("oe_permits_condition", project_id=project, permit_id=permit, **row, confirmed=True)

    return change


def complete(name: str, expect: int = 200, which: str = "{follows_id_shared}", **more: Any) -> Case:
    return write(name, "decisions/" + which + "/complete-register", None, expect, **more)


EXTENDED = {"period": 2, "unit": "months", "reason": "Nachbarn"}
NEW_ONE = {"INSERT oe_permits_application": 1} | LOGGED
STOP = ON_PERMIT + "interruption"
CASES += [
    Case("requirements", NEEDS, check=lambda b: b["total"] == len(b["items"]) > 4 and b["items"][0]["can"]["edit"]),
    Case("requirements, manager", NEEDS, who="manager"),
    Case("requirements, viewer", NEEDS, who="viewer"),
    Case(
        "requirements with a grant",
        NEEDS,
        who="manager",
        before=typed("de", "baugenehmigung", done),
        check=lambda b: "granted" in [row["state"] for row in b["items"]],
    ),
    Case("requirements of a category", NEEDS + "?category=building", before=typed("de", "baugenehmigung")),
    Case("requirements of no category", NEEDS + "?category=", check=lambda b: b["total"] > 4),
    Case("requirements of an unknown category", NEEDS + "?category=x", check=lambda b: b["items"] == []),
    Case("requirements under stage gates", API + "{own}/requirements", who="lead"),
    Case(
        "requirements under a binding document",
        API + "{own}/requirements",
        who="lead",
        before=document("binding", False, None),
        check=lambda b: b["items"][0]["can"]["set_dependencies"]["change_request_required"],
    ),
    Case("requirements, stranger", NEEDS, who="stranger", expect=404),
    needed(
        "a requirement with more of it",
        {
            "title": " Bauantrag „Nord“ ",
            "applicant_role": "designer",
            "applicant_rationale": "Planer reicht ein",
            "planned_submit_date": "2026-05-01",
            "needed_by_date": None,
            "responsible_user_id": "{assignee_shared}",
            "governance_area_code": "scope",
        },
        check=lambda b: b["applicant_source"] == "override" and b["title"] == "Bauantrag „Nord“",
        leaves={"UPDATE oe_permits_requirement": 1} | LOGGED,
    ),
    needed("a requirement with nothing new", {}, leaves=LOGGED),
    needed("a requirement that does not apply", {"applicable": False, "applicability_rationale": "Bestand"}),
    needed("a requirement that does not apply, without a reason", {"applicable": False}, 422, by="python"),
    needed("a conflict accepted", {"conflict_accepted": True}),
    needed("a requirement, whoever is responsible", {"title": "x"}, who="ann", before=answers("ann")),
    needed("a requirement of somebody else", {"title": "x"}, 403, who="ann", by="python"),
    needed(
        "a conflict accepted by an editor",
        {"conflict_accepted": True},
        403,
        who="ann",
        before=answers("ann"),
        by="python",
    ),
    needed("a requirement already filed", {"applicable": False}, 409, which="{busy_id}", by="python"),
    needed("another applicant without a reason", {"applicant_role": "operator"}, 422, by="python"),
    needed("a requirement with no activity", {"needed_by_activity_id": NOBODY}, 404, by="python"),
    needed("a requirement with a stranger", {"responsible_user_id": NOBODY}, 422, by="python"),
    needed(
        "a requirement with a variant",
        {"clock_variant": "major"},
        which="{busy_id}",
        before=typed("uk_england", "full_planning_permission"),
    ),
    needed(
        "a requirement with no such variant",
        {"clock_variant": "minor"},
        422,
        which="{busy_id}",
        before=typed("uk_england", "full_planning_permission"),
        by="python",
    ),
    needed("a requirement without a title", {"title": None}, 422, by="python"),
    needed("no requirement", {}, 404, which=NOBODY, by="python"),
    needed("a requirement, no right", {}, 403, who="viewer"),
    apply("file", {"requirement_id": "{busy_id}"}, before=typed("de", "baugenehmigung", done), leaves=NEW_ONE),
    apply(
        "file while one is open",
        {"requirement_id": "{busy_id}"},
        409,
        before=typed("de", "baugenehmigung"),
        by="python",
    ),
    apply("file for a type that is none", {"requirement_id": "{busy_id}"}, 422, before=typed("de", "x"), by="python"),
    apply(
        "start early",
        {"requirement_id": "{busy_id}", "kind": "early_start", "authority_name": " Amt ", "review_cycle_ids": [CYCLE]},
        before=typed("de", "vorzeitiger_baubeginn"),
        check=lambda b: b["kind"] == "early_start" and b["attempt"] == 1 and b["authority_name"] == "Amt",
    ),
    apply(
        "start early on another type",
        {"requirement_id": "{busy_id}", "kind": "early_start"},
        422,
        before=typed("de", "baugenehmigung"),
        by="python",
    ),
    apply(
        "extend the validity",
        {
            "requirement_id": "{busy_id}",
            "kind": "extension_of_validity",
            "parent_permit_id": "{permit_id_lapsed}",
            "submission_id": PACKAGE,
            "cde_container_id": PAPER,
        },
        before=typed("de", "baugenehmigung"),
        check=lambda b: b["parent_permit_id"] is not None and b["submission_id"] == PACKAGE,
    ),
    apply(
        "extend the validity of nothing",
        {"requirement_id": "{busy_id}", "kind": "extension_of_validity"},
        404,
        before=typed("de", "baugenehmigung"),
        by="python",
    ),
    apply(
        "a variation",
        {"requirement_id": "{busy_id}", "kind": "variation", "parent_permit_id": "{permit_id_shared}"},
        before=typed("de", "baugenehmigung"),
        by="python",
    ),
    apply("file for no requirement", {"requirement_id": NOBODY}, 404, by="python"),
    apply("file for nothing", {}, 422, by="python"),
    apply("file, no right", {"requirement_id": "{busy_id}"}, 403, who="viewer"),
    tick("the clock stops", "stop", before=typed("de", "baugenehmigung"), check=lambda b: b["at"] == "2026-03-02"),
    tick("the clock stops, with a reason", "stop", body={"reason": " Statik "}, before=typed("de", "baugenehmigung")),
    tick("the clock stops twice", "stop", 422, before=typed("de", "baugenehmigung", ticked("stop")), by="python"),
    tick("the clock goes on", "resume", before=typed("de", "baugenehmigung", ticked("stop"))),
    tick(
        "the clock goes on that never stopped",
        "resume",
        which="{filed_info_requested_shared}",
        before=typed("de", "baugenehmigung"),
        expect=422,
        by="python",
    ),
    tick("the clock goes on that runs", "resume", 422, before=typed("de", "baugenehmigung"), by="python"),
    tick(
        "more time by agreement",
        "extension_agreed",
        body=EXTENDED,
        before=typed("uk_england", "full_planning_permission"),
        leaves={"INSERT oe_permits_clock_event": 1} | LOGGED,
    ),
    tick(
        "more time by the authority",
        "extension_by_authority",
        body=EXTENDED,
        before=typed("de", "bimschg_genehmigung"),
    ),
    tick(
        "more time than the law gives",
        "extension_by_authority",
        422,
        body=EXTENDED | {"period": 4},
        before=typed("de", "bimschg_genehmigung"),
        by="python",
    ),
    tick(
        "more time by the authority twice",
        "extension_by_authority",
        422,
        body=EXTENDED,
        before=typed("de", "bimschg_genehmigung", ticked("extension_by_authority")),
        by="python",
    ),
    tick(
        "more time where none is given",
        "extension_agreed",
        422,
        body=EXTENDED,
        before=typed("de", "baugenehmigung"),
        by="python",
    ),
    tick(
        "a clock that does not run",
        "stop",
        409,
        which="{filed_preparing_shared}",
        before=typed("de", "baugenehmigung"),
        by="python",
    ),
    tick("the clock stops some day", "stop", 422, body={"at": "2099-01-01"}, by="python"),
    tick("the clock of no application", "stop", 404, which=NOBODY, by="python"),
    tick("the clock, no right", "stop", 403, who="viewer"),
    complete("the register is complete", check=lambda b: b["conditions_pending"] is False, again=409),
    complete("the register of a permit", before=follows("granted_with_conditions", purposes=("",))),
    complete("the register without a condition", 422, before=follows("granted_with_conditions"), by="python"),
    complete("the register of an early start", before=follows("granted", "early_start", ("restoration",))),
    complete(
        "the register of an early start, no restoration", 422, before=follows("granted", "early_start"), by="python"
    ),
    complete("no decision", 404, which=NOBODY, by="python"),
    complete("a decision of another project", 404, which="{follows_id_own}", by="python"),
    complete("the register, no right", 403, who="ann"),
    write(
        "work stops",
        STOP,
        {"on_date": "2026-03-02"},
        before=typed("de", "baugenehmigung", worked("2026-02-01")),
        check=lambda b: b["paused_since"] == "2026-03-02" and b["valid_until"] == "2027-03-02",
        leaves=ONCE | LOGGED,
    ),
    write(
        "work stops, nothing lapses", STOP, {}, before=worked("2026-02-01"), check=lambda b: b["valid_until"] is None
    ),
    write("work stops before it began", STOP, {"on_date": "2026-01-31"}, 422, before=worked("2026-02-01"), by="python"),
    write("work stops twice", STOP, {"on_date": "2026-03-02"}, 409, before=PAUSED, by="python"),
    write("work stops that never began", STOP, {}, 409, before=worked(None), by="python"),
    write("work stops, no right", STOP, {}, 403, who="viewer"),
]


# ── how a decision was recorded ────────────────────────────────────────

CORRECTED = "decisions/{follows_id_shared}/correct"
TYPO = {"reason": " Tippfehler „B“ ", "reference": "B-2026/7"}
TO_CORRECT = "POST " + API + "{project_id}/decisions/{decision_id}/correct"
RECORDS[TO_CORRECT] = API + "{project_id}/decisions/{follows_id}/correct"
BODY[TO_CORRECT] = TYPO


def correct(name: str, body: Any, expect: int = 201, where: str = CORRECTED, **more: Any) -> Case:
    return write(name, where, body, expect, **more)


def recorded(outcome: str = "granted", started: bool = False) -> Any:
    """The decision with a snapshot and a permit that lapses when nobody starts."""

    async def change(world: World) -> None:
        await typed("de", "baugenehmigung", follows(outcome))(world)
        key = world.objects["follows_id_shared"]
        snapshot = '{"outcome": "x", "reference": "", "conditions": [{"text": "Lärm", "number": "1"}]}'
        sql = "UPDATE oe_permits_decision SET snapshot = $2, decision_date = $3 WHERE id = $1"
        await world.db.execute(sql, key, snapshot, date(2026, 1, 31))
        sql = "UPDATE oe_permits_permit SET permit_type_code = $2, valid_until = $3, start_notified_at = $4"
        begun = date(2026, 2, 1) if started else None
        await world.db.execute(sql + " WHERE decision_id = $1", key, "baugenehmigung", date(2029, 1, 31), begun)

    return change


CASES += [
    correct(
        "a decision corrected",
        TYPO,
        before=recorded(),
        check=lambda b: b["revision"] == 2 and b["reference"] == "B-2026/7" and b["supersedes_id"] is not None,
    ),
    correct("a decision served later", {"reason": "x", "served_date": "2026-02-28"}, before=recorded()),
    correct(
        "a decision served later, work began",
        {"reason": "x", "served_date": "2026-02-28"},
        before=recorded(started=True),
    ),
    correct(
        "a decision with other dates",
        {"reason": "x", "decision_date": "2026-01-05", "appeal_deadline": "2026-03-01", "scope_note": "Nord"},
    ),
    correct("a decision corrected twice", TYPO, again=409),
    correct("a decision without a reason", {"reference": "x"}, 422, by="python"),
    correct("a decision with no date", {"reason": "x", "decision_date": None}, 422, by="python"),
    correct("a decision of some day", {"reason": "x", "decision_date": "2099-01-01"}, 422, by="python"),
    correct("a decision on no document", {"reason": "x", "document_revision_id": NOBODY}, 404, by="python"),
    correct("part of a grant without its scope", TYPO, 422, before=recorded("partially_granted"), by="python"),
    correct("another outcome", TYPO | {"outcome": "refused"}, 422, by="python"),
    correct("no decision to correct", TYPO, 404, "decisions/" + NOBODY + "/correct", by="python"),
    correct("a decision of another project to correct", TYPO, 404, "decisions/{follows_id_own}/correct", by="python"),
    correct("a decision, no right", TYPO, 403, who="ann"),
]


# ── the roadmap itself, and what fills it ──────────────────────────────

ROADMAP, PROPOSED = "roadmap", "roadmap/propose"
CODES = {"permit_type_codes": ["planning_permission"]}
RECORDS |= {"POST " + ONE + "{condition_id}/requirement": ONE + "{work_id}/requirement"}
BODY |= {
    "POST " + REQUIRED: {"permit_type_code": "water_permit"},
    "PUT " + API + "{project_id}/roadmap": {"buffer_days": 10},
    "POST " + API + "{project_id}/roadmap/propose": {},
    "POST " + API + "{project_id}/roadmap/accept": CODES,
    "POST " + ONE + "{condition_id}/requirement": {"entity": "wall", "attribute": "noise"},
}
PINNED = {"UPDATE oe_permits_roadmap": 1} | LOGGED
BEGUN = {"INSERT oe_permits_roadmap": 1} | LOGGED
ENTERED = {"INSERT oe_permits_requirement": 1} | LOGGED


def afresh(
    country: str | None, subdivision: str | None = None, code: str = "building_permit", kept: bool = False
) -> Any:
    """The project "shared" in this country, without a roadmap unless it is kept, and with one type of permit."""

    async def change(world: World) -> None:
        project = world.projects["shared"]
        sql = "UPDATE oe_projects_project SET country_code = $2, subdivision_code = $3 WHERE id = $1"
        await world.db.execute(sql, project, country, subdivision)
        for table in ("requirement", "permit"):
            sql = f"UPDATE oe_permits_{table} SET permit_type_code = $2 WHERE project_id = $1"
            await world.db.execute(sql, project, code)
        if not kept:
            await world.db.execute("DELETE FROM oe_permits_roadmap WHERE project_id = $1", project)

    return change


def finds(route: str, status: str = "confirmed", country: str | None = None) -> Any:
    """The assessment of "shared" finds this route."""

    async def change(world: World) -> None:
        sql = "UPDATE oe_project_route_assessment SET determined_route = $2, status = $3 WHERE id = $1"
        await world.db.execute(sql, world.objects["assessed_id_shared"], route, status)
        if country is not None:
            sql = "UPDATE oe_permits_roadmap SET catalogue_id = $2 WHERE project_id = $1"
            await world.db.execute(sql, world.projects["shared"], country)

    return change


async def varied(world: World) -> None:
    """A requirement counts by a clock that only one of the types has."""
    await typed("de", "bimschg_genehmigung")(world)
    sql = "UPDATE oe_permits_requirement SET clock_variant = 'simplified' WHERE id = $1"
    await world.db.execute(sql, world.objects["busy_id"])


async def needless(world: World) -> None:
    sql = "UPDATE oe_permits_requirement SET permit_type_code = 'water_permit' WHERE project_id = $1"
    await world.db.execute(sql, world.projects["shared"])


async def grouped(world: World) -> None:
    about = {"project_id": world.projects["shared"], "name": "Permit conditions", "source_type": "manual"}
    await world.fill("oe_requirements_set", **about, status="draft", vocabulary="neutral")


def about(name: str, **values: Any) -> Any:
    """The condition everybody may work on, or its permit, has these values."""

    async def change(world: World) -> None:
        table, key = ("permit", "permit_id_shared") if name == "permit" else ("condition", "work_id_shared")
        for column, value in values.items():
            await world.db.execute(
                f"UPDATE oe_permits_{table} SET {column} = $2 WHERE id = $1", world.objects[key], value
            )

    return change


def put(name: str, body: Any, expect: int = 200, **more: Any) -> Case:
    return write(name, ROADMAP, body, expect, method="PUT", **more)


def enter(name: str, body: Any, expect: int = 201, **more: Any) -> Case:
    return write(name, "requirements", {"permit_type_code": "water_permit"} | body, expect, **more)


def limit(name: str, body: Any, expect: int = 201, which: str = WORK, **more: Any) -> Case:
    return write(name, which + "/requirement", {"entity": "Wand", "attribute": "Lärm"} | body, expect, **more)


CASES += [
    put(
        "a roadmap in Germany",
        {},
        before=afresh("DE", None, "baugenehmigung"),
        leaves=BEGUN,
        check=lambda b: b["catalogue_id"] == "de" and b["jurisdiction"] == "DE" and b["state"] == "draft",
    ),
    put(
        "a roadmap in a Land",
        {"escalation_days": 3, "roadmap_area_code": " A1 ", "internal_review": True},
        before=afresh("de", "de-nw", "baugenehmigung"),
        leaves=BEGUN,
        check=lambda b: (
            (b["jurisdiction"], b["catalogue_id"]) == ("DE-NW", "de_nw")
            and b["escalation_days"] == 3
            and b["roadmap_area_code"] == "A1"
        ),
    ),
    put(
        "a roadmap in no country",
        {"jurisdiction": "at-9"},
        before=afresh(None),
        leaves=BEGUN,
        check=lambda b: b["catalogue_id"] == "neutral" and b["jurisdiction"] == "AT-9",
    ),
    put(
        "a roadmap with a catalogue",
        {"catalogue_id": "de_nw"},
        before=afresh("US", None, "baugenehmigung"),
        leaves=BEGUN,
        check=lambda b: b["catalogue_id"] == "de_nw" and b["jurisdiction"] == "US",
    ),
    put("a roadmap in Britain", {}, before=afresh("GB"), check=lambda b: b["catalogue_id"] == "neutral"),
    put("a roadmap from a source", {"catalogue_source": "shipped"}, before=afresh(None), by="python"),
    put("a roadmap twice", {}, before=afresh(None), again=200),
    put("a roadmap four times at once", {"buffer_days": 5}, 0, before=afresh(None), together=4, statuses=(200, 409)),
    put(
        "another catalogue",
        {"catalogue_id": "uk_england", "catalogue_version": 1},
        before=afresh(None, None, "full_planning_permission", kept=True),
        leaves=PINNED,
        check=lambda b: b["catalogue_id"] == "uk_england",
    ),
    put(
        "other settings",
        {
            "buffer_days": 0,
            "escalation_days": 365,
            "conditions_area_code": None,
            "approval_route_id": "{usable_id}",
            "route_assessment_id": "{assessed_id_shared}",
        },
        leaves=PINNED,
        check=lambda b: b["buffer_days"] == 0 and b["approval_route_id"] is not None,
    ),
    put("links taken off", {"approval_route_id": None, "route_assessment_id": None, "delivery_model_id": None}),
    put("nothing but the pin", {"catalogue_id": None, "catalogue_version": None, "catalogue_source": "shipped"}),
    put("a catalogue without the types in use", {"catalogue_id": "de"}, 409, by="python"),
    put("a catalogue without the clock in use", {"catalogue_id": "neutral"}, 409, before=varied, by="python"),
    put("a catalogue that is none", {"catalogue_id": "atlantis"}, 404, by="python"),
    put("a catalogue in a version that is none", {"catalogue_version": 99}, 404, by="python"),
    put(
        "a catalogue of somebody else", {"catalogue_source": "tenant", "catalogue_id": OWN.format(7)}, 404, by="python"
    ),
    put("no days", {"buffer_days": None}, 422, by="python"),
    put("more days than a year", {"escalation_days": 366}, 422, by="python"),
    put("no place", {"jurisdiction": "Germany"}, 422, by="python"),
    put("a route of another kind", {"approval_route_id": "{foreign_kind_id}"}, 422, by="python"),
    put("no approval route", {"approval_route_id": NOBODY}, 404, by="python"),
    put("an assessment of another project", {"route_assessment_id": "{assessed_id_own}"}, 404, by="python"),
    put("a delivery model", {"delivery_model_id": NOBODY}, 422, by="python"),
    put("a roadmap, no right", {}, 403, who="ann"),
    write(
        "propose what the route asks for",
        PROPOSED,
        {},
        who="viewer",
        leaves={},
        check=lambda b: [row["already_present"] for row in b["proposals"]] == [False, True] and "reason" not in b,
    ),
    write("propose by an assessment", PROPOSED, {"route_assessment_id": "{assessed_id_shared}"}, leaves={}),
    write("propose for a notification", PROPOSED, {}, before=finds("notification"), leaves={}),
    write("propose in Germany", PROPOSED, {}, before=finds("expertise_required", country="de"), leaves={}),
    write(
        "propose without need",
        PROPOSED,
        {},
        before=finds("exempt"),
        leaves={},
        check=lambda b: b["proposals"] == [] and b["reason"] == "route_exempt",
    ),
    write("propose without a route", PROPOSED, {}, before=finds("undetermined"), leaves={}),
    write("propose for a route nothing knows", PROPOSED, {}, before=finds("simplified"), leaves={}),
    write(
        "propose by a draft",
        PROPOSED,
        {"route_assessment_id": "{assessed_id_shared}"},
        409,
        before=finds("full_permit", "draft"),
        by="python",
    ),
    write("propose without an assessment", PROPOSED, {}, 404, before=finds("full_permit", "draft"), by="python"),
    write("propose by another project", PROPOSED, {"route_assessment_id": "{assessed_id_own}"}, 404, by="python"),
    write("propose without a roadmap", PROPOSED, {}, 404, before=afresh(None), by="python"),
    write(
        "accept a proposal of the route",
        "roadmap/accept",
        CODES,
        201,
        leaves=ENTERED | PINNED,
        check=lambda b: b["total"] == 1 and b["items"][0]["proposed_from_route"] == "full_permit",
    ),
    write(
        "accept two of the route",
        "roadmap/accept",
        {"permit_type_codes": ["building_permit", "planning_permission"]},
        201,
        before=needless,
        check=lambda b: [row["sort_order"] for row in b["items"]] == [1, 3],
        leaves={"INSERT oe_permits_requirement": 2, "UPDATE oe_permits_roadmap": 1, "INSERT oe_activity_log": 2},
    ),
    write(
        "accept what is there",
        "roadmap/accept",
        {"permit_type_codes": ["building_permit"]},
        201,
        check=lambda b: b["items"] == [],
    ),
    write("accept twice", "roadmap/accept", CODES, 201, again=201),
    write("accept four times at once", "roadmap/accept", CODES, 201, together=4, statuses=(201,)),
    write("accept what is not offered", "roadmap/accept", {"permit_type_codes": ["water_permit"]}, 422, by="python"),
    write("accept nothing", "roadmap/accept", {"permit_type_codes": []}, 422, by="python"),
    write("accept, a roadmap agreed by no document", "roadmap/accept", CODES, 201, before=bound, by="python"),
    write("accept, no right", "roadmap/accept", CODES, 403, "ann"),
    enter("a requirement", {}, leaves=ENTERED, check=lambda b: b["applicant_source"] == "catalogue"),
    enter(
        "a requirement with everything",
        {
            "permit_type_code": "road_occupation",
            "title": " Gehweg ",
            "applicant_role": "owner",
            "applicant_rationale": "so vereinbart",
            "applicant_party": "Bau AG",
            "responsible_user_id": "{assignee_shared}",
            "planned_submit_date": "2026-05-01",
            "needed_by_date": "2026-09-01",
            "expected_decision_date": "2026-08-01",
            "governance_area_code": "P",
            "dependencies": [{"depends_on_id": "{before_id}", "on": "submitted"}],
        },
        check=lambda b: b["applicant_source"] == "override" and b["title"] == "Gehweg",
        leaves=ENTERED | {f"INSERT {EDGE}": 1},
    ),
    enter("a requirement that does not apply", {"applicable": False, "applicability_rationale": "kein Wasser"}),
    enter(
        "a requirement with the clock of its type",
        {"permit_type_code": "bimschg_genehmigung", "clock_variant": "simplified"},
        before=typed("de", "baugenehmigung"),
    ),
    enter("a requirement that does not apply, without a reason", {"applicable": False}, 422, by="python"),
    enter("a requirement with the clock of another", {"clock_variant": "simplified"}, 422, by="python"),
    enter("a requirement of no type", {"permit_type_code": "moon_permit"}, 422, by="python"),
    enter("another applicant without a reason", {"applicant_role": "contractor"}, 422, by="python"),
    enter("a requirement that waits for none", {"dependencies": [{"depends_on_id": NOBODY}]}, 404, by="python"),
    enter("a requirement for an activity that is none", {"needed_by_activity_id": NOBODY}, 404, by="python"),
    enter("a requirement for somebody outside", {"responsible_user_id": NOBODY}, 422, by="python"),
    enter("a requirement, a roadmap agreed by no document", {}, 201, before=bound, by="python"),
    enter("a requirement without a roadmap", {}, 404, before=afresh(None), by="python"),
    enter("a requirement, no right", {}, 403, who="ann"),
    limit(
        "a limit",
        {"constraint_type": "max", "constraint_value": "55", "unit": "dB(A)"},
        who="ben",
        leaves={"INSERT oe_requirements_set": 1, "INSERT oe_requirements_item": 1, "UPDATE oe_permits_condition": 1}
        | LOGGED,
    ),
    limit(
        "a limit beside others",
        {},
        before=grouped,
        leaves={"INSERT oe_requirements_item": 1, "UPDATE oe_permits_condition": 1} | LOGGED,
    ),
    limit("a limit for the handover", {}, before=about("condition", trigger="before_occupation")),
    limit("a limit in operation", {}, before=about("condition", trigger="after_completion")),
    limit("a limit of a permit without a number", {}, before=about("permit", reference="")),
    limit("a limit twice", {}, again=409),
    limit("a limit of a condition that has one", {}, 409, "conditions/{condition_id_shared}", by="python"),
    limit("a limit of no condition", {}, 404, "conditions/" + NOBODY, by="python"),
    limit("a limit of a condition elsewhere", {}, 404, "conditions/{work_id_own}", by="python"),
    limit("a limit of some kind", {"constraint_type": "about"}, 422, by="python"),
    limit("a limit on nothing", {"entity": " "}, 422, by="python"),
    limit("a limit, no right", {}, 403, who="viewer"),
]


# ── when a decision is due, and what it allows ─────────────────────────

LINE, READY, FINDINGS = SHARED + "timeline", SHARED + "readiness", SHARED + "validation"
DAY_OF = "?today=2026-04-01"


def after(*steps: Any) -> Any:
    async def change(world: World) -> None:
        for step in steps:
            await step(world)

    return change


def needs(which: str, **values: Any) -> Any:
    """The requirement with this name has these values."""

    async def change(world: World) -> None:
        for column, value in values.items():
            sql = f"UPDATE oe_permits_requirement SET {column} = $2 WHERE id = $1"
            await world.db.execute(sql, world.objects[which], value)

    return change


def planned(day: str) -> Any:
    """The gate into the construction of "own" is planned for this day, and one permit is needed later."""

    async def change(world: World) -> None:
        fields = {"catalogue_id": "neutral", "code": "award_to_construction", "status": "open", "target_date": day}
        fields |= {"from_phase": "award", "to_phase": "construction"}
        await world.fill("oe_governance_gate", project_id=world.projects["own"], **fields)
        await needs("free_id_own", needed_by_date=date(2026, 9, 1), title="Anbau")(world)

    return change


async def partial(world: World) -> None:
    """The first requirement has a permit for a part of the works, and another activity waits for it."""
    await done(world)
    project, busy = world.projects["shared"], world.objects["busy_id"]
    sql = (
        "UPDATE oe_permits_decision SET outcome = 'partially_granted', conditions_pending = true,"
        " scope_activity_ids = $2 WHERE application_id = (SELECT id FROM oe_permits_application"
        " WHERE requirement_id = $1 ORDER BY attempt DESC LIMIT 1) RETURNING id"
    )
    decision = await world.db.fetchval(sql, busy, f'["{WORKS}"]')
    about = {"requirement_id": busy, "application_id": NOBODY, "decision_id": str(decision), "scope": "partial"}
    await world.fill(
        "oe_permits_permit", project_id=project, **about, permit_type_code="building_permit", status="in_force"
    )


async def gated(world: World) -> None:
    """An obligation before the start, one accepted at a gate and one that suspends the permit."""
    project = world.projects["shared"]
    for number, kind, gate in (("G1", "obligation", None), ("G2", "obligation", NOBODY), ("G3", "suspensive", None)):
        row = {"number": number, "kind": kind, "gate_condition_id": gate, "trigger": "before_start", "confirmed": True}
        permit = world.objects["permit_id_shared"]
        await world.fill("oe_permits_condition", project_id=project, permit_id=permit, **row, status="open")


def codes(*wanted: str) -> Any:
    return lambda body: {*wanted} <= {item["code"] for item in body["items"]}


def finds_in(body: dict[str, Any], rule: str) -> list[bool]:
    return [row["passed"] for row in body["items"] if row["rule_id"] == "permits." + rule]


LATE = {"needed_by_date": date(2026, 6, 1), "expected_decision_date": date(2026, 7, 1)}
SEEN = SHARED + "applications/"
EXAMINED = filed("validated_shared", received_at=date(2026, 1, 5), validated_at=date(2026, 1, 20))
ASKED = filed("submitted_shared", received_at=date(2026, 1, 5))
CASES += [
    Case("timeline", LINE + DAY_OF, check=lambda b: b["total"] == len(b["items"]) > 5 and len(b["edges"]) == 1),
    Case("timeline today", LINE),
    Case("timeline, viewer", LINE + DAY_OF, who="viewer"),
    Case(
        "timeline with a conflict",
        LINE + DAY_OF,
        before=needs("waits_id", **LATE),
        check=lambda b: [row["conflict_days"] for row in b["items"] if row["schedule_conflict"]] == [44],
    ),
    Case(
        "timeline with a conflict accepted",
        LINE + DAY_OF,
        before=needs("waits_id", conflict_accepted=True, **LATE),
    ),
    Case(
        "timeline by the programme",
        LINE + DAY_OF,
        before=needs("waits_id", needed_by_activity_id=WORKS, planned_submit_date=date(2026, 5, 1)),
        check=lambda b: "2026-10-05" in [row["needed_by"] for row in b["items"]],
    ),
    Case("timeline with a grant", LINE + DAY_OF, before=typed("de", "baugenehmigung", done)),
    Case(
        "timeline with a clock",
        LINE + DAY_OF,
        before=typed("uk_england", "full_planning_permission", needs("busy_id", clock_variant="major", **LATE)),
    ),
    Case("timeline, own", API + "{own}/timeline" + DAY_OF, who="lead"),
    Case("timeline of no day", LINE + "?today=soon", expect=422, by="python"),
    Case("timeline without a roadmap", LINE, before=afresh(None), expect=404),
    Case("timeline, stranger", LINE, who="stranger", expect=404),
    Case("timeline, a role without the permission", LINE, who="nobody", expect=403),
    *[
        Case(f"an application {state}", SEEN + f"{{filed_{state}_shared}}" + DAY_OF, who=who)
        for state, who in zip(STEPS, ["ann", "manager", "viewer"] * 3, strict=True)
    ],
    Case("an application without a release", API + "{own}/applications/{filed_preparing_own}", who="lead"),
    Case("an application for a discharge", SEEN + "{filed_discharge}" + DAY_OF),
    Case(
        "an application with a clock",
        SEEN + "{filed_validated_shared}" + DAY_OF,
        before=typed("de", "bimschg_genehmigung", EXAMINED),
        check=lambda b: b["clock"]["forecast"] == "2026-08-20" and b["clock"]["unit"] == "months",
    ),
    Case(
        "an application with more time",
        SEEN + "{filed_submitted_shared}" + DAY_OF,
        who="manager",
        before=typed("uk_england", "full_planning_permission", after(ASKED, ticked("stop", "resume"))),
        check=lambda b: b["clock"]["base_due"] == "2026-03-02" and len(b["clock_events"]) == 2,
    ),
    Case(
        "an application that waits for another",
        SEEN + "{filed_internal_review_shared}" + DAY_OF,
        who="manager",
        before=depends("granted", "validated"),
    ),
    Case(
        "an application decided",
        SEEN + "{filed_decided_shared}" + DAY_OF,
        who="manager",
        before=recorded(),
        check=lambda b: len(b["decisions"]) == 1 and b["decisions"][0]["can"]["correct"],
    ),
    Case("an application of another project", SEEN + "{filed_decided_own}", expect=404),
    Case("no application", SEEN + NOBODY, expect=404),
    Case("an application of no id", SEEN + "x", expect=400, by="python"),
    Case("an application of no day", SEEN + "{filed_decided_shared}?today=soon", expect=422, by="python"),
    Case("an application without a roadmap", SEEN + "{filed_decided_shared}", before=afresh(None), expect=404),
    Case("an application, stranger", SEEN + "{filed_decided_shared}", who="stranger", expect=404),
    Case(
        "nothing is deemed",
        SEEN + "{filed_submitted_shared}/deemed" + DAY_OF,
        check=lambda b: b["proposal"] is None and b["clock"]["reason"] == "no_statutory_period",
    ),
]


async def silent(world: World) -> None:
    """A discharge the authority has not answered, where the law then takes it as given."""
    await typed("uk_england", "discharge_of_conditions")(world)
    await speaks("submitted", "discharge_applied")(world)
    about = {"requirement_id": world.objects["busy_id"], "attempt": 50, "received_at": date(2026, 1, 5)}
    await filed("discharge", **about)(world)


def checks(name: str, query: str = "", who: str = "ann", where: str = READY, **more: Any) -> Case:
    return Case("ready: " + name, where + DAY_OF + query, who=who, **more)


OWN_READY = API + "{own}/readiness"
CASES += [
    Case(
        "deemed after the period",
        SEEN + "{filed_discharge}/deemed?today=2026-03-03",
        before=silent,
        check=lambda b: b["proposal"] == "deemed_discharged" and b["requires_notice"],
    ),
    Case(
        "deemed on the last day",
        SEEN + "{filed_discharge}/deemed?today=2026-03-02",
        before=silent,
        check=lambda b: b["proposal"] is None,
    ),
    Case("deemed of no application", SEEN + NOBODY + "/deemed", expect=404),
    Case("deemed without a roadmap", SEEN + "{filed_discharge}/deemed", before=afresh(None), expect=404),
    Case("deemed on no day", SEEN + "{filed_discharge}/deemed?today=x", expect=422, by="python"),
    Case("deemed, stranger", SEEN + "{filed_discharge}/deemed", who="stranger", expect=404),
    checks("start", check=lambda b: b["gate"] == "start" and b["status"] == "not_ready"),
    checks("start with open conditions", before=gated, check=codes("before_start_obligation_accepted_at_gate")),
    checks("start after a grant", before=done),
    checks(
        "start of a part",
        before=after(partial, needs("waits_id", needed_by_activity_id=WORKS)),
        check=codes("permit_partial"),
    ),
    checks("activities of a part", before=partial, check=lambda b: b["activities"] == {WORKS: "permitted"}),
    checks("start early", before=typed("de", "vorzeitiger_baubeginn", about("permit", scope="early_start"))),
    checks(
        "start later",
        who="lead",
        where=OWN_READY,
        before=planned("2026-06-01"),
        check=lambda b: b["needed_from"] == "2026-06-01" and codes("permit_due_later")(b),
    ),
    checks("start at a gate long past", who="lead", where=OWN_READY, before=planned("2026-02-01")),
    checks("handover", "&gate=handover", check=codes("before_occupation_condition_open")),
    checks(
        "handover with a certificate",
        "&gate=handover",
        before=typed("neutral", "occupancy_certificate"),
        check=codes("occupancy_permit"),
    ),
    checks("roadmap", "&gate=roadmap", check=codes("requirement_filed")),
    checks(
        "roadmap with a conflict", "&gate=roadmap", before=needs("waits_id", **LATE), check=codes("schedule_conflict")
    ),
    checks("roadmap without stage gates", "&gate=roadmap&phase=construction", expect=422, by="python"),
    checks(
        "roadmap into construction",
        "&gate=roadmap&phase=construction",
        who="lead",
        where=OWN_READY,
        check=lambda b: b["phase"] == "construction" and b["checks"] == ["start"],
    ),
    checks("roadmap into operation", "&gate=roadmap&phase=operation", who="lead", where=OWN_READY),
    checks("roadmap into nowhere", "&gate=roadmap&phase=x", "lead", OWN_READY, expect=422, by="python"),
    checks("a phase for the start", "&phase=x", who="lead", where=OWN_READY),
    checks("register", "&gate=register", check=codes("condition_without_owner", "condition_without_trigger")),
    checks("register with conditions to follow", "&gate=register", before=partial, check=codes("conditions_pending")),
    checks("no roadmap", before=afresh(None), check=lambda b: b["status"] == "no_roadmap"),
    checks("an unknown gate", "&gate=x", expect=422, by="python"),
    checks("stranger", who="stranger", expect=404),
    checks("a role without the permission", who="nobody", expect=403),
    Case(
        "findings",
        FINDINGS + DAY_OF,
        check=lambda b: b["total"] == len(b["items"]) and not all(row["passed"] for row in b["items"]),
    ),
    Case("findings today", FINDINGS),
    Case("findings in German", FINDINGS + DAY_OF, headers={"Accept-Language": "de"}),
    Case("findings with a warning of lapse", FINDINGS + "?today=2026-08-10"),
    Case(
        "findings in a circle",
        FINDINGS + DAY_OF,
        before=after(
            depends("granted", None),
            needs("before_id", title="x"),
            lambda world: world.fill(
                "oe_permits_requirement_dependency",
                project_id=world.projects["shared"],
                requirement_id=world.objects["before_id"],
                depends_on_id=world.objects["busy_id"],
                dep_type="granted",
            ),
        ),
        check=lambda b: finds_in(b, "dependency_acyclic") == [False],
    ),
    Case(
        "findings on a catalogue",
        FINDINGS + DAY_OF,
        before=typed("uk_england", "full_planning_permission", recorded("granted_with_conditions")),
    ),
    Case(
        "findings on figures",
        FINDINGS + DAY_OF,
        before=typed("uk_england", "discharge_of_conditions", needs("waits_id", **LATE)),
        check=lambda b: all(finds_in(b, "catalogue_figures_have_source")),
    ),
    Case("findings without a roadmap", FINDINGS + DAY_OF, before=afresh(None)),
    Case("findings of no day", FINDINGS + "?today=soon", expect=422, by="python"),
    Case("findings, stranger", FINDINGS, who="stranger", expect=404),
    Case("findings, a role without the permission", FINDINGS, who="nobody", expect=403),
]


# ── the decision of the authority ──────────────────────────────────────

DECISION = "POST " + FILED + "{application_id}/decision"
PUSH = "POST " + NEEDED + "{requirement_id}/push-milestone"
RECORDS |= {
    DECISION: FILED + "{filed_submitted}/decision",
    PUSH: NEEDED + "{push_id}/push-milestone",
}
BODY[DECISION] = {"outcome": "granted", "decision_date": "2026-03-02"}
DISCHARGES = "{filed_discharge}"
RESTORE = {"number": "1", "text": "Rückbau", "kind": "obligation", "purpose": "restoration"}
SECURE = {"number": "2", "text": "Bürgschaft", "kind": "obligation", "purpose": "security"}


def decide(name: str, body: Any, expect: int = 201, which: str = "{filed_submitted_shared}", **more: Any) -> Case:
    whole = {"outcome": "granted", "decision_date": "2026-03-02"} | body
    return write(name, "applications/" + which + "/decision", whole, expect, **more)


def changes(kind: str, parent: str = "permit_id_shared", *then: Any) -> Any:
    """The application that waits for its decision changes this permit."""

    async def change(world: World) -> None:
        await filed("submitted_shared", kind=kind, parent_permit_id=world.objects[parent])(world)
        for step in then:
            await step(world)

    return change


async def breached(world: World) -> None:
    sql = "UPDATE oe_permits_condition SET status = 'breach', breach_note = 'Zaun' WHERE id = $1"
    await world.db.execute(sql, world.objects["work_id_shared"])


DECIDED = {"INSERT oe_permits_decision": 1, "UPDATE oe_permits_application": 1, "INSERT oe_activity_log": 2}
GRANTED = DECIDED | {"INSERT oe_permits_permit": 1}
SAME, OTHER = (
    {"number": number, "text": text, "kind": "obligation"} for number, text in (("3", "Auflage  3"), ("4", "x"))
)
CASES += [
    decide("a grant", {}, leaves=GRANTED, check=lambda b: b["permit"]["state"] == "in_force" and b["next"] == []),
    decide(
        "a grant that lapses",
        {"served_date": "2026-03-05", "reference": " B-7 "},
        before=typed("de", "baugenehmigung"),
        check=lambda b: b["permit"]["valid_until"] == "2029-03-05" and b["permit"]["reference"] == "B-7",
    ),
    decide(
        "a grant with everything",
        {
            "outcome": "granted_with_conditions",
            "served_date": "2026-03-03",
            "reference": "B-2026/9",
            "scope_note": "Haus „A“",
            "scope_activity_ids": [WORKS],
            "conditions": [NEW, PLAIN],
            "appeal_deadline": "2026-04-03",
            "document_revision_id": NOTICE,
            "security_amount": "0050.50",
            "security_currency": "eur",
        },
        check=lambda b: b["permit"]["security_currency"] == "EUR" and b["decision"]["outcome"].endswith("conditions"),
    ),
    decide("a grant with conditions to follow", {"outcome": "granted_with_conditions", "conditions_pending": True}),
    decide(
        "a grant of a part",
        {"outcome": "partially_granted", "scope_note": "Keller"},
        check=lambda b: b["permit"]["scope"] == "partial" and b["follow_up_requirement"] is not None,
        leaves=GRANTED | {"INSERT oe_permits_requirement": 1},
    ),
    decide(
        "a refusal",
        {"outcome": "refused", "reference": "N-1"},
        leaves=DECIDED,
        check=lambda b: b["next"] == ["resubmit", "appeal_note"] and b["permit"] is None,
    ),
    decide("a decision taken back", {"outcome": "withdrawn"}, leaves=DECIDED),
    decide("a decision twice", {}, again=409),
    decide("a decision four times at once", {}, together=4, statuses=(201, 409)),
    decide("a decision on what is not filed", {}, 409, "{filed_preparing_shared}", by="python"),
    decide("a decision on what is decided", {}, 409, "{filed_decided_shared}", by="python"),
    decide("a decision to come", {"decision_date": "2099-01-01"}, 422, by="python"),
    decide("a decision served some day", {"served_date": "2099-01-01"}, 422, by="python"),
    decide("conditions that are none", {"outcome": "granted_with_conditions"}, 422, by="python"),
    decide("a part of nothing", {"outcome": "partially_granted", "scope_note": " "}, 422, by="python"),
    decide("a security without a currency", {"security_amount": "1"}, 422, by="python"),
    decide("a security of a word", {"security_amount": "1e3", "security_currency": "EUR"}, 422, by="python"),
    decide("a decision with no notice", {"document_revision_id": NOBODY}, 404, by="python"),
    decide("a decision for no activity", {"scope_activity_ids": [NOBODY]}, 404, by="python"),
    decide("a condition of nobody", {"conditions": [PLAIN | {"owner_user_id": NOBODY}]}, 422, by="python"),
    decide("a condition without its day", {"conditions": [PLAIN | {"trigger": "by_date"}]}, 422, by="python"),
    decide("two conditions of one number", {"conditions": [PLAIN, PLAIN]}, 409, by="python"),
    decide("a decision with a field too many", {"revision": 2}, 422, by="python"),
    decide("a decision without an outcome", {"outcome": None}, 422, by="python"),
    decide("a decision on no application", {}, 404, NOBODY, by="python"),
    decide("a decision in another project", {}, 404, "{filed_submitted_own}", by="python"),
    decide("a decision without a roadmap", {}, 404, before=afresh(None), by="python"),
    decide("a decision, no right", {}, 403, who="ann"),
    decide(
        "an early start",
        {"conditions": [RESTORE, SECURE]},
        before=typed("de", "vorzeitiger_baubeginn", filed("submitted_shared", kind="early_start")),
        check=lambda b: b["permit"]["scope"] == "early_start",
    ),
    decide(
        "an early start with conditions to follow",
        {"conditions_pending": True},
        before=typed("de", "vorzeitiger_baubeginn", filed("submitted_shared", kind="early_start")),
    ),
    decide(
        "an early start without a security",
        {"conditions": [RESTORE]},
        422,
        before=typed("de", "vorzeitiger_baubeginn", filed("submitted_shared", kind="early_start")),
        by="python",
    ),
    decide(
        "more time",
        {},
        before=typed("de", "baugenehmigung", changes("extension_of_validity", "permit_id_lapsed")),
        leaves=DECIDED | {"UPDATE oe_permits_permit": 1, "INSERT oe_activity_log": 4},
        check=lambda b: b["permit"] is None,
    ),
    decide("more time without an end", {}, before=changes("extension_of_validity")),
    decide(
        "more time the law does not give",
        {},
        422,
        before=changes("extension_of_validity", "permit_id_lapsed"),
        by="python",
    ),
    decide("more time refused", {"outcome": "refused"}, before=changes("extension_of_validity", "permit_id_closed")),
    decide(
        "a variation",
        {"conditions": [SAME, OTHER, PLAIN], "removed_condition_numbers": ["W2"], "reference": "V-1"},
        before=changes("variation", "permit_id_shared", breached),
        check=lambda b: b["permit"]["reference"] == "V-1",
    ),
    decide(
        "an amendment while a discharge is asked for",
        {},
        before=changes("amendment_non_material", "permit_id_shared", speaks("under_review", "discharge_applied")),
    ),
    decide("a variation of a suspended one", {"conditions": [PLAIN]}, before=changes("variation", "permit_id_halted")),
    decide("a variation of what is gone", {}, 409, before=changes("variation", "permit_id_closed"), by="python"),
    decide("a variation of what has lapsed", {}, 409, before=changes("variation", "permit_id_lapsed"), by="python"),
    decide("a discharge", {}, which=DISCHARGES, before=speaks("submitted", "discharge_applied")),
    decide(
        "a discharge of one",
        {"discharged_condition_ids": ["{condition_id_looked}"], "document_revision_id": NOTICE},
        which=DISCHARGES,
        before=speaks("submitted", "discharge_applied"),
    ),
    decide(
        "a discharge of none",
        {"discharged_condition_ids": []},
        which=DISCHARGES,
        before=speaks("submitted", "discharge_applied"),
    ),
    decide(
        "a discharge refused",
        {"outcome": "refused"},
        which=DISCHARGES,
        before=speaks("submitted", "discharge_applied"),
    ),
    decide("a discharge nobody waits for", {}, which=DISCHARGES, before=speaks("submitted", "open")),
    decide(
        "a discharge of another condition",
        {"discharged_condition_ids": ["{work_id_shared}"]},
        422,
        which=DISCHARGES,
        before=speaks("submitted", "discharge_applied"),
        by="python",
    ),
    decide(
        "a discharge by silence",
        {"outcome": "deemed_granted", "document_revision_id": NOTICE},
        which=DISCHARGES,
        before=silent,
        check=lambda b: b["decision"]["outcome"] == "deemed_granted",
    ),
    decide(
        "a discharge by silence, unsaid", {"outcome": "deemed_granted"}, 422, DISCHARGES, before=silent, by="python"
    ),
    decide("a grant by silence", {"outcome": "deemed_granted"}, 422, by="python"),
]


def push(name: str, expect: int = 200, which: str = "{push_id_shared}", **more: Any) -> Case:
    return write(name, "requirements/" + which + "/push-milestone", None, expect, **more)


async def unplanned(world: World) -> None:
    await world.db.execute("DELETE FROM oe_schedule_schedule WHERE project_id = $1", world.projects["shared"])


CASES += [
    push("a milestone", check=lambda b: b["date"] == "2027-01-01"),
    push("a milestone, an editor", who="ann"),
    push(
        "a milestone on a holiday",
        before=after(afresh("DE", "DE-BY", kept=True), needs("push_id_shared", title="Baugenehmigung „Nord“")),
    ),
    push("a milestone on a working day", before=needs("push_id_shared", needed_by_date=date(2026, 9, 30))),
    push(
        "a milestone of a forecast", before=needs("push_id_shared", **LATE), check=lambda b: b["date"] == "2026-07-01"
    ),
    push("a milestone that is there", before=needs("push_id_shared", schedule_activity_id=WORKS), by="python"),
    push("a milestone without a day", 422, "{free_id_shared}", by="python"),
    push("a milestone without a programme", 422, before=unplanned, by="python"),
    push("a milestone without a roadmap", 404, before=afresh(None), by="python"),
    push("a milestone of no requirement", 404, NOBODY, by="python"),
    push("a milestone of another project", 404, "{push_id_own}", by="python"),
    push("a milestone, no right", 403, who="viewer"),
]
# Each case finds the rows as they were seeded.
CASES[:] = [replace(case, borrowed=case.before is not None) for case in CASES]

#: These keep the record and the body named above, and do not take those of their first case.
BASE |= {
    key: for_project(RECORDS[key], "{shared}")
    for key in (
        "PATCH " + FILED + "{application_id}",
        "POST " + FILED + "{application_id}/transition",
        "POST " + ONE + "{condition_id}/discharge",
        "PATCH " + REQUIRED + "/{requirement_id}",
    )
}
