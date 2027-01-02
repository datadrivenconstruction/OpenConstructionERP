"""Quality concept: the standards basis, the commissioning levels, expert reports, revisions and requirements."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import catalogues
from kit import Case, Reader, World

TABLES = [
    "oe_qconcept_revision",
    "oe_qconcept_standard",
    "oe_qconcept_stage_def",
    "oe_qconcept_expert_report",
    "oe_qconcept_concept",
    "oe_permits_condition",
    "oe_permits_permit",
    "oe_permits_requirement",
    "oe_requirements_item",
    "oe_requirements_set",
    "oe_contacts_contact",
    "oe_qconcept_acceptance_unit",
    "oe_qconcept_proof",
    "oe_qconcept_stage_progress",
    "oe_qconcept_evidence_link",
    "oe_qconcept_preservation",
    "oe_qconcept_cert_target",
    "oe_qconcept_credit",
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


async def seed_writes(world: World) -> None:
    """One row of every kind a write names, in each project the general cases open."""
    ann, ben, manager = (world.people[name] for name in ("ann", "ben", "manager"))
    for who, person in (("ann", ann), ("manager", manager)):
        world.objects[f"contact_{who}"] = await world.add(
            "oe_contacts_contact",
            contact_type="consultant",
            company_name=f"Of {who}",
            is_platform_user=False,
            is_active=True,
            created_by=person,
        )
    for name in ("shared", "own", "company", "foreign", "archived", "mine"):
        project = world.projects[name]

        async def add(table: str, named: str, **values):
            made = await world.fill(table, project_id=project, **values)
            world.objects[f"{named}_{name}"] = made
            return made

        await add(
            "oe_qconcept_standard",
            "standard",
            code="DIN 1045",
            mandate="contract",
            package_refs="[]",
        )
        await add("oe_qconcept_proof", "proof")
        lists = {"release_user_ids": "[]", "preconditions": "[]", "evidence_types": "[]", "applies_to": "{}"}
        await add("oe_qconcept_stage_def", "stage", code="spare", sort_order=30, release_party_role="qa", **lists)
        await add(
            "oe_qconcept_acceptance_unit",
            "unit",
            kind="section",
            package_refs="[]",
            preconditions="{}",
            reservations="[]",
            refusal_defects="[]",
            state="planned",
        )
        report = await add(
            "oe_qconcept_expert_report",
            "report",
            subject="Soil",
            trigger="",
            frequency="",
            due_dates="[]",
            state="planned",
        )
        link = {"owner_kind": "expert_report", "owner_id": report, "link_kind": "cc_inspection"}
        await add("oe_qconcept_evidence_link", "link", link_id="a" * 36, note="", created_by=ann, **link)
        survey = {
            "subject_kind": "utility",
            "subject_ref": "S-1",
            "influence_triggers": "[]",
            "trigger_activities": "{}",
            "methods": "[]",
            "access_refusal_note": "",
        }
        before = await add("oe_qconcept_preservation", "before", phase="before", state="planned", **survey)
        await add("oe_qconcept_preservation", "after", phase="after", state="planned", **survey)
        await add(
            "oe_qconcept_preservation",
            "surveyed",
            phase="during",
            state="surveyed",
            survey_date="2026-05-01",
            lat=Decimal("52.5200000"),
            lng=Decimal("13.4050000"),
            **survey,
        )
        await add(
            "oe_qconcept_preservation",
            "refused",
            phase="before",
            state="access_refused",
            access_refused_on="2026-05-02",
            **survey,
        )
        link |= {"owner_kind": "preservation", "owner_id": before}
        await world.fill("oe_qconcept_evidence_link", project_id=project, link_id="b" * 36, **link)
        target = {"scheme_code": "dgnb_new_construction", "scope": "building", "target_level": "gold"}
        planned = await add(
            "oe_qconcept_cert_target", "target", state="planned", points_available=Decimal("100"), **target
        )
        await add("oe_qconcept_cert_target", "assessed", state="post_construction_assessed", **target)
        for kind, code, state, points in (
            ("credit", "ENV1.1", "targeted", "7.5"),
            ("submitted", "ENV1.2", "evidence_submitted", "3"),
            ("dropped", "ENV1.3", "dropped", "1"),
        ):
            made = await add(
                "oe_qconcept_credit",
                kind,
                target_id=planned,
                credit_code=code,
                state=state,
                points_targeted=Decimal(points),
            )
            link |= {"owner_kind": "credit", "owner_id": made}
            await world.fill("oe_qconcept_evidence_link", project_id=project, link_id="c" * 36, **link)
    used = await world.fill(
        "oe_qconcept_stage_def",
        project_id=world.projects["shared"],
        code="used",
        sort_order=40,
        release_party_role="qa",
        release_user_ids="[]",
        preconditions="[]",
        evidence_types="[]",
        applies_to="{}",
    )
    world.objects["used_stage"] = used
    for code, state in (("used", "testing"), ("spare", "ready")):
        await world.fill(
            "oe_qconcept_stage_progress",
            project_id=world.projects["shared"],
            system_id="7c9e6679-7425-40de-944b-e07fc1f90ae7",
            stage_code=code,
            state=state,
            depends_on_system_ids="[]",
            version=1,
        )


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
    await world.add("oe_qconcept_concept", **concept_row(project_id=world.projects["mine"], state="binding"))
    for name in ("own", "company", "foreign", "archived"):
        own_set = await world.add(
            "oe_requirements_set",
            project_id=world.projects[name],
            name=f"Qualität {name}",
            description="",
            source_type="manual",
            source_filename="",
            status="draft",
            created_by=ann,
        )
        await world.add(
            "oe_qconcept_concept", **concept_row(project_id=world.projects[name], requirement_set_id=own_set)
        )
    await seed_writes(world)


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
    *(case(f"{tail} of a binding concept", "mine", tail, who="admin") for tail in TAILS),
    case("a concept in draft, standards", "foreign", "standards", who="admin"),
]

# ── writes ────────────────────────────────────────────────────────────────

P = ROOT + "{project_id}/"
SHARED = ROOT + "{shared}/"
#: The path of each write, its method, and what its row id is called in the seed.
WRITES = {
    "standards": ("standards", None),
    "standard": ("standards/{row_id}", "standard"),
    "stages": ("stages", None),
    "stage": ("stages/{row_id}", "stage"),
    "unit": ("acceptance-units/{row_id}", "unit"),
    "reports": ("expert-reports", None),
    "report": ("expert-reports/{row_id}", "report"),
    "link": ("evidence-links/{row_id}", "link"),
    "surveys": ("preservation", None),
    "survey": ("preservation/{row_id}", "before"),
    "action": ("preservation/{row_id}/action", "before"),
    "pair": ("preservation/{row_id}/pair", "after"),
    "targets": ("certifications", None),
    "target": ("certifications/{row_id}", "target"),
    "transition": ("certifications/{row_id}/transition", "target"),
    "credits": ("certifications/{row_id}/credits", "target"),
    "credit": ("credits/{row_id}", "credit"),
}


def of(key: str, row: str | None = None) -> str:
    """The path in the shared project."""
    tail, kind = WRITES[key]
    row = row or (f"{kind}_shared" if kind else None)
    return SHARED + (tail.replace("{row_id}", f"{{{row}}}") if row else tail)


METHODS = {
    "standards": ("POST",),
    "standard": ("PATCH", "DELETE"),
    "stages": ("POST",),
    "stage": ("PATCH", "DELETE"),
    "unit": ("DELETE",),
    "reports": ("POST",),
    "report": ("PATCH", "DELETE"),
    "link": ("DELETE",),
    "surveys": ("POST",),
    "survey": ("PATCH", "DELETE"),
    "action": ("POST",),
    "pair": ("POST",),
    "targets": ("POST",),
    "target": ("PATCH", "DELETE"),
    "transition": ("POST",),
    "credits": ("POST",),
    "credit": ("PATCH", "DELETE"),
}
#: The writes that need the right to manage, which an editor does not hold.
MANAGED = {"standards", "standard", "stages", "stage", "unit", "targets", "target", "transition", "credits"}
KEYS = [(method, key) for key, methods in METHODS.items() for method in methods]


def managed(method: str, key: str) -> bool:
    return key in MANAGED or (method, key) == ("DELETE", "credit")


def declared(method: str, key: str) -> str:
    return f"{method} {P}{WRITES[key][0]}"


RECORDS = {
    declared(method, key): P + WRITES[key][0].replace("{row_id}", "{" + WRITES[key][1] + "_shared}")
    for method, key in KEYS
    if WRITES[key][1]
}
BASE = {
    declared(method, key): SHARED + WRITES[key][0].replace("{row_id}", "{" + WRITES[key][1] + "_shared}")
    for method, key in KEYS
    if WRITES[key][1]
}
_MANAGERS = Reader(("manager", "lead", "clerk", "stranger", "superuser"), refused=403)
READERS = {declared(method, key): _MANAGERS for method, key in KEYS if managed(method, key)}
BODY = {
    "POST " + P + "standards": {"code": "EN 206"},
    "PATCH " + P + "standards/{row_id}": {"title": "Concrete"},
    "POST " + P + "stages": {"code": "handover", "order": 5},
    "PATCH " + P + "stages/{row_id}": {"name_override": "Renamed"},
    "POST " + P + "expert-reports": {"subject": "Acoustics"},
    "PATCH " + P + "expert-reports/{row_id}": {"subject": "Renamed"},
    "POST " + P + "preservation": {"subject_kind": "trees", "subject_ref": "T-1"},
    "PATCH " + P + "preservation/{row_id}": {"parcel": "12/3"},
    "POST " + P + "preservation/{row_id}/action": {"action": "invite"},
    "POST " + P + "preservation/{row_id}/pair": {"before_id": "{before_shared}"},
    "POST " + P + "certifications": {"scheme_code": "dgnb_new_construction", "target_level": "gold"},
    "PATCH " + P + "certifications/{row_id}": {"registration_no": "R-1"},
    "POST " + P + "certifications/{row_id}/transition": {"action": "register"},
    "POST " + P + "certifications/{row_id}/credits": {"items": [{"credit_code": "SOC1.1"}]},
    "PATCH " + P + "credits/{row_id}": {"category": "ecology"},
}

NOTHING = "00000000-0000-4000-8000-00000000dead"
QUERY = {"GET " + P + "options": "?kind=contact"}
RECORDS["DELETE " + P + "proofs/{row_id}"] = P + "proofs/{proof_shared}"
BASE["DELETE " + P + "proofs/{row_id}"] = SHARED + "proofs/{proof_shared}"
READERS |= dict.fromkeys(
    ("DELETE " + P + "proofs/{row_id}", "POST " + P + "stages/apply-catalogue", "POST " + P + "requirements"), _MANAGERS
)
BODY["POST " + P + "requirements"] = {"category": "quality.energy", "entity": "x", "attribute": "y"}


def write(name: str, method: str, path: str, body=None, expect: int = 200, who: str | None = None, **how) -> Case:
    key_managed = "/evidence-links/" not in path and "/expert-reports" not in path and "/preservation" not in path
    who = who or ("manager" if key_managed else "ann")
    how.setdefault("by", "rust" if expect < 300 else "python")
    if expect >= 300:
        how.setdefault("leaves", {})
    return Case(name, path, method=method, body=body, expect=expect, who=who, **how)


def one(kind: str, table: str, count: int = 1) -> dict[str, int]:
    return {f"{kind} {table}": count}


STANDARD, STAGE, REPORT = "oe_qconcept_standard", "oe_qconcept_stage_def", "oe_qconcept_expert_report"
SURVEY, TARGET, CREDIT = "oe_qconcept_preservation", "oe_qconcept_cert_target", "oe_qconcept_credit"
LINK = "oe_qconcept_evidence_link"
NEW_SURVEY = {"subject_kind": "heritage", "subject_ref": "S-1"}
NEW_TARGET = {"scheme_code": "leed_bd_c", "target_level": "silver"}

CASES += [
    write(
        "add a standard",
        "POST",
        of("standards"),
        {"code": " EN 1990 ", "title": "Grundlagen", "family_code": "en", "mandate": "statute", "package_refs": []},
        201,
        leaves=one("INSERT", STANDARD),
        check=lambda body: body["code"] == "EN 1990" and body["can"] == {"edit": True, "delete": True},
    ),
    write("add a standard, defaults", "POST", of("standards"), {"code": "X"}, 201, leaves=one("INSERT", STANDARD)),
    write("add a standard with a package", "POST", of("standards"), {"code": "X", "package_refs": ["p"]}, 422),
    write("add a standard, unknown mandate", "POST", of("standards"), {"code": "X", "mandate": "law"}, 422),
    write("add a standard, unknown field", "POST", of("standards"), {"code": "X", "colour": "red"}, 422),
    write("add a standard without a code", "POST", of("standards"), {"title": "X"}, 422),
    write("add a standard to a binding plan", "POST", ROOT + "{mine}/standards", {"code": "X"}, 409, "admin"),
    write("add a standard without the right", "POST", of("standards"), {"code": "X"}, 403, "ann"),
    write(
        "change a standard",
        "PATCH",
        of("standard"),
        {"title": "Beton", "source_url": "https://example.org/1045", "package_refs": ["a"], "family_code": None},
        leaves=one("UPDATE", STANDARD),
    ),
    write(
        "change a standard to what it is", "PATCH", of("standard"), {"code": "DIN 1045", "package_refs": []}, leaves={}
    ),
    write("change a standard, nothing sent", "PATCH", of("standard"), {}, leaves={}),
    write("change a standard, null title", "PATCH", of("standard"), {"title": None}, 422),
    write("change a standard of another project", "PATCH", of("standard", "standard_own"), {"title": "X"}, 404),
    write("change no standard", "PATCH", of("standard", NOTHING), {"title": "X"}, 404),
    write("remove a standard", "DELETE", of("standard"), expect=204, leaves=one("DELETE", STANDARD)),
    write("remove a standard of another project", "DELETE", of("standard", "standard_own"), expect=404),
    write(
        "add a stage",
        "POST",
        of("stages"),
        {
            "code": "l2_tests",
            "order": 7,
            "owner_user_id": "{ben}",
            "preconditions": [{"code": "proofs_delivered"}, {"code": "systems_released", "params": {"n": 2}}],
            "evidence_types": ["photo"],
        },
        201,
        leaves=one("INSERT", STAGE),
        check=lambda body: body["order"] == 7 and body["release_user_ids"] == [] and "can" not in body,
    ),
    write("add a stage, defaults", "POST", of("stages"), {"code": "l3", "order": 0}, 201, leaves=one("INSERT", STAGE)),
    write("add a stage with a code twice", "POST", of("stages"), {"code": "spare", "order": 1}, 409),
    write("add a stage, code with capitals", "POST", of("stages"), {"code": "L9", "order": 1}, 422),
    write("add a stage, order too high", "POST", of("stages"), {"code": "l9", "order": 1001}, 422),
    write(
        "add a stage for a stranger", "POST", of("stages"), {"code": "l9", "order": 1, "owner_user_id": NOTHING}, 404
    ),
    write(
        "change a stage",
        "PATCH",
        of("stage"),
        {
            "order": 3,
            "owner_user_id": "{ben}",
            "release_party_role": "tpi",
            "release_user_ids": ["{ben}"],
            "applies_to": {"mode": "all"},
        },
        leaves=one("UPDATE", STAGE),
    ),
    write("change a stage to what it is", "PATCH", of("stage"), {"order": 30, "applies_to": {}}, leaves={}),
    write("change a stage, null order", "PATCH", of("stage"), {"order": None}, 422),
    write("change a stage of another project", "PATCH", of("stage", "stage_own"), {"order": 1}, 404),
    write(
        "remove a stage",
        "DELETE",
        of("stage"),
        expect=204,
        leaves={**one("DELETE", STAGE), **one("DELETE", "oe_qconcept_stage_progress")},
    ),
    write("remove a stage in use", "DELETE", of("stage", "used_stage"), expect=409),
    write("remove a stage of another project", "DELETE", of("stage", "stage_own"), expect=404),
    write("remove a unit", "DELETE", of("unit"), expect=204, leaves=one("DELETE", "oe_qconcept_acceptance_unit")),
    write("remove a unit of another project", "DELETE", of("unit", "unit_own"), expect=404),
    write(
        "remove a unit of a binding plan",
        "DELETE",
        ROOT + "{mine}/acceptance-units/{unit_mine}",
        expect=409,
        who="admin",
    ),
    write(
        "add a report",
        "POST",
        of("reports"),
        {
            "subject": "Facade",
            "expert_contact_id": "{contact_ann}",
            "trigger": "periodic",
            "frequency": "monthly",
            "due_dates": ["2026-06-01", "2026-07-01"],
            "commitment_ref": "C-1",
            "state": "commissioned",
        },
        201,
        leaves=one("INSERT", REPORT),
        check=lambda body: body["can"]["link_evidence"] is True and "expert_contact_label" not in body,
    ),
    write(
        "add a report with a contact of another",
        "POST",
        of("reports"),
        {"subject": "X", "expert_contact_id": "{contact_manager}"},
        404,
    ),
    write("add a report, unknown trigger", "POST", of("reports"), {"subject": "X", "trigger": "never"}, 422),
    write("add a report, no subject", "POST", of("reports"), {"subject": "  "}, 422),
    write("add a report without the right", "POST", of("reports"), {"subject": "X"}, 403, "viewer"),
    write(
        "change a report",
        "PATCH",
        of("report"),
        {"due_dates": ["2026-08-01"], "state": "completed", "commitment_ref": "C-2", "trigger": "on_defect"},
        leaves=one("UPDATE", REPORT),
    ),
    write("change a report, null dates", "PATCH", of("report"), {"due_dates": None}, 422),
    write("change a report of another project", "PATCH", of("report", "report_own"), {"subject": "X"}, 404),
    write(
        "remove a report", "DELETE", of("report"), expect=204, leaves={**one("DELETE", REPORT), **one("DELETE", LINK)}
    ),
    write("remove no report", "DELETE", of("report", NOTHING), expect=404),
    write("remove a link", "DELETE", of("link"), expect=204, leaves=one("DELETE", LINK)),
    write("remove a link of another project", "DELETE", of("link", "link_own"), expect=404),
    write(
        "add a survey",
        "POST",
        of("surveys"),
        {
            **NEW_SURVEY,
            "phase": "after",
            "paired_with_id": "{before_shared}",
            "address": "Hauptstraße 1",
            "owner_contact_id": "{contact_ann}",
            "influence_triggers": ["piling", "vibration"],
            "methods": ["photo"],
            "planned_date": "2026-09-01",
            "lat": "48.1",
            "lng": 11.5,
        },
        201,
        leaves=one("INSERT", SURVEY),
        check=lambda body: body["lat"] == "48.1" and body["can"]["invite"] is True,
    ),
    write("add a survey, defaults", "POST", of("surveys"), NEW_SURVEY, 201, leaves=one("INSERT", SURVEY)),
    write("add a survey, latitude too high", "POST", of("surveys"), {**NEW_SURVEY, "lat": "91"}, 422),
    write("add a survey, unknown kind", "POST", of("surveys"), {**NEW_SURVEY, "subject_kind": "moon"}, 422),
    write(
        "add a survey paired with another subject",
        "POST",
        of("surveys"),
        {**NEW_SURVEY, "subject_ref": "Z", "paired_with_id": "{before_shared}"},
        422,
    ),
    write(
        "add a survey paired with another project",
        "POST",
        of("surveys"),
        {**NEW_SURVEY, "paired_with_id": "{before_own}"},
        404,
    ),
    write(
        "change a survey",
        "PATCH",
        of("survey"),
        {"address": "Ring 2", "lat": "50.5", "methods": ["crack_mapping"], "planned_date": None},
        leaves=one("UPDATE", SURVEY),
    ),
    write(
        "change a survey, coordinates kept",
        "PATCH",
        of("survey", "surveyed_shared"),
        {"parcel": "9"},
        leaves=one("UPDATE", SURVEY),
    ),
    write("change a survey to what it is", "PATCH", of("survey", "surveyed_shared"), {"lat": "52.52"}, leaves={}),
    write("change a survey, null parcel", "PATCH", of("survey"), {"parcel": None}, 422),
    write("change a survey of another project", "PATCH", of("survey", "before_own"), {"parcel": "1"}, 404),
    *(
        write(
            f"survey: {action}",
            "POST",
            of("action", row),
            {"action": action, **more},
            leaves={**one("UPDATE", SURVEY), **one("INSERT", "oe_activity_log")},
        )
        for action, row, more in (
            ("invite", "before_shared", {"on": "2026-05-04"}),
            ("record_survey", "before_shared", {"owner_acknowledged": True}),
            ("refuse_access", "before_shared", {"note": "Kein Zutritt"}),
            ("issue_report", "surveyed_shared", {}),
            ("close", "refused_shared", {}),
        )
    ),
    write("survey: a step not open", "POST", of("action"), {"action": "close"}, 409),
    write("survey: refusal without a note", "POST", of("action"), {"action": "refuse_access"}, 422),
    write("survey: a day to come", "POST", of("action"), {"action": "invite", "on": "2999-01-01"}, 422),
    write("survey: unknown step", "POST", of("action"), {"action": "burn"}, 422),
    write("survey: another project", "POST", of("action", "before_own"), {"action": "invite"}, 404),
    write("pair a survey", "POST", of("pair"), {"before_id": "{before_shared}"}, leaves=one("UPDATE", SURVEY)),
    write(
        "pair a survey that is not after", "POST", of("pair", "before_shared"), {"before_id": "{before_shared}"}, 422
    ),
    write("pair with a survey of another project", "POST", of("pair"), {"before_id": "{before_own}"}, 404),
    write(
        "remove a survey", "DELETE", of("survey"), expect=204, leaves={**one("DELETE", SURVEY), **one("DELETE", LINK)}
    ),
    write("remove a survey acted on", "DELETE", of("survey", "surveyed_shared"), expect=409),
    write("remove a survey of another project", "DELETE", of("survey", "before_own"), expect=404),
    write(
        "add a target",
        "POST",
        of("targets"),
        {**NEW_TARGET, "scheme_version": "v4.1", "points_available": "110", "assessor_contact_id": "{contact_manager}"},
        201,
        leaves=one("INSERT", TARGET),
        check=lambda body: body["points_available"] == "110" and body["points_targeted"] == "0",
    ),
    write("add a target, unknown scheme", "POST", of("targets"), {**NEW_TARGET, "scheme_code": "nothing"}, 422),
    write("add a target, unknown level", "POST", of("targets"), {**NEW_TARGET, "target_level": "wood"}, 422),
    write("add a target, no points", "POST", of("targets"), {**NEW_TARGET, "points_available": 0}, 422),
    write(
        "change a target",
        "PATCH",
        of("target"),
        {"target_level": "platinum", "points_available": "120.5", "scheme_version": "2023"},
        leaves=one("UPDATE", TARGET),
    ),
    write("change a target, nothing sent", "PATCH", of("target"), {}, leaves={}),
    write("change a target, unknown level", "PATCH", of("target"), {"target_level": "wood"}, 422),
    write("change a target of another project", "PATCH", of("target", "target_own"), {"registration_no": "1"}, 404),
    write(
        "register a target",
        "POST",
        of("transition"),
        {"action": "register", "on": "2026-05-04"},
        leaves=one("UPDATE", TARGET),
    ),
    write(
        "certify a target",
        "POST",
        of("transition", "assessed_shared"),
        {"action": "certify", "achieved_level": "platinum"},
        leaves=one("UPDATE", TARGET),
    ),
    write(
        "miss a level",
        "POST",
        of("transition", "assessed_shared"),
        {"action": "miss_level", "achieved_level": "bronze"},
        leaves=one("UPDATE", TARGET),
    ),
    write(
        "abandon a target",
        "POST",
        of("transition"),
        {"action": "abandon", "rationale": "Budget"},
        leaves=one("UPDATE", TARGET),
    ),
    write("abandon without a reason", "POST", of("transition"), {"action": "abandon"}, 422),
    write(
        "certify below the target",
        "POST",
        of("transition", "assessed_shared"),
        {"action": "certify", "achieved_level": "bronze"},
        422,
    ),
    write("certify too early", "POST", of("transition"), {"action": "certify", "achieved_level": "gold"}, 409),
    write("step on a target of another project", "POST", of("transition", "target_own"), {"action": "register"}, 404),
    write(
        "remove a target",
        "DELETE",
        of("target"),
        expect=204,
        leaves={**one("DELETE", TARGET), **one("DELETE", CREDIT, 3), **one("DELETE", LINK, 3)},
    ),
    write("remove a target of another project", "DELETE", of("target", "target_own"), expect=404),
    write(
        "add credits",
        "POST",
        of("credits"),
        {"items": [{"credit_code": "A", "points_targeted": "2.5", "owner_user_id": "{ben}"}, {"credit_code": "B"}]},
        201,
        leaves=one("INSERT", CREDIT, 2),
        check=lambda body: [i["points_targeted"] for i in body["items"]] == ["2.5", "0"],
    ),
    write("add a credit twice", "POST", of("credits"), {"items": [{"credit_code": "ENV1.1"}]}, 409),
    write("add no credits", "POST", of("credits"), {"items": []}, 422),
    write(
        "add a credit with a float",
        "POST",
        of("credits"),
        {"items": [{"credit_code": "F", "points_targeted": 1.5}]},
        422,
    ),
    write(
        "add credits to another project", "POST", of("credits", "target_own"), {"items": [{"credit_code": "A"}]}, 404
    ),
    write(
        "change a credit",
        "PATCH",
        of("credit"),
        {"points_targeted": "8", "points_achieved": "1.25", "owner_user_id": "{ben}", "action": "submit_evidence"},
        who="manager",
        leaves=one("UPDATE", CREDIT),
    ),
    write(
        "credit: submit as editor",
        "PATCH",
        of("credit"),
        {"action": "submit_evidence"},
        who="ann",
        leaves=one("UPDATE", CREDIT),
    ),
    write(
        "credit: achieve",
        "PATCH",
        of("credit", "submitted_shared"),
        {"action": "achieve", "points_achieved": "3"},
        who="manager",
        leaves=one("UPDATE", CREDIT),
    ),
    write(
        "credit: reinstate",
        "PATCH",
        of("credit", "dropped_shared"),
        {"action": "reinstate"},
        who="ann",
        leaves=one("UPDATE", CREDIT),
    ),
    write(
        "credit: editor may not decide", "PATCH", of("credit", "submitted_shared"), {"action": "achieve"}, 403, "ann"
    ),
    write("credit: a step not open", "PATCH", of("credit"), {"action": "achieve"}, 409, "manager"),
    write("credit: negative points", "PATCH", of("credit"), {"points_targeted": "-1"}, 422, "manager"),
    write("change a credit of another project", "PATCH", of("credit", "credit_own"), {"category": "x"}, 404, "manager"),
    write(
        "remove a credit",
        "DELETE",
        of("credit"),
        expect=204,
        who="manager",
        leaves={**one("DELETE", CREDIT), **one("DELETE", LINK)},
    ),
    write("remove a credit without the right", "DELETE", of("credit"), expect=403, who="ann"),
    write("remove a credit of another project", "DELETE", of("credit", "credit_own"), expect=404, who="manager"),
]


def found(body: Any) -> list[str]:
    return [finding["code"] for finding in body["findings"]]


CATALOGUES = SHARED + "catalogues"
LISTS = SHARED + "certifications"
CASES += [
    Case(
        "catalogues",
        CATALOGUES,
        who="manager",
        check=lambda body: (
            body["can"] == {"pin": True} and [i["id"] for i in body["items"] if i["pinned"]] == ["neutral"]
        ),
    ),
    Case("catalogues, editor", CATALOGUES, check=lambda body: body["can"] == {"pin": False}),
    Case("catalogues, German", CATALOGUES, headers={"Accept-Language": "de"}),
    Case("catalogues, stranger", CATALOGUES, who="stranger", expect=404),
    Case("catalogues of a binding concept", ROOT + "{mine}/catalogues", who="admin"),
    Case("certifications", LISTS, who="manager", check=lambda body: found(body) == ["certification_target_at_risk"]),
    Case("certifications, editor", LISTS, check=lambda body: body["total"] == 2),
    Case("certifications, viewer", LISTS, who="viewer"),
    Case("certifications, stranger", LISTS, who="stranger", expect=404),
    Case("certifications of nothing", ROOT + NOTHING + "/certifications", expect=404),
]
PROOF, ACTIVITY = "5b0c8e21-7d4a-4f19-a3e6-92c4b1f05d87", "a8f3d6b0-2c51-49e7-8b1d-6f09e4c7a312"


async def proven(world: World) -> None:
    """One proof with evidence in the shared project, and a schedule to offer."""
    project = world.projects["shared"]
    await world.fill("oe_qconcept_proof", id=PROOF, project_id=project)
    link = {"owner_kind": "proof", "owner_id": PROOF, "link_kind": "cc_inspection"}
    await world.fill(
        "oe_qconcept_evidence_link",
        project_id=project,
        link_id="d" * 36,
        note="",
        created_by=world.people["ann"],
        **link,
    )
    schedule = await world.fill("oe_schedule_schedule", project_id=project, name="Rohbau")
    for row, code, name in ((ACTIVITY, "1.2", "Bodenplatte"), (str(uuid.uuid4()), "1.1", "Gründung straße")):
        await world.fill("oe_schedule_activity", id=row, schedule_id=schedule, wbs_code=code, name=name)


def labels(body: Any) -> list[str]:
    return [item["label"] for item in body["items"]]


OPTIONS = SHARED + "options"
PROOFS = SHARED + "proofs/" + PROOF
APPLY = SHARED + "stages/apply-catalogue"
REQUIREMENTS = SHARED + "requirements"
NEW_REQUIREMENT = {"category": "quality.energy", "entity": " Gebäude ", "attribute": "Endenergie"}
ITEM = "oe_requirements_item"

CASES += [
    Case(
        "options, schedule",
        OPTIONS + "?kind=schedule_activity",
        check=lambda body: labels(body) == ["1.1 Gründung straße", "1.2 Bodenplatte"],
        before=proven,
    ),
    Case("options, schedule searched", OPTIONS + "?kind=schedule_activity&q=STRASSE&limit=1"),
    Case("options, contacts", OPTIONS + "?kind=contact", who="manager"),
    Case("options, contacts of the editor", OPTIONS + "?kind=contact&q=of%20ann"),
    Case("options, contacts of everyone", OPTIONS + "?kind=contact&owner_kind=proof&owner_id=" + PROOF, who="admin"),
    Case("options, plant", OPTIONS + "?kind=plant_item", check=lambda body: body["available"] is False),
    Case("options, records of another module", OPTIONS + "?kind=retest_of", by="python"),
    Case("options without a kind", OPTIONS, expect=422, by="python"),
    Case("options of an unknown kind", OPTIONS + "?kind=luck", expect=422, by="python"),
    Case("options beyond the limit", OPTIONS + "?kind=contact&limit=201", expect=422, by="python"),
    Case("options, stranger", OPTIONS + "?kind=contact", who="stranger", expect=404),
    write("remove a proof as editor", "DELETE", PROOFS, expect=403, who="ann"),
    write(
        "remove a proof",
        "DELETE",
        PROOFS,
        expect=204,
        leaves={**one("DELETE", "oe_qconcept_proof"), **one("DELETE", LINK)},
    ),
    write("remove a proof that is none", "DELETE", SHARED + "proofs/{standard_shared}", expect=404),
    write(
        "remove a proof of another project",
        "DELETE",
        SHARED.replace("shared", "own") + "proofs/" + PROOF,
        expect=404,
        by="rust",
    ),
    write("add the stages of the catalogue", "POST", APPLY, leaves=one("INSERT", STAGE, 7)),
    write("add the stages of the catalogue as editor", "POST", APPLY, expect=403, who="ann"),
    write("add a requirement", "POST", REQUIREMENTS, NEW_REQUIREMENT, 201, leaves=one("INSERT", ITEM)),
    write(
        "add a requirement, everything sent",
        "POST",
        REQUIREMENTS,
        {
            **NEW_REQUIREMENT,
            "constraint_value": "≤ 55",
            "unit": "kWh/(m²a)",
            "source_ref": "GEG",
            "verification_method": "test",
            "rationale": "Förderung",
        },
        201,
        leaves=one("INSERT", ITEM),
    ),
    write("add a requirement without an entity", "POST", REQUIREMENTS, {"category": "quality.energy"}, 422),
    write("add a requirement of another kind", "POST", REQUIREMENTS, {**NEW_REQUIREMENT, "category": "general"}, 422),
    write("add a requirement as editor", "POST", REQUIREMENTS, NEW_REQUIREMENT, 403, "ann"),
]

CONDITIONS = SHARED + "permit-conditions"


async def permitted(world: World) -> None:
    """Two permits of the shared project and one condition in every state a check is derived from."""
    project = world.projects["shared"]
    states = ("open", "evidence_submitted", "discharge_applied", "breach", "discharged", "in_compliance", "waived")
    permits = []
    for n, reference in enumerate(("b-2", "B-1"), 1):
        requirement = await world.fill(
            "oe_permits_requirement",
            project_id=project,
            permit_type_code="building_permit",
            title=f"Quality {n}",
            applicable=True,
            sort_order=n,
        )
        permits.append(
            await world.fill(
                "oe_permits_permit",
                project_id=project,
                requirement_id=requirement,
                application_id=str(uuid.uuid4()),
                decision_id=str(uuid.uuid4()),
                permit_type_code="building_permit",
                reference=reference,
                scope="full",
                status="in_force",
                security_currency="",
                revocable=False,
            )
        )
    for n, state in enumerate((*states, "not_triggered", "superseded"), 1):
        await world.fill(
            "oe_permits_condition",
            project_id=project,
            permit_id=permits[n % 2],
            number=str(n),
            text=f"Auflage {n}",
            trigger="before_start" if n % 3 else "during",
            due_date=date(2026, 5, n),
            status=state,
            confirmed=n != 2,
            source="manual",
        )


CASES += [
    Case(
        "permit conditions",
        CONDITIONS,
        before=permitted,
        check=lambda body: body["summary"]["total"] == 7 and body["available"],
    ),
    Case("permit conditions, viewer", CONDITIONS, who="viewer"),
    Case("permit conditions, stranger", CONDITIONS, who="stranger", expect=404),
    Case("permit conditions of nothing", ROOT + NOTHING + "/permit-conditions", expect=404),
]

# Last: they take the concept of "mine" away.
CASES += catalogues.pinned("oe_qconcept_concept", ROOT + "{}/concept/catalogue", 200)
