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


# -- delete_set, delete_deliverable, update_deliverable ------------------------------------------

SETS, ITEMS, DELIVERABLES = "oe_requirements_set", "oe_requirements_item", "oe_requirement_deliverable"
W_SET, W_ITEM, W_ONE, F_SET, F_ITEM, F_ONE = (ID.format(i) for i in range(801, 807))
_read_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _read_seed(world)
    for project, of, item, one in (("shared", W_SET, W_ITEM, W_ONE), ("foreign", F_SET, F_ITEM, F_ONE)):
        await world.fill(
            SETS, id=of, project_id=world.projects[project], name="Writes", gate_status="{}", metadata="{}"
        )
        await world.fill(ITEMS, id=item, requirement_set_id=of, metadata="{}")
        await world.fill(
            DELIVERABLES, id=one, requirement_id=item, deliverable_type="model", lod="200",
            submitted_at=START, notes="n",
        )  # fmt: skip


#: What a deliverable may be due at. Milestones belong to another module, so it is there only while this runs.
DUE = ID.format(850)


async def arrive(world: World) -> None:
    await leave(world)
    await world.fill("oe_projects_milestone", id=DUE, project_id=world.projects["shared"], name="Due")


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_projects_milestone WHERE id = $1", DUE)


ONE_SET = API + "{set_id}"
ONE_DELIVERABLE = API + "requirements/{requirement_id}/deliverables/{deliverable_id}"
WRITTEN = f"{API}requirements/{W_ITEM}/deliverables/{W_ONE}"
BASE = {
    "DELETE " + ONE_SET: API + W_SET,
    "DELETE " + ONE_DELIVERABLE: WRITTEN,
    "PATCH " + ONE_DELIVERABLE: WRITTEN,
}
BODY = {"PATCH " + ONE_DELIVERABLE: {"notes": "after"}}


def write(name: str, method: str, path: str, expect: int, who: str = "manager", **how: Any) -> Case:
    if expect not in (200, 204, 0):
        how.setdefault("leaves", {})
    return Case(name, path, method=method, expect=expect, who=who, **how)


CHANGED, GONE = {f"UPDATE {DELIVERABLES}": 1}, {f"DELETE {DELIVERABLES}": 1}
ELSEWHERE = f"{API}requirements/{F_ITEM}/deliverables/{F_ONE}"
ASTRAY = f"{API}requirements/{W_ITEM}/deliverables/{F_ONE}"
EVERY = {
    "deliverable_type": "pset", "lod": None, "loi": "3", "due_milestone_id": DUE,
    "submitted_at": None, "notes": " Ü ",
}  # fmt: skip
#: The set has a requirement and one below it.
SET_GONE = {f"DELETE {SETS}": 1, f"DELETE {ITEMS}": 2, f"DELETE {DELIVERABLES}": 1}
CASES = [
    *CASES,
    write("every field", "PATCH", WRITTEN, 200, "ann", body=EVERY, leaves=CHANGED),
    write("nothing sent", "PATCH", WRITTEN, 200, "ann", body={}, leaves={}),
    write("a moment sent", "PATCH", WRITTEN, 200, "ann", body={"accepted_at": "2026-05-01T10:00:00Z"}, by="python"),
    write("a wrong level", "PATCH", WRITTEN, 422, "ann", body={"lod": "250"}, by="python"),
    write("a foreign deliverable", "PATCH", ELSEWHERE, 404, "lead", body={"notes": "x"}),
    write("another one's deliverable", "PATCH", ASTRAY, 404, "ann", body={"notes": "x"}, by="python"),
    write("changed twice", "PATCH", WRITTEN, 200, "ann", body={"notes": "x"}, again=200),
    write("changed at once", "PATCH", WRITTEN, 200, "ann", body={"notes": "x"}, together=4),
    write("a deliverable deleted", "DELETE", WRITTEN, 204, leaves=GONE),
    write("a foreign one deleted", "DELETE", ELSEWHERE, 404, "lead"),
    write("deleted by an editor", "DELETE", WRITTEN, 403, "ann"),
    write("deleted twice", "DELETE", WRITTEN, 204, again=404),
    write("deleted at once", "DELETE", WRITTEN, 0, together=4, statuses=(204, 404), leaves=GONE),
    write("a set deleted", "DELETE", API + W_SET, 204, leaves=SET_GONE),
    write("a foreign set deleted", "DELETE", API + F_SET, 404, "lead"),
    write("an unknown set deleted", "DELETE", API + UNKNOWN, 404, by="python"),
    write("a set deleted twice", "DELETE", API + W_SET, 204, again=404),
    write("a set deleted at once", "DELETE", API + W_SET, 0, together=4, statuses=(204, 404), leaves=SET_GONE,
          python_repeats=True),
]


