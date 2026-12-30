"""Requirement registers: sets, requirements, gates, priced positions and deliverables."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = [
    "oe_requirement_deliverable",
    "oe_requirement_position_link",
    "oe_requirements_gate_result",
    "oe_requirements_item",
    "oe_requirements_set",
]
API = "/api/v1/requirements/"
ID = "7c2e0000-0000-4000-8013-{:012d}"
UNKNOWN = ID.format(999)
SET, BARE_SET, FOREIGN_SET = (ID.format(i) for i in range(1, 4))
FULL, THIN, LEGACY, ABROAD = (ID.format(i) for i in range(11, 15))
BILL, POSITION, SECOND, OUTSIDE = (ID.format(i) for i in range(21, 25))
ELEMENT = "wall-17"
QUERY = {API + "by-bim-element/": f"&bim_element_id={ELEMENT}"}
START = datetime(2026, 2, 3, 4, 5, 6, 70809, tzinfo=UTC)


async def seed(world: World) -> None:
    count = 0

    async def add(table: str, ident: str | None = None, **values: Any) -> None:
        nonlocal count
        count += 1
        moment = START + timedelta(minutes=count, microseconds=count)
        await world.add(table, id=ident or ID.format(100 + count), created_at=moment, updated_at=START, **values)

    await add(
        "oe_boq_boq",
        BILL,
        project_id=world.projects["shared"],
        name="requirements",
        description="",
        status="draft",
        is_locked=False,
        metadata="{}",
    )
    for number, ident in enumerate((POSITION, SECOND), start=1):
        await add(
            "oe_boq_position",
            ident,
            boq_id=BILL,
            ordinal=str(number),
            description="wall",
            unit="m2",
            quantity="1",
            unit_rate="1",
            total="1",
            source="manual",
            classification="{}",
            cad_element_ids="[]",
            validation_status="pending",
            metadata="{}",
            sort_order=number,
            version=1,
        )

    async def requirement_set(ident: str, name: str, project: str, status: str) -> None:
        await add(
            "oe_requirements_set",
            ident,
            project_id=world.projects[project],
            name=name,
            description="Employer's \u00fc",
            source_type="manual",
            source_filename="",
            status=status,
            vocabulary="generic",
            gate_status=json.dumps({"1": "pass"} if ident == SET else {}),
            created_by=world.people["ann"],
            metadata=json.dumps({"tags": ["a"], "n": 2}),
        )

    await requirement_set(SET, "Fire", "shared", "draft")
    await requirement_set(BARE_SET, "Acoustics", "shared", "approved")
    await requirement_set(FOREIGN_SET, "Elsewhere", "foreign", "draft")

    async def item(ident: str, of: str, entity: str, **values: Any) -> None:
        row: dict[str, Any] = {
            "requirement_set_id": of,
            "entity": entity,
            "attribute": "rating",
            "constraint_type": "equals",
            "constraint_value": "REI 90",
            "unit": "",
            "category": "fire",
            "priority": "must",
            "source_ref": "",
            "status": "open",
            "notes": "",
            "created_by": "",
            "metadata": "{}",
        }
        await add("oe_requirements_item", ident, **{**row, **values})

    await item(
        FULL,
        SET,
        "Wall",
        confidence="0.85",
        rationale="escape",
        originator="Owner",
        originator_role="client",
        phase="design",
        verification_method="inspection",
        linked_position_id=POSITION,
        metadata=json.dumps({"bim_element_ids": [ELEMENT, "x"]}),
    )
    await item(THIN, SET, "Door", priority="should", status="met", parent_requirement_id=FULL, category="access")
    await item(LEGACY, SET, "Slab", linked_position_id=SECOND, confidence="")
    await item(ABROAD, FOREIGN_SET, "Roof", metadata=json.dumps({"bim_element_ids": [ELEMENT]}))

    for requirement, position in ((FULL, SECOND), (FULL, POSITION), (THIN, POSITION)):
        await add(
            "oe_requirement_position_link",
            requirement_id=requirement,
            position_id=position,
            link_source="manual",
            confirmed_by=world.people["ann"],
            notes="",
        )
    for number, status, score, findings in ((2, "warn", 66.5, [{"code": "x", "count": 2}]), (1, "pass", 100.0, [])):
        await add(
            "oe_requirements_gate_result",
            requirement_set_id=SET,
            gate_number=number,
            gate_name=f"Gate {number}",
            status=status,
            score=score,
            findings=json.dumps(findings),
            executed_by="",
        )
    moment = datetime(2026, 3, 1, 9, tzinfo=UTC)
    for requirement, kind, submitted, accepted in (
        (FULL, "model", None, None),
        (FULL, "model", moment, moment),
        (FULL, "model", moment, None),
        (FULL, "drawing", moment, None),
        (FULL, "warranty", None, None),
        (THIN, "report", moment, moment),
        (THIN, "", None, None),
    ):
        await add(
            "oe_requirement_deliverable",
            requirement_id=requirement,
            deliverable_type=kind,
            lod="300" if kind == "model" else None,
            loi=None,
            submitted_at=submitted,
            accepted_at=accepted,
            notes="",
        )


def of_row(name: str, path: str, shared: str, foreign: str) -> list[Case]:
    mine = API + path.format(shared)
    return [
        Case(name, mine),
        Case(f"{name}, unknown", API + path.format(UNKNOWN), expect=404),
        Case(f"{name}, somebody else's project", mine, who="stranger", expect=404),
        Case(f"{name}, foreign row, administrator", API + path.format(foreign), who="admin"),
        Case(f"{name} by a viewer", mine, who="viewer"),
        Case(f"{name} without the permission", mine, who="field_worker", expect=403),
        Case(f"{name} without sign-in", mine, who=None, expect=401),
    ]


def of_project(name: str, path: str) -> list[Case]:
    mine = API + path
    return [
        Case(f"{name} of the project", mine.replace("PROJECT", "{shared}")),
        Case(f"{name} of an empty project", mine.replace("PROJECT", "{own}"), who="lead"),
        Case(f"{name}, somebody else's project", mine.replace("PROJECT", "{shared}"), who="stranger", expect=404),
        Case(f"{name}, foreign project, administrator", mine.replace("PROJECT", "{foreign}"), who="admin"),
        Case(f"{name} without the permission", mine.replace("PROJECT", "{shared}"), who="field_worker", expect=403),
        Case(f"{name} without sign-in", mine.replace("PROJECT", "{shared}"), who=None, expect=401),
    ]


LIST = API + "?project_id={shared}"
MATRIX = API + "projects/{shared}/matrix/"
ELEMENTS = API + "by-bim-element/?project_id={shared}&bim_element_id="
WORDS = API + "vocabulary/"
CASES = [
    Case("the words of the cycle", WORDS, check=lambda body: body["vocabulary"] == "neutral"),
    *[
        Case(f"the words with {query}", f"{WORDS}?{query}", check=lambda body: len(body["phases"]) == 11)
        for query in (
            "lang=de",
            "lang=de_AT",
            "lang=pt-BR",
            "lang=ES-cl",
            "lang=ru%20",
            "lang=xx",
            "lang=",
            "lang=zh",
            "vocabulary=iso19650&lang=de",
            "vocabulary=neutral&lang=ru",
            "vocabulary=nothing",
        )
    ],
    Case("words in another script", f"{WORDS}?lang=%C3%A4", by="python"),
    *of_project("sets", "?project_id=PROJECT"),
    *of_project("figures", "stats/?project_id=PROJECT"),
    *of_project("elements", f"by-bim-element/?project_id=PROJECT&bim_element_id={ELEMENT}"),
    *of_project("matrix", "projects/PROJECT/matrix/"),
    Case("approved sets", LIST + "&status=approved", check=lambda body: [row["name"] for row in body] == ["Acoustics"]),
    Case("a page of sets", LIST + "&limit=1&offset=1", check=lambda body: len(body) == 1),
    Case("too many sets", LIST + "&limit=101", expect=422, by="python"),
    Case("an element nobody names", ELEMENTS + "none", check=lambda body: body == []),
    Case("elements without an element", API + "by-bim-element/?project_id={shared}", expect=422, by="python"),
    Case("matrix of one kind", MATRIX + "?deliverable_type=model", check=lambda b: b["deliverable_types"] == ["model"]),
    Case("matrix of an unknown kind", MATRIX + "?deliverable_type=nothing"),
    *of_row("gates", "{}/gates/", SET, FOREIGN_SET),
    Case("gates of an empty set", API + BARE_SET + "/gates/", check=lambda body: body == []),
    *of_row("positions of a requirement", SET + "/requirements/{}/positions/", FULL, ABROAD),
    *of_row("requirements of a position", "positions/{}/requirements/", POSITION, POSITION),
    *of_row("deliverables", "requirements/{}/deliverables/", FULL, ABROAD),
    *of_row("coverage", "requirements/{}/deliverables/coverage/", FULL, ABROAD),
    Case("requirements of the second position", API + f"positions/{SECOND}/requirements/"),
    Case("models only", API + f"requirements/{FULL}/deliverables/?deliverable_type=model"),
    Case("coverage of a kind without a name", API + f"requirements/{THIN}/deliverables/coverage/"),
    Case("coverage of nothing", API + f"requirements/{LEGACY}/deliverables/coverage/"),
]
EMPTY = [Case("no sets", LIST, check=lambda body: body == [])]
