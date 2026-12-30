"""Quality concept: the standards basis, the commissioning levels, expert reports, revisions and requirements."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = [
    "oe_qconcept_revision",
    "oe_qconcept_standard",
    "oe_qconcept_stage_def",
    "oe_qconcept_expert_report",
    "oe_qconcept_concept",
    "oe_requirements_item",
    "oe_requirements_set",
    "oe_contacts_contact",
]
ROOT = "/api/v1/quality-concept/projects/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


def concept_row(**values):
    row = {
        "catalogue_source": "shipped",
        "catalogue_id": "neutral",
        "catalogue_version": 1,
        "state": "draft",
        "packages": "[]",
        "holidays": "[]",
        "revision_no": 0,
        "version": 1,
    }
    return {**row, **values}


async def seed(world: World) -> None:
    project = world.projects["shared"]
    ann = world.people["ann"]
    requirement_set = await world.add(
        "oe_requirements_set",
        project_id=project,
        name="Qualität",
        description="",
        source_type="manual",
        source_filename="",
        status="draft",
        created_by=ann,
    )
    for n, value in enumerate(("F90", "≥ 1,5"), 1):
        await world.add(
            "oe_requirements_item",
            requirement_set_id=requirement_set,
            entity="exterior_wall",
            attribute=f"fire_rating {n}",
            constraint_type="equals",
            unit="",
            category="general",
            priority="must",
            source_ref="",
            status="open",
            notes="",
            created_by=ann,
            constraint_value=value,
            rationale="Brandschutz für Räume",
            created_at=at(n),
        )
    concept = await world.add(
        "oe_qconcept_concept", **concept_row(project_id=project, requirement_set_id=requirement_set)
    )
    for no in (2, 1):
        await world.add(
            "oe_qconcept_revision",
            project_id=project,
            concept_id=concept,
            revision_no=no,
            reason="submitted",
            snapshot=json.dumps({"proofs": [], "stages": [{"code": "L1", "order": no}], "note": "Übergabe"}),
            created_by=ann if no == 1 else None,
            created_at=at(no, 500),
        )
    await world.add(
        "oe_qconcept_standard",
        project_id=project,
        code="EN 1992-1-1",
        title="Stahlbeton",
        edition="2004",
        discipline="",
        mandate="statute",
        note="",
        package_refs=json.dumps(["rohbau"]),
        created_at=at(1),
    )
    await world.add(
        "oe_qconcept_standard",
        project_id=project,
        code="ISO 9001",
        family_code="iso",
        edition="",
        title="",
        discipline="",
        mandate="voluntary",
        note="Hinweis",
        source_url="https://example.org/9001",
        package_refs="[]",
        created_at=at(2, 120000),
    )
    for order, code, users in ((20, "L2", []), (10, "L1", [ann, "not a user"])):
        await world.add(
            "oe_qconcept_stage_def",
            project_id=project,
            code=code,
            sort_order=order,
            name_override="",
            release_party_role="qa",
            catalogue_code="",
            owner_user_id=ann if code == "L1" else None,
            release_user_ids=json.dumps(users),
            preconditions=json.dumps([{"kind": "stage", "ref": "L0"}]) if users else "[]",
            evidence_types="[]",
            applies_to=json.dumps({"mode": "all"}),
        )
    contacts = (
        {"company_name": "Prüf GmbH", "first_name": "Eva", "last_name": "Braun"},
        {"company_name": "Office", "first_name": ""},
        {"primary_email": "expert@example.org"},
        {},
    )
    for n, fields in enumerate(contacts, 1):
        contact = await world.add(
            "oe_contacts_contact", contact_type="consultant", is_platform_user=False, is_active=True, **fields
        )
        await world.add(
            "oe_qconcept_expert_report",
            project_id=project,
            subject=f"Report {n}",
            trigger="",
            frequency="",
            state="planned",
            expert_contact_id=contact,
            due_dates=json.dumps(["2026-06-01"]),
            created_at=at(n),
        )
    await world.add(
        "oe_qconcept_expert_report",
        project_id=project,
        subject="Nobody yet",
        trigger="",
        frequency="",
        state="planned",
        due_dates="[]",
        created_at=at(9),
    )
    await world.add("oe_qconcept_concept", **concept_row(project_id=world.projects["own"], state="binding"))
    for name, version in (("company", 9), ("foreign", 1), ("archived", 1)):
        await world.add(
            "oe_qconcept_concept", **concept_row(project_id=world.projects[name], catalogue_version=version)
        )


TAILS = ("standards", "stages", "expert-reports", "concept/revisions", "requirements")


def case(name: str, project: str, tail: str, **how) -> Case:
    return Case(name, f"{ROOT}{{{project}}}/{tail}", **how)


EMPTY = [
    *(case(f"nothing yet, {tail}", "shared", tail) for tail in TAILS if tail != "requirements"),
    case("no concept yet, requirements", "shared", "requirements", expect=404, by="python"),
]
CASES = [
    *(case(tail, "shared", tail) for tail in TAILS),
    *(case(f"{tail} for a manager", "shared", tail, who="admin") for tail in TAILS),
    *(case(f"{tail} of a binding concept", "own", tail, who="admin") for tail in TAILS),
    case("a concept in draft, standards", "foreign", "standards", who="admin"),
]
PINNED = "concept/catalogue"
CASES += [
    case("pinned catalogue", "shared", PINNED, check=lambda body: body["id"] == "neutral"),
    case("pinned catalogue of a binding concept", "own", PINNED, who="lead"),
    case("catalogue before there is a concept", "mine", PINNED, check=lambda body: body["id"] == "neutral"),
    case("pinned catalogue that is gone", "company", PINNED, who="lead", expect=404),
    case("pinned, gone, German", "company", PINNED, who="lead", expect=404, headers={"Accept-Language": "de"}),
    case("pinned catalogue of a foreign project", "foreign", PINNED, who="stranger", expect=404),
]