def _write(name: str, method: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, method=method, body=body, expect=expect, **how)


_NEW = {"project_id": "{shared}", "name": " Brandschutz «Ü» "}
_WHOLE = {**_NEW, "description": "d", "source_type": "pdf", "source_filename": "a.pdf", "vocabulary": "iso19650",
          "metadata": {"tags": ["x"]}}  # fmt: skip
_SET = API + SET
_OWED = API + "requirements/" + FULL + "/deliverables/"
_ADD = {"INSERT oe_requirements_set": 1}
_CHANGE = {"UPDATE oe_requirements_set": 1}
_OWE = {"INSERT oe_requirement_deliverable": 1}

CASES += [
    _write("add a set", "POST", API, _NEW, 201, leaves=_ADD),
    _write("add a set with everything", "POST", API, _WHOLE, 201, leaves=_ADD),
    _write("add a set, project in the query", "POST", API + "?project_id={shared}", {"name": "n"}, 201, leaves=_ADD),
    _write("add a set without a project", "POST", API, {"name": "n"}, 422, by="python"),
    _write("add a set without a name", "POST", API, {**_NEW, "name": "  "}, 422, by="python"),
    _write("add a set, unknown source", "POST", API, {**_NEW, "source_type": "x"}, 422, by="python"),
    _write(
        "add a set to a foreign project",
        "POST",
        API,
        {**_NEW, "project_id": "{foreign}"},
        404,
        who="stranger",
        leaves={},
    ),
    _write("add a set, viewer", "POST", API, _NEW, 403, who="viewer", leaves={}),
    _write(
        "change a set",
        "PATCH",
        _SET,
        {"name": " Neu ", "status": "locked", "metadata": {"n": 3, "m": "ü"}},
        leaves=_CHANGE,
    ),
    _write(
        "change the source of a set",
        "PATCH",
        _SET,
        {"source_type": "cad", "source_filename": "b.dwg", "description": ""},
        leaves=_CHANGE,
    ),
    _write("change nothing of a set", "PATCH", _SET, {}, leaves={}),
    _write("change a set with nulls", "PATCH", _SET, {"name": None, "vocabulary": "neutral"}, leaves={}),
    _write("change a set to no status", "PATCH", _SET, {"status": "x"}, 422, by="python"),
    _write("change no set", "PATCH", API + ID.format(999), {"name": "n"}, 404, by="python", leaves={}),
    _write("change a foreign set", "PATCH", API + FOREIGN_SET, {"name": "n"}, 404, who="stranger", leaves={}),
    _write(
        "owe a model",
        "POST",
        _OWED,
        {"deliverable_type": "model", "lod": "300", "loi": "2", "notes": " «Ü» "},
        201,
        leaves=_OWE,
    ),
    _write("owe something plain", "POST", _OWED, {"deliverable_type": "other"}, 201, leaves=_OWE),
    _write("owe an unknown thing", "POST", _OWED, {"deliverable_type": "x"}, 422, by="python"),
    _write(
        "owe with a day",
        "POST",
        _OWED,
        {"deliverable_type": "model", "submitted_at": "2026-05-01T00:00:00Z"},
        201,
        by="python",
    ),
    _write(
        "owe for no requirement",
        "POST",
        API + "requirements/" + ID.format(999) + "/deliverables/",
        {"deliverable_type": "model"},
        404,
        leaves={},
    ),
    _write("owe, viewer", "POST", _OWED, {"deliverable_type": "model"}, 403, who="viewer", leaves={}),
]


# -- single requirements: add, delete, change, link ----------------------------------------------

