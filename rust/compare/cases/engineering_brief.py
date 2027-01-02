"""Engineering brief: the concept items, the space programme, the gates and the issues of the specification."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import catalogues
from kit import Case, World

TABLES = [
    "oe_engbrief_issue",
    "oe_engbrief_concept",
    "oe_engbrief_programme",
    "oe_engbrief_study",
    "oe_engbrief_milestone",
    "oe_documents_document",
    "oe_engbrief_brief",
    "oe_requirements_item",
    "oe_requirements_set",
    *catalogues.TABLES,
]
OWN = "ca7a0002-0000-4000-8000-00000000000{}"
#: The rows that are changed by name.
RECORD = "ca7a0003-0000-4000-8000-0000000000{}"
#: The line of the space programme that the changes are made to.
LINE = "7e020000-0000-4000-8000-000000000001"
OPEN_ITEM, AGREED_ITEM, BARE_ITEM, FOREIGN_ITEM = (RECORD.format(n) for n in (11, 12, 13, 21))
EARLY, PROOF = RECORD.format(31), RECORD.format(32)
PLAIN_STUDY, FILED_STUDY, REPORT = RECORD.format(41), RECORD.format(42), RECORD.format(51)
ROOT = "/api/v1/engineering-brief/projects"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)


async def brief(world: World, project: str, requirement_set: str | None = None, **pin: Any) -> str:
    return await world.add(
        "oe_engbrief_brief",
        project_id=world.projects[project],
        **{"catalogue_source": "shipped", "catalogue_id": "neutral", "catalogue_version": 1, **pin},
        status="draft",
        title="",
        summary="",
        approval_source="",
        bound_snapshot="{}",
        version=1,
        requirement_set_id=requirement_set,
    )


# The sets belong to the requirements module, so their project is one its cases do not list.
REQUIREMENT = "9c000000-0000-4000-8000-00000000000{}"


async def requirements(world: World) -> tuple[str, list[str]]:
    of_set = await world.add(
        "oe_requirements_set",
        project_id=world.projects["archived"],
        name="Brief set",
        description="",
        source_type="manual",
        source_filename="",
        status="draft",
        created_by="",
    )
    ids = []
    for at, entity in enumerate(("Außenwand", "Door", "Roof")):
        ids.append(
            await world.add(
                "oe_requirements_item",
                id=REQUIREMENT.format(at),
                requirement_set_id=of_set,
                entity=entity,
                attribute="U-value",
                constraint_type="equals",
                category="general",
                source_ref="",
                status="open",
                notes="",
                created_by="",
                constraint_value="0.24",
                unit="W/m2K" if at else "",
                priority="should" if at else "must",
                created_at=START + timedelta(minutes=at),
            )
        )
    return of_set, ids


async def seed(world: World) -> None:
    await catalogues.seed(world, "engineering_brief_model", OWN)
    of_set, ids = await requirements(world)
    # The general project cases read the requirements of every project.
    await brief(world, "own", of_set, catalogue_id="de")
    for project in ("company", "archived"):
        await brief(world, project, of_set)
    await brief(world, "mine")
    world.objects |= {"concept_id_shared": AGREED_ITEM, "milestone_id_shared": EARLY, "study_id_shared": PLAIN_STUDY}
    for project in ("shared", "foreign"):
        brief_id = await brief(world, project, of_set)
        of = {"project_id": world.projects[project], "brief_id": brief_id}
        concept = {"topic_code": "structure", "description": "", "decision": "", "status": "open", **of}
        for code, order, extra in (
            ("CON-002", 0, {"title": "Tragwerk", "requirement_ids": json.dumps([ids[0], ids[2], str(of["brief_id"])])}),
            (
                "CON-001",
                1,
                {"title": "Façade", "decision": "timber", "status": "agreed", "requirement_ids": json.dumps(ids)},
            ),
            ("CON-000", 1, {"title": "", "requirement_ids": "[]"}),
        ):
            row = {"CON-002": OPEN_ITEM, "CON-001": AGREED_ITEM, "CON-000": BARE_ITEM}[code]
            if project == "foreign":
                row = FOREIGN_ITEM if code == "CON-002" else str(uuid.uuid4())
            await world.add("oe_engbrief_concept", id=row, code=code, sort_order=order, **{**concept, **extra})
        if project == "shared":
            await registers(world, of)
        for code, order, quantity, basis in (
            ("PRG-001", 0, "1250.5", "Raumprogramm"),
            ("PRG-002", 1, "0", ""),
            ("PRG-003", 1, "99999999999999.9999", ""),
        ):
            await world.add(
                "oe_engbrief_programme",
                id=LINE if (project, code) == ("shared", "PRG-001") else str(uuid.uuid4()),
                code=code,
                kind_code="office",
                label="Büro " + code,
                unit="m2",
                quantity=Decimal(quantity),
                basis=basis,
                sort_order=order,
                created_at=START,
                **of,
            )
    for project in ("own", "company", "archived", "foreign"):
        await one_of_each(world, project)


async def one_of_each(world: World, project: str) -> None:
    """A concept item, a milestone and a study in a project that only the general cases change."""
    sql = "SELECT id FROM oe_engbrief_brief WHERE project_id = $1"

    async def add(what: str, **values: Any) -> None:
        of = {"project_id": world.projects[project], "brief_id": await world.db.fetchval(sql, world.projects[project])}
        world.objects[f"{what}_id_{project}"] = await world.fill(f"oe_engbrief_{what}", **of, **values)

    agreed = {"title": "Dach", "decision": "x", "status": "agreed", "requirement_ids": "[]"}
    await add("concept", code="CON-009", topic_code="structure", **agreed)
    await add("milestone", code="M-01", kind_code="gate", name="Dach")
    await add("study", code="ST-1", kind="suitability", title="Dach", conclusion="open")


async def registers(world: World, of: dict[str, str]) -> None:
    """The studies and the milestones of the shared project."""
    for row, code, successor in ((PROOF, "M-02", None), (EARLY, "M-01", PROOF)):
        await world.fill(
            "oe_engbrief_milestone", id=row, code=code, kind_code="gate", name=code, successor_id=successor, **of
        )
    for row, code, extra in (
        (PLAIN_STUDY, "ST-1", {}),
        (FILED_STUDY, "ST-2", {"study_date": date(2026, 4, 1), "document_id": REPORT}),
    ):
        study = {"kind": "suitability", "title": "Lage " + code, "scope": "", "author": "", "result": ""}
        await world.fill("oe_engbrief_study", id=row, code=code, conclusion="open", **study, **extra, **of)


async def with_report(world: World) -> None:
    """The document a study can name. Other modules count the documents, so it is not seeded."""
    await world.fill("oe_documents_document", id=REPORT, project_id=world.projects["shared"])


CASES = [
    Case(f"{name} of {project}", f"{ROOT}/{{{project}}}/{name}", who="lead" if project != "shared" else "ann")
    for name in ("concept", "programme")
    for project in ("shared", "own", "archived")
]
REQUIREMENTS = f"{ROOT}/{{shared}}/requirements"
CASES += [
    Case("requirements", REQUIREMENTS, check=lambda body: body["total"] == 3 and body["items"][0]["answered_by"]),
    Case("requirements of a brief without a set", f"{ROOT}/{{mine}}/requirements", who="admin"),
    Case("requirements of a brief that has nothing", f"{ROOT}/{{own}}/requirements", who="lead"),
]
PINNED, SPECIFICATION = ROOT + "/{}/catalogue", ROOT + "/{}/specification"
LABELLED = ["strategy_to_brief", "brief_to_concept"]
CASES += [
    *catalogues.listed("/api/v1/engineering-brief/catalogues", 2),
    Case("pinned catalogue", PINNED.format("{shared}"), check=lambda body: body["priorities"][0] == "must"),
    Case("pinned catalogue of a country", PINNED.format("{own}"), who="lead", check=lambda body: body["id"] == "de"),
    *catalogues.pinned("oe_engbrief_brief", PINNED, 404),
]
EMPTY = [
    Case(f"no {name}", f"{ROOT}/{{shared}}/{name}", check=lambda body: body["total"] == 0 and body["limit"] == 0)
    for name in ("concept", "programme")
]
EMPTY += [
    Case("no gates", ROOT + "/{shared}/gates", check=lambda body: body["total"] == 0),
    Case("no brief to specify", SPECIFICATION.format("{shared}"), expect=404),
    Case(
        "no brief to specify, German", SPECIFICATION.format("{shared}"), expect=404, headers={"Accept-Language": "de"}
    ),
]

#: A project apart, for the requirements and the gates, which are rows of other modules.
APART = "9d000000-0000-4000-8000-000000000001"
SET = "9d000000-0000-4000-8000-000000000002"
ITEM = "9d000000-0000-4000-8000-0000000001{:02}"


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    world.projects["apart"] = APART
    world.objects["written"] = world.objects.pop("shared")
    await world.fill("oe_requirements_set", id=SET, project_id=APART, name="Pflichtenheft")
    for number, (entity, more) in enumerate(
        (
            ('Außenwand "Süd"\n', {"rationale": "«Ü» \U0001f3d7 \x7f", "unit": "W/(m²·K)", "constraint_value": "0.24"}),
            ("Tür", {"originator": "Bauherr", "phase": "design"}),
        )
    ):
        row = {"attribute": "U", "constraint_type": "equals", "category": "general", "priority": "must"}
        await world.fill(
            "oe_requirements_item",
            id=ITEM.format(9 - number),
            requirement_set_id=SET,
            entity=entity,
            status="open",
            **{**row, **more},
        )
    pinned = await brief(world, "apart")
    del world.projects["apart"]
    sql = "UPDATE oe_engbrief_brief SET requirement_set_id = $2 WHERE id = $1"
    await world.db.execute(sql, pinned, SET)
    for number in (1, 2):
        await world.fill(
            "oe_engbrief_issue",
            project_id=APART,
            brief_id=pinned,
            version_no=number,
            title=f"Ausgabe {number} «Ü»",
            issued_at=START.replace(day=number, microsecond=120 * (number - 1)),
            issued_by=world.people["ann"] if number == 1 else None,
            document_id=SET if number == 2 else None,
            requirements_hash="0" * 64,
            requirement_count=number,
        )
    await world.fill(
        "oe_governance_model", project_id=APART, catalogue_source="shipped", catalogue_id="neutral", catalogue_version=1
    )
    for order, code, values in (
        (2, "brief_to_concept", {"target_date": "2026-05-01T08:00"}),
        (1, "strategy_to_brief", {"status": "passed", "schedule_activity_id": SET}),
        (3, "own_gate", {}),
        (0, "old_gate", {"historic": True}),
    ):
        await world.fill(
            "oe_governance_gate",
            project_id=APART,
            catalogue_id="neutral",
            code=code,
            sort_order=order,
            **{"status": "open", **values},
        )


async def leave(world: World) -> None:
    tables = ("oe_engbrief_issue", "oe_engbrief_brief", "oe_governance_gate", "oe_governance_model")
    await world.db.execute("DELETE FROM oe_requirements_item WHERE requirement_set_id = $1", SET)
    await world.clear_apart(APART, *tables, "oe_requirements_set")


def pinned_to(**pin: Any):
    async def change(world: World) -> None:
        for name, value in pin.items():
            await world.db.execute(f"UPDATE oe_governance_model SET {name} = $2 WHERE project_id = $1", APART, value)

    return change


async def issued_as_it_is(world: World) -> None:
    """The newest issue gets the hash that Python counts for the requirements of now."""
    from types import SimpleNamespace

    from app.modules.engineering_brief.service import _requirement_dict, requirements_hash

    rows = await world.db.fetch("SELECT * FROM oe_requirements_item WHERE requirement_set_id = $1", SET)
    now = requirements_hash([_requirement_dict(SimpleNamespace(**dict(row))) for row in rows])
    sql = "UPDATE oe_engbrief_issue SET requirements_hash = $2 WHERE project_id = $1 AND version_no = 2"
    await world.db.execute(sql, APART, now)


async def requirement_changed(world: World) -> None:
    await world.db.execute("UPDATE oe_requirements_item SET status = 'verified' WHERE id = $1", ITEM.format(9))


async def none_left(world: World) -> None:
    await world.db.execute("UPDATE oe_engbrief_brief SET requirement_set_id = NULL WHERE project_id = $1", APART)


async def unspecified(world: World) -> None:
    """A brief without an issue. The cases of the pinned catalogue have removed the first one."""
    await world.db.execute("DELETE FROM oe_engbrief_brief WHERE project_id = $1", world.projects["mine"])
    await brief(world, "mine")


GATES, TOLD = ROOT + "/{written}/gates", SPECIFICATION.format("{written}")
CASES += [
    Case("gates", GATES, check=lambda b: [g["code"] for g in b["items"]] == [*LABELLED, "own_gate"]),
    Case("gates, German", GATES, headers={"Accept-Language": "de"}),
    Case("gates, stranger", GATES, who="stranger", expect=404),
    Case("gates of a project without", ROOT + "/{mine}/gates", check=lambda b: b["items"] == []),
    Case("gates of a model that is gone", GATES, before=pinned_to(catalogue_version=99)),
    Case("gates of a model of a company", GATES, expect=0, by="python", before=pinned_to(catalogue_source="tenant")),
    Case("specification, stale", TOLD, check=lambda b: b["stale"] is True and b["detail"] == "stale_since_v2"),
    Case(
        "specification, current",
        TOLD,
        before=issued_as_it_is,
        check=lambda b: b["current"] is True and b["detail"] == "v2" and b["requirement_count"] == 2,
    ),
    Case("specification, changed since", TOLD, before=requirement_changed, check=lambda b: b["stale"] is True),
    Case("specification without requirements", TOLD, before=none_left, check=lambda b: b["requirement_count"] == 0),
    Case("specification, viewer", TOLD, who="viewer"),
    Case("specification, stranger", TOLD, who="stranger", expect=404),
    Case(
        "nothing specified",
        SPECIFICATION.format("{mine}"),
        before=unspecified,
        check=lambda b: b["detail"] == "not_issued",
    ),
]

# ── Writes ──

OF = ROOT + "/{project_id}/"
ITEM_PATH, STUDY_PATH = OF + "concept/{concept_id}", OF + "studies/{study_id}"
MILESTONE_PATH, STATE_PATH = OF + "milestones/{milestone_id}", ITEM_PATH + "/status"
LINE_PATH = OF + "programme/{line_id}"
AT = ROOT + "/{shared}/"
LINE_AT = AT + "programme/" + LINE
CONCEPT_AT, STUDY_AT, MILESTONE_AT = AT + "concept/", AT + "studies/", AT + "milestones/"
BASE = {
    "PATCH " + ITEM_PATH: CONCEPT_AT + OPEN_ITEM,
    "DELETE " + ITEM_PATH: CONCEPT_AT + BARE_ITEM,
    "POST " + STATE_PATH: CONCEPT_AT + AGREED_ITEM + "/status",
    "PATCH " + STUDY_PATH: STUDY_AT + PLAIN_STUDY,
    "DELETE " + STUDY_PATH: STUDY_AT + PLAIN_STUDY,
    "DELETE " + MILESTONE_PATH: MILESTONE_AT + EARLY,
    "PATCH " + LINE_PATH: LINE_AT,
    "DELETE " + LINE_PATH: LINE_AT,
}
BODY = {
    "PATCH " + ITEM_PATH: {"title": "Neu"},
    "POST " + STATE_PATH: {"status": "open"},
    "PATCH " + STUDY_PATH: {"title": "Neu"},
    "PATCH " + LINE_PATH: {"label": "Neu"},
}
LOG = {"INSERT oe_activity_log": 1}
HEARD = "oe_integrations_delivery"


def brief_is(status: str):
    async def change(world: World) -> None:
        sql = "UPDATE oe_engbrief_brief SET status = $2 WHERE project_id = $1"
        await world.db.execute(sql, world.projects["shared"], status)

    return change


#: The review that one case has begun stays until the next one ends it.
DRAFT = brief_is("draft")


def write(method: str, name: str, path: str, expect: int, rows: dict[str, int], body: Any = None, **how: Any) -> Case:
    """A write that leaves `rows`, and nothing when it is refused."""
    how.setdefault("leaves", rows if expect < 300 else {})
    if expect >= 400:
        how.setdefault("by", "python")
    how.setdefault("before", DRAFT)
    # Rows a case prepares for itself are not left to the next one.
    how.setdefault("borrowed", how["before"] is not DRAFT)
    return Case(name, path, method=method, expect=expect, body=body, **how)


ITEM_SET = {"UPDATE oe_engbrief_concept": 1, **LOG}
LINE_SET = {"UPDATE oe_engbrief_programme": 1, **LOG}
STUDY_SET = {"UPDATE oe_engbrief_study": 1, **LOG}
OPEN_AT, AGREED_AT = CONCEPT_AT + OPEN_ITEM, CONCEPT_AT + AGREED_ITEM
FILED_AT, PLAIN_AT = STUDY_AT + FILED_STUDY, STUDY_AT + PLAIN_STUDY
IN_REVIEW = brief_is("in_review")
FULL_STUDY = {
    "kind": "site_analysis",
    "title": " Boden ",
    "scope": "s",
    "author": "a",
    "study_date": "2026-05-06",
    "result": "r",
    "conclusion": "conditional",
    "document_id": REPORT,
}

WRITES = [
    write("PATCH", "item: its texts", OPEN_AT, 200, ITEM_SET, {"title": " Neu ", "description": "d", "decision": "x"}),
    write("PATCH", "item: what it holds already", OPEN_AT, 200, LOG, {"title": "Tragwerk"}),
    write("PATCH", "item: no requirements", OPEN_AT, 200, ITEM_SET, {"requirement_ids": []}),
    write("PATCH", "item: a decision taken back", AGREED_AT, 200, ITEM_SET, {"decision": "  "}),
    write(
        "PATCH",
        "item: a requirement named twice, out of order",
        OPEN_AT,
        200,
        ITEM_SET,
        {"requirement_ids": [REQUIREMENT.format(at) for at in (1, 0, 1)]},
    ),
    write("PATCH", "item: an unknown requirement", OPEN_AT, 422, {}, {"requirement_ids": [OPEN_ITEM]}),
    write("PATCH", "item: a title that is null", OPEN_AT, 422, {}, {"title": None}),
    write("PATCH", "item: an unknown field", OPEN_AT, 422, {}, {"odd": 1}),
    write("PATCH", "item: of another project", CONCEPT_AT + FOREIGN_ITEM, 404, {}, {"title": "x"}),
    write("PATCH", "item: brief in review", OPEN_AT, 409, {}, {"title": "x"}, before=IN_REVIEW),
    write("PATCH", "item: stranger", OPEN_AT, 404, {}, {"title": "x"}, who="stranger", by="rust"),
    write("PATCH", "item: viewer", OPEN_AT, 403, {}, {"title": "x"}, who="viewer", by="rust"),
    write("POST", "state: agreed without a decision", OPEN_AT + "/status", 422, {}, {"status": "agreed"}),
    write("POST", "state: reopened", AGREED_AT + "/status", 200, ITEM_SET, {"status": "open"}),
    write("POST", "state: the one it is in", AGREED_AT + "/status", 409, {}, {"status": "agreed"}),
    write("POST", "state: in review", AGREED_AT + "/status", 409, {}, {"status": "open"}, before=IN_REVIEW),
    write("DELETE", "item: removed", CONCEPT_AT + BARE_ITEM, 204, {"DELETE oe_engbrief_concept": 1, **LOG}),
    write("DELETE", "item: removal of another's", CONCEPT_AT + FOREIGN_ITEM, 404, {}),
    write(
        "DELETE",
        "milestone: the one others lead to",
        MILESTONE_AT + PROOF,
        204,
        {"DELETE oe_engbrief_milestone": 1, "UPDATE oe_engbrief_milestone": 1, **LOG},
    ),
    write("DELETE", "milestone: unknown", MILESTONE_AT + OPEN_ITEM, 404, {}),
    write("PATCH", "study: every field", PLAIN_AT, 200, STUDY_SET, FULL_STUDY, before=with_report),
    write("PATCH", "study: unlinked", FILED_AT, 200, STUDY_SET, {"study_date": None, "document_id": None}),
    write("PATCH", "study: what it holds already", FILED_AT, 200, LOG, {"study_date": "2026-04-01"}),
    write("PATCH", "study: while in review", PLAIN_AT, 200, STUDY_SET, {"author": "b"}, before=IN_REVIEW),
    write("PATCH", "study: a document that is none", PLAIN_AT, 422, {}, {"document_id": OPEN_ITEM}),
    write("PATCH", "study: a kind that is null", PLAIN_AT, 422, {}, {"kind": None}),
    write("PATCH", "study: unknown", STUDY_AT + OPEN_ITEM, 404, {}, {"title": "x"}),
    write("DELETE", "study: removed", PLAIN_AT, 204, {"DELETE oe_engbrief_study": 1, **LOG}),
    write("DELETE", "study: unknown", STUDY_AT + OPEN_ITEM, 404, {}),
    write(
        "PATCH",
        "line: every field but the kind",
        LINE_AT,
        200,
        LINE_SET,
        {"label": " Labor ", "unit": "m3", "quantity": " 12.50 ", "basis": "neu"},
        check=lambda body: (body["label"], body["quantity"]) == ("Labor", "12.50"),
    ),
    write(
        "PATCH",
        "line: the quantity it holds already",
        LINE_AT,
        200,
        LOG,
        {"quantity": "1250.50"},
        check=lambda body: body["quantity"] == "1250.50",
    ),
    write("PATCH", "line: nothing sent", LINE_AT, 200, LOG, {}, check=lambda body: body["quantity"] == "1250.5000"),
    write("PATCH", "line: another kind", LINE_AT, 422, {}, {"kind_code": "no-such-kind"}),
    write("PATCH", "line: no quantity", LINE_AT, 422, {}, {"quantity": "0"}),
    write("PATCH", "line: a quantity that is a number", LINE_AT, 422, {}, {"quantity": 1.5}),
    write("PATCH", "line: a label that is null", LINE_AT, 422, {}, {"label": None}),
    write("PATCH", "line: unknown", AT + "programme/" + OPEN_ITEM, 404, {}, {"label": "x"}),
    write("PATCH", "line: brief in review", LINE_AT, 409, {}, {"label": "x"}, before=IN_REVIEW),
    write("PATCH", "line: viewer", LINE_AT, 403, {}, {"label": "x"}, who="viewer", by="rust"),
    write("DELETE", "line: removed", LINE_AT, 204, {"DELETE oe_engbrief_programme": 1, **LOG}),
    write("DELETE", "line: unknown", AT + "programme/" + OPEN_ITEM, 404, {}),
    write("DELETE", "line: brief in review", LINE_AT, 409, {}, before=IN_REVIEW),
    write("DELETE", "line: stranger", LINE_AT, 404, {}, who="stranger", by="rust"),
]
CASES += WRITES


# ── The brief, its findings, its schedule and its review ──


def statements(*changes: str) -> Any:
    """Rows of the shared project changed before a case. $1 is its id."""

    async def change(world: World) -> None:
        await world.db.execute("UPDATE oe_engbrief_brief SET status = 'draft' WHERE project_id = $1", SHARED(world))
        for text in changes:
            await world.db.execute(text, *([SHARED(world)] if "$1" in text else []))

    return change


def SHARED(world: World) -> str:
    return world.projects["shared"]


PROOF_DAY = "UPDATE oe_engbrief_brief SET operation_proof_date = '2027-06-30' WHERE project_id = $1"
ANCHOR = (
    "INSERT INTO oe_engbrief_milestone (id, created_at, updated_at, project_id, brief_id, code, kind_code, name, "
    "planned_date, lead_days, notes, sort_order) SELECT 'ca7a0004-0000-4000-8000-000000000001', now(), now(), "
    "project_id, id, 'M-00', 'operation_proof', 'Proof', '2027-06-30', 0, '', 0 FROM oe_engbrief_brief "
    "WHERE project_id = $1"
)
CHAINED = (
    f"UPDATE oe_engbrief_milestone SET kind_code = 'commissioning', lead_days = 30, planned_date = '2027-06-15', "
    f"successor_id = 'ca7a0004-0000-4000-8000-000000000001' WHERE id = '{PROOF}'"
)
LEADING = f"UPDATE oe_engbrief_milestone SET kind_code = 'custom', lead_days = 10 WHERE id = '{EARLY}'"
PLANNED = (PROOF_DAY, ANCHOR, CHAINED, LEADING)


async def complete(world: World) -> None:
    """A brief of the shared project that nothing keeps from its review."""
    shared = SHARED(world)
    for table in ("concept", "programme", "milestone"):
        await world.db.execute(f"DELETE FROM oe_engbrief_{table} WHERE project_id = $1", shared)
    await statements(PROOF_DAY, ANCHOR)(world)
    brief_id, of_set = await world.db.fetchrow(
        "SELECT id, requirement_set_id FROM oe_engbrief_brief WHERE project_id = $1", shared
    )
    for category in ("performance", "standards", "energy_efficiency"):
        await world.fill(
            "oe_requirements_item",
            requirement_set_id=of_set,
            entity=category,
            attribute="a",
            constraint_type="equals",
            category=category,
            priority="should",
            status="open",
        )
    of = {"project_id": shared, "brief_id": brief_id}
    for at, topic in enumerate(("supply", "building_structure", "construction_method", "commissioning_sequence")):
        values = {"topic_code": topic, "title": topic, "decision": "x", "status": "agreed", "sort_order": at}
        await world.fill("oe_engbrief_concept", code=f"CON-{at}", requirement_ids="[]", **values, **of)
    await world.fill(
        "oe_engbrief_programme", code="PRG-001", kind_code="units", label="Units", unit="pcs", quantity=Decimal(4), **of
    )


def listing(count: int) -> Any:
    return lambda body: body["total"] == count


def codes(*wanted: str) -> Any:
    return lambda body: set(wanted) <= {one["code"] for one in body["items"]}


BRIEF_OF = ROOT + "/{}/brief"
BRIEF_AT, STUDIES, MILESTONES = AT + "brief", AT + "studies", AT + "milestones"
FOUND, CHECKED, READY = AT + "brief/findings", AT + "validation", AT + "readiness?gate_code="
WRITTEN = ROOT + "/{written}/"
SEEN: dict[str, Any] = {"borrowed": True}
CASES += [
    Case("brief", BRIEF_AT, check=lambda b: b["status"] == "draft" and b["can"]["submit"]["applies"] is True),
    Case("brief, German", BRIEF_AT, headers={"Accept-Language": "de"}),
    Case("brief, viewer", BRIEF_AT, who="viewer", check=lambda b: b["can"]["edit"]["allowed"] is False),
    Case("brief, stranger", BRIEF_AT, who="stranger", expect=404),
    Case("brief of another project", BRIEF_OF.format("{own}"), who="lead"),
    Case(
        "brief in review without a document",
        BRIEF_AT,
        before=brief_is("in_review"),
        check=lambda b: b["can"]["return"]["allowed"] is True,
        **SEEN,
    ),
    Case("brief, binding", BRIEF_AT, before=brief_is("binding"), **SEEN),
    Case("brief of a project with gates", WRITTEN + "brief", by="python", check=lambda b: b["gates_in_use"] is True),
    Case("findings", FOUND, check=lambda b: b["total"] > 3),
    Case("findings of a planned schedule", FOUND, before=statements(*PLANNED), **SEEN),
    Case("findings with gates", WRITTEN + "brief/findings", by="python"),
    Case("findings of a complete brief", FOUND, before=complete, **SEEN),
    Case("findings, stranger", FOUND, who="stranger", expect=404),
    Case("validation", CHECKED, check=lambda b: b["total"] >= 12),
    Case("validation, German", CHECKED, headers={"Accept-Language": "de"}),
    Case("validation with gates", WRITTEN + "validation", by="python"),
    Case("validation of a complete brief", CHECKED, before=complete, **SEEN),
    Case("validation, stranger", CHECKED, who="stranger", expect=404),
    Case("milestones", MILESTONES, check=listing(2)),
    Case("milestones of a planned schedule", MILESTONES, before=statements(*PLANNED), check=listing(3), **SEEN),
    Case("milestones, viewer", MILESTONES, who="viewer"),
    Case("studies", STUDIES, check=listing(2)),
    Case("studies with a report", STUDIES, before=with_report, **SEEN),
    Case("studies, stranger", STUDIES, who="stranger", expect=404),
    Case("readiness", WRITTEN + "readiness?gate_code=brief_to_concept", check=lambda b: b["in_use"] is True),
    Case("readiness of a decided gate", WRITTEN + "readiness?gate_code=strategy_to_brief"),
    Case("readiness of a gate it does not have", READY + "nothing", expect=404),
    Case("readiness without a gate", AT + "readiness", expect=422, by="python"),
    Case("readiness, stranger", READY + "x", who="stranger", expect=404),
]

ADDED = {"INSERT oe_engbrief_study": 1, **LOG}
CONCEPTS, LINES = AT + "concept", AT + "programme"
NEW_ITEM = {"topic_code": "supply", "title": " Wärme ", "requirement_ids": [REQUIREMENT.format(at) for at in (1, 0, 1)]}
NEW_LINE = {"kind_code": "units", "label": "Wohnungen", "unit": "Stk", "quantity": " 12.50 ", "basis": "b"}
NEW_STONE = {"kind_code": "award", "name": " Vergabe ", "planned_date": "2027-03-01", "lead_days": 14}
ITEM_ADDED = {"INSERT oe_engbrief_concept": 1, **LOG}
LINE_ADDED = {"INSERT oe_engbrief_programme": 1, **LOG}
STONE_ADDED = {"INSERT oe_engbrief_milestone": 1, **LOG}
STONE_SET = {"UPDATE oe_engbrief_milestone": 1, **LOG}
PROOF_SET = {"UPDATE oe_engbrief_brief": 1}
EARLY_AT, PROOF_AT = MILESTONE_AT + EARLY, MILESTONE_AT + PROOF
PLAN, BACK = AT + "milestones/from-catalogue", AT + "milestones/backplan"
GATED = WRITTEN + "milestones/from-gates"
SHIPPED = Path(__file__).parents[3] / "backend/app/modules/engineering_brief/catalogues/neutral.json"
TEMPLATES = len(json.loads(SHIPPED.read_text(encoding="utf-8"))["milestone_templates"])
PROOFED = statements(PROOF_DAY)
TWO = {"codes": ["operation_proof", "commissioning_end"]}

CASES += [
    write("POST", "study: added", STUDIES, 201, ADDED, FULL_STUDY, before=with_report),
    write("POST", "study: the least", STUDIES, 201, ADDED, {"kind": "suitability", "title": "Neu"}),
    write("POST", "study: a document that is none", STUDIES, 422, {}, {**FULL_STUDY, "document_id": OPEN_ITEM}),
    write("POST", "study: no title", STUDIES, 422, {}, {"kind": "suitability"}),
    write("POST", "study: viewer adds", STUDIES, 403, {}, FULL_STUDY, who="viewer", by="rust"),
    write("POST", "item: added", CONCEPTS, 201, ITEM_ADDED, NEW_ITEM),
    write("POST", "item: added with its decision", CONCEPTS, 201, ITEM_ADDED, {**NEW_ITEM, "decision": "x"}),
    write("POST", "item: a topic of nobody", CONCEPTS, 422, {}, {**NEW_ITEM, "topic_code": "none"}),
    write("POST", "item: adds an unknown requirement", CONCEPTS, 422, {}, {**NEW_ITEM, "requirement_ids": [EARLY]}),
    write("POST", "item: added in review", CONCEPTS, 409, {}, NEW_ITEM, before=IN_REVIEW),
    write(
        "POST", "items of the catalogue", CONCEPTS + "/from-catalogue", 201, {"INSERT oe_engbrief_concept": 4, **LOG}
    ),
    write("POST", "items of the catalogue, viewer", CONCEPTS + "/from-catalogue", 403, {}, who="viewer", by="rust"),
    write("POST", "line: added", LINES, 201, LINE_ADDED, NEW_LINE),
    write("POST", "line: added with another kind", LINES, 422, {}, {**NEW_LINE, "kind_code": "none"}),
    write("POST", "line: added with nothing", LINES, 422, {}, {**NEW_LINE, "quantity": "0"}),
    write("POST", "milestone: added", MILESTONES, 201, STONE_ADDED, NEW_STONE),
    write("POST", "milestone: a successor", MILESTONES, 201, STONE_ADDED, {**NEW_STONE, "successor_id": EARLY}),
    write(
        "POST",
        "milestone: the anchor takes the day of the proof",
        MILESTONES,
        201,
        STONE_ADDED,
        {"kind_code": "operation_proof", "name": "Proof"},
        before=PROOFED,
    ),
    write(
        "POST",
        "milestone: the anchor sets the day of the proof",
        MILESTONES,
        201,
        {**STONE_ADDED, **PROOF_SET},
        {"kind_code": "operation_proof", "name": "Proof", "planned_date": "2027-08-01"},
    ),
    write(
        "POST",
        "milestone: a second anchor",
        MILESTONES,
        409,
        {},
        {"kind_code": "operation_proof", "name": "Proof"},
        before=statements(ANCHOR),
    ),
    write("POST", "milestone: a kind of nobody", MILESTONES, 422, {}, {**NEW_STONE, "kind_code": "none"}),
    write("POST", "milestone: a gate on another kind", MILESTONES, 422, {}, {**NEW_STONE, "gate_code": "own_gate"}),
    write("POST", "milestone: a successor of nobody", MILESTONES, 422, {}, {**NEW_STONE, "successor_id": OPEN_ITEM}),
    write("PATCH", "milestone: its texts", EARLY_AT, 200, STONE_SET, {"name": " Neu ", "notes": "n"}),
    write("PATCH", "milestone: dated", EARLY_AT, 200, STONE_SET, {"planned_date": "2027-02-01", "lead_days": 5}),
    write("PATCH", "milestone: unchanged", EARLY_AT, 200, LOG, {"name": "M-01"}),
    write("PATCH", "milestone: a chain on itself", PROOF_AT, 422, {}, {"successor_id": EARLY}),
    write("PATCH", "milestone: its own successor", EARLY_AT, 422, {}, {"successor_id": EARLY}),
    write("PATCH", "milestone: a name that is null", EARLY_AT, 422, {}, {"name": None}),
    write("PATCH", "milestone: unknown to change", MILESTONE_AT + OPEN_ITEM, 404, {}, {"name": "x"}),
    write("POST", "backplan: asked", BACK, 200, {}, {}, before=statements(*PLANNED)),
    write(
        "POST",
        "backplan: applied",
        BACK,
        200,
        {"UPDATE oe_engbrief_milestone": 2, **LOG},
        {"apply": True},
        before=statements(*PLANNED),
        check=lambda body: body["applied"] is True and len(body["changes"]) == 2,
    ),
    write("POST", "backplan: without an anchor", BACK, 200, LOG, {"apply": True}),
    write("POST", "backplan: applied in review", BACK, 409, {}, {"apply": True}, before=IN_REVIEW),
    write("POST", "milestones of the gates", GATED, 201, LOG, by="python"),
    write("POST", "milestones of the gates, German", GATED, 201, LOG, by="python", headers={"Accept-Language": "de"}),
    write("POST", "milestones of no gates", AT + "milestones/from-gates", 201, LOG, check=listing(0)),
    write(
        "POST",
        "plan of the catalogue",
        PLAN,
        201,
        {"INSERT oe_engbrief_milestone": TEMPLATES, **LOG},
        {},
        before=PROOFED,
        check=listing(TEMPLATES),
    ),
    write(
        "POST",
        "plan of two templates",
        PLAN,
        201,
        {"INSERT oe_engbrief_milestone": 2, **LOG},
        TWO,
        before=PROOFED,
        check=codes("T-operation_proof", "T-commissioning_end"),
    ),
    write("POST", "plan with an unknown template", PLAN, 422, {}, {"codes": ["none"]}, before=PROOFED),
    write("POST", "plan without a proof", PLAN, 422, {}, {}, by="rust"),
    write("PATCH", "header: its texts", BRIEF_AT, 200, {**PROOF_SET, **LOG}, {"title": " Neu ", "summary": "s"}),
    write(
        "PATCH",
        "header: the day of the proof moves the anchor",
        BRIEF_AT,
        200,
        {**PROOF_SET, **STONE_SET},
        {"operation_proof_date": "2027-09-01"},
        before=statements(PROOF_DAY, ANCHOR),
    ),
    write("PATCH", "header: nothing new", BRIEF_AT, 200, {}, {"title": ""}),
    write("PATCH", "header: a title that is null", BRIEF_AT, 422, {}, {"title": None}),
    write("PATCH", "header: in review", BRIEF_AT, 409, {}, {"title": "x"}, before=IN_REVIEW),
    write(
        "POST",
        "submitted",
        BRIEF_AT + "/submit",
        200,
        {**PROOF_SET, "INSERT oe_activity_log": 2, f"INSERT {HEARD}": 1, f"UPDATE {HEARD}": 1},
        before=complete,
        check=lambda body: body["status"] == "in_review",
        **SEEN,
    ),
    write("POST", "submitted incomplete", BRIEF_AT + "/submit", 422, {}, by="rust"),
    write("POST", "submitted twice", BRIEF_AT + "/submit", 409, {}, by="rust", before=IN_REVIEW),
    write("POST", "submitted, viewer", BRIEF_AT + "/submit", 403, {}, who="viewer", by="rust"),
    write(
        "POST",
        "returned",
        BRIEF_AT + "/return",
        200,
        {**PROOF_SET, "INSERT oe_activity_log": 2},
        before=IN_REVIEW,
        check=lambda body: body["status"] == "draft",
    ),
    write("POST", "returned from a draft", BRIEF_AT + "/return", 409, {}, by="rust"),
]

ITEMS_AT = AT + "requirements/"
REMOVED = {"DELETE oe_requirements_item": 1, "INSERT oe_activity_log": 1}
REMOVED |= {f"INSERT {HEARD}": 1, f"UPDATE {HEARD}": 1}
CASES += [
    write("DELETE", "requirement: removed", ITEMS_AT + REQUIREMENT.format(1), 204, {**REMOVED, **ITEM_SET}),
    write("DELETE", "requirement: unknown", ITEMS_AT + OPEN_ITEM, 404, {}),
    write("DELETE", "requirement: in review", ITEMS_AT + REQUIREMENT.format(1), 409, {}, before=IN_REVIEW),
    write("DELETE", "requirement: viewer", ITEMS_AT + REQUIREMENT.format(1), 403, {}, who="viewer", by="rust"),
]

BASE |= {"PATCH " + MILESTONE_PATH: EARLY_AT}
BODY |= {
    "PATCH " + MILESTONE_PATH: {"name": "Neu"},
    "POST " + OF + "studies": {"kind": "suitability", "title": "Neu"},
    "POST " + OF + "concept": {"topic_code": "supply", "title": "Neu"},
    "POST " + OF + "programme": {"kind_code": "units", "label": "Neu", "unit": "Stk", "quantity": "1"},
    "POST " + OF + "milestones": {"kind_code": "award", "name": "Neu"},
    "POST " + OF + "milestones/backplan": {},
    "POST " + OF + "milestones/from-catalogue": {},
    "PATCH " + OF + "brief": {"title": "Neu"},
}
QUERY = {"GET " + OF + "readiness": "?gate_code=x"}
# The general cases ask for one requirement in every project.
RECORDS = {"DELETE " + OF + "requirements/{requirement_id}": OF + "requirements/" + REQUIREMENT.format(2)}
ALWAYS = {
    "GET " + OF + "readiness": 404,
    "POST " + OF + "milestones/from-catalogue": 422,
    "POST " + OF + "brief/submit": 422,
    "POST " + OF + "brief/return": 409,
}