F_BILL, W_PLACE, W_CHILD = (ID.format(i) for i in range(860, 863))
_written_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _written_seed(world)
    await world.fill("oe_boq_boq", id=F_BILL, project_id=world.projects["foreign"], metadata="{}")
    for bill, place in ((BILL, W_PLACE), (F_BILL, OUTSIDE)):
        await world.fill(
            "oe_boq_position", id=place, boq_id=bill, classification="{}", cad_element_ids="[]", metadata="{}"
        )
    await world.fill(
        ITEMS, id=W_CHILD, requirement_set_id=W_SET, parent_requirement_id=W_ITEM, metadata="{}"
    )


ADD_ONE = API + "{set_id}/requirements/"
ADD_MANY = ADD_ONE + "bulk/"
DOOM = ADD_ONE + "bulk-delete/"
ONE_ITEM = ADD_ONE + "{req_id}"
BIM = ONE_ITEM + "/bim-links/"
LINK = ONE_ITEM + "/link/{position_id}"
ATTACH = ONE_ITEM + "/positions/"
DETACH = ATTACH + "{position_id}"
_W = f"{API}{W_SET}/requirements/"
_F = f"{API}{F_SET}/requirements/"
_ROW = {"entity": "wall", "attribute": "rating"}
_WHOLE_ROW = {
    **_ROW, "constraint_type": "min", "constraint_value": " 90 ", "unit": "min", "category": "fire",
    "priority": "may", "confidence": 0.85, "source_ref": "p.3", "rationale": "«Ü»", "originator": "Owner",
    "originator_role": "client", "phase": "design", "verification_method": "test",
    "parent_requirement_id": W_ITEM, "notes": " n ", "metadata": {"z": 1, "a": 2},
}  # fmt: skip
BASE = {
    **BASE,
    "POST " + ADD_ONE: _W,
    "POST " + ADD_MANY: _W + "bulk/",
    "POST " + DOOM: _W + "bulk-delete/",
    "PATCH " + ONE_ITEM: _W + W_ITEM,
    "DELETE " + ONE_ITEM: _W + W_ITEM,
    "PATCH " + BIM: _W + W_ITEM + "/bim-links/",
    "POST " + LINK: _W + W_ITEM + "/link/" + W_PLACE,
    "POST " + ATTACH: _W + W_ITEM + "/positions/",
    "DELETE " + DETACH: f"{API}{SET}/requirements/{FULL}/positions/{SECOND}",
}
BODY |= {
    **BODY,
    "POST " + ADD_ONE: _ROW,
    "POST " + ADD_MANY: [_ROW],
    "POST " + DOOM: {"requirement_ids": [W_ITEM]},
    "PATCH " + ONE_ITEM: {"notes": "after"},
    "PATCH " + BIM: {"bim_element_ids": [ID.format(870)]},
    "POST " + ATTACH: {"position_id": W_PLACE},
}

_MINE, _ABROAD = SET + "/requirements/", FOREIGN_SET + "/requirements/"
_HELD = API + _MINE + FULL
# leaves=None: what the subscribers of the events write is Python's.
CASES += [
    _write("add one", "POST", API + _MINE, _ROW, 201, leaves=None),
    _write("add one with everything", "POST", _W, _WHOLE_ROW, 201, who="manager", leaves=None),
    _write("add one with a whole share", "POST", _W, {**_ROW, "confidence": 1}, 201, who="manager", leaves=None),
    _write("add one without an entity", "POST", _W, {"attribute": "a"}, 422, who="manager", by="python"),
    _write("add one, wrong priority", "POST", _W, {**_ROW, "priority": "x"}, 422, who="manager", by="python"),
    _write("add one, share above one", "POST", _W, {**_ROW, "confidence": 1.5}, 422, who="manager", by="python"),
    _write("add to no set", "POST", API + UNKNOWN + "/requirements/", _ROW, 404, by="python", leaves={}),
    _write("add to a foreign set", "POST", _F, _ROW, 404, who="lead", leaves={}),
    _write("add, viewer", "POST", API + _MINE, _ROW, 403, who="viewer", leaves={}),
    _write("add two", "POST", _W + "bulk/", [_WHOLE_ROW, _ROW], 201, who="manager", leaves=None),
    _write("add none", "POST", _W + "bulk/", [], 201, who="manager", leaves={}),
    _write("add many to a foreign set", "POST", _F + "bulk/", [_ROW], 404, who="lead", leaves={}),
    _write(
        "delete several",
        "POST",
        _W + "bulk-delete/",
        {"requirement_ids": [W_ITEM, W_ITEM, F_ITEM, UNKNOWN]},
        who="manager",
        leaves=None,
    ),
    _write("delete from a foreign set", "POST", _F + "bulk-delete/", {"requirement_ids": [F_ITEM]}, 404, who="lead",
           leaves={}),
    _write("delete no list", "POST", _W + "bulk-delete/", {"requirement_ids": []}, 422, who="manager", by="python"),
    write("a parent deleted", "DELETE", _W + W_ITEM, 204, leaves=None),
    write("a requirement of another set deleted", "DELETE", _W + F_ITEM, 400, by="python"),
    write("a foreign requirement deleted", "DELETE", _F + F_ITEM, 404, "lead"),
    write("a requirement deleted twice", "DELETE", _W + W_ITEM, 204, again=404, leaves=None),
    write("a requirement deleted at once", "DELETE", _W + W_ITEM, 0, together=4, statuses=(204, 404), leaves=None,
           python_repeats=True),
    _write(
        "change every field",
        "PATCH",
        _HELD,
        {**_WHOLE_ROW, "status": "verified", "parent_requirement_id": None, "confidence": None},
        leaves=None,
    ),
    _write("change nothing of one", "PATCH", _HELD, {}, leaves={}),
    _write("change one to the same", "PATCH", _HELD, {"status": "open"}, leaves=None),
    _write("change one with a null", "PATCH", _HELD, {"entity": None}, 0, by="python", statuses=(409, 422, 500)),
    _write("change one to no status", "PATCH", _HELD, {"status": "met"}, 422, by="python"),
    _write("change no requirement", "PATCH", API + _MINE + UNKNOWN, {"notes": "x"}, 404, by="python", leaves={}),
    _write("change a foreign one", "PATCH", API + _ABROAD + ABROAD, {"notes": "x"}, 404, who="stranger", leaves={}),
    _write(
        "pin elements",
        "PATCH",
        _HELD + "/bim-links/",
        {"bim_element_ids": [ID.format(871), ID.format(871).replace("-", ""), "no-id"]},
        leaves=None,
    ),
    _write("replace elements", "PATCH", _HELD + "/bim-links/", {"bim_element_ids": [], "replace": True}, leaves=None),
    _write("pin through another set", "PATCH", _W + FULL + "/bim-links/", {"bim_element_ids": []}, 400, by="python"),
    write("link a position", "POST", _W + W_ITEM + "/link/" + W_PLACE, 200, leaves=None),
    write("link twice", "POST", _W + W_ITEM + "/link/" + W_PLACE, 200, again=200, leaves=None),
    write("link somebody else's position", "POST", _W + W_ITEM + "/link/" + OUTSIDE, 404, by="python"),
    _write("attach", "POST", API + _MINE + LEGACY + "/positions/", {"position_id": POSITION}, 201, leaves=None),
    _write(
        "attach a suggestion",
        "POST",
        _W + W_ITEM + "/positions/",
        {"position_id": W_PLACE, "link_source": "ai", "notes": " Ü "},
        201,
        who="manager",
        leaves=None,
    ),
    _write("attach again", "POST", _HELD + "/positions/", {"position_id": SECOND}, 201, leaves={}),
    _write(
        "attach somebody else's position",
        "POST",
        _W + W_ITEM + "/positions/",
        {"position_id": OUTSIDE},
        404,
        who="manager",
        by="python",
        leaves={},
    ),
    Case("detach", _HELD + f"/positions/{SECOND}", method="DELETE", expect=204, leaves=None),
    Case("detach the single column", API + _MINE + LEGACY + f"/positions/{SECOND}", method="DELETE", expect=204,
         leaves=None),
    Case("detach what is not attached", API + _MINE + LEGACY + f"/positions/{POSITION}", method="DELETE", expect=404,
         by="python", leaves={}),
]
