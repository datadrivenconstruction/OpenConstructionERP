"""Document tables: the column mappings saved for a project, and the writes on them."""

"""Document tables: the table sets of a project, one from a model, their findings, and the saved mappings."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import UNKNOWN, Case, World

MAPPING = "oe_document_tables_mapping"
TABLES = ["oe_document_tables_mapping", "oe_document_tables_set", "oe_bim_element", "oe_bim_model"]
API = "/api/v1/document-tables/mappings/"
ID = "7c2e0000-0000-4000-8022-{:012d}"
WRITTEN = "d0c70000-0000-4000-8000-0000000000{:02}"
MINE, THEIRS, SHARED, UNKNOWN = (WRITTEN.format(i) for i in (1, 2, 3, 99))
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ROOT = "/api/v1/document-tables/"
SET = ID.format(20)
#: The model and the document that the sets below name.
MODEL, THEIR_MODEL, SHARED_MODEL, PLAN = ID.format(40), ID.format(41), ID.format(42), ID.format(50)
BASE = {
    ROOT + "sets/{set_id}": ROOT + "sets/{table_set}",
    ROOT + "sets/{set_id}/validation/": ROOT + "sets/{table_set}/validation/",
}
BODY = {ROOT + "bim-schedules/": {"project_id": "{shared}", "model_id": SHARED_MODEL}}


def table(index: int, title: str = "", rows: tuple = (), **more: object) -> dict:
    """A stored table with a position, a unit and a quantity."""
    columns = [
        {"key": "c0", "header": "Pos.", "kind": "text", "decimal_mark": None},
        {"key": "c1", "header": "Einheit", "kind": "unit"},
        {"key": "c2", "header": "Menge {m²}", "kind": "number", "decimal_mark": ","},
    ]
    cells = [{"id": f"r{n}", "cells": list(row)} for n, row in enumerate(rows, start=1)]
    return {"index": index, "title": title, "columns": columns, "rows": cells, "warnings": [], **more}


GOOD = table(0, "Wände", (("1", "m2", "12.5"), ("2", "m2", "")), page=1)
#: No header row, two cells that are no number, one short row, and a key the answer does not know.
POOR = table(1, "", (("1", "m2", "n/a"), ("2", "m2", "NaN"), ("3",)), sheet="Blatt 2", warnings=["no_header"], own=1)
BARE = {"index": 2}
#: More wrong cells than a rule names.
LONG = table(3, "", tuple((str(n), "m2", "x") for n in range(60)))


async def seed(world: World) -> None:
    for n, project, name, target, column_map in (
        (1, "shared", "walls \u00dc", "boq", '{"ordinal": "Pos.", "unit": "Einheit"}'),
        (2, "shared", "doors", "requirements", "{}"),
        (3, "shared", "stairs", "boq", '{"quantity": "Qty"}'),
        (4, "foreign", "theirs", "boq", '{"unit": "u"}'),
    ):
        await world.add(
            MAPPING,
            id=ID.format(n),
            created_at=START + timedelta(minutes=n, microseconds=n * 7),
            updated_at=START,
            project_id=world.projects[project],
            name=name,
            target=target,
            column_map=column_map,
            created_by="",
        )
    # What the writes work on.
    for id, project in ((MINE, "mine"), (THEIRS, "foreign")):
        await world.add(
            MAPPING, id=id, project_id=world.projects[project], name="Usual", target="boq",
            column_map='{"ordinal": "Pos", "description": "Text"}', created_by=world.people["ann"],
        )  # fmt: skip
    await world.add(
        MAPPING, id=SHARED, created_at=START + timedelta(days=1), updated_at=START, project_id=world.projects["shared"],
        name="Usual", target="requirements", column_map='{"entity": "Pos"}', created_by=world.people["ann"],
    )  # fmt: skip
    for n, project, tables, current, more in (
        (20, "shared", [GOOD, POOR, BARE, LONG], [], {"source_id": "plan-1", "info": '{"pages": 3, "a": null}'}),
        (21, "shared", [GOOD], [], {"source_id": "plan-1", "decimal_hint": ","}),
        (22, "shared", [GOOD], [POOR], {"status": "exported", "schedule_document_id": PLAN, "schedule_version": 2}),
        (23, "shared", [], [], {"source_format": "csv", "source_version": None}),
        (24, "foreign", [GOOD], [], {}),
        (25, "shared", [{"index": 0, "title": None}], [], {"source_id": "odd"}),
    ):
        row = {
            "source_kind": "document",
            "source_id": f"plan-{n}",
            "source_name": f"Plan Ü {n}.pdf",
            "source_format": "pdf",
            "source_version": 1,
            "status": "extracted",
            "info": "{}",
            "created_by": "",
        }
        await world.add(
            "oe_document_tables_set",
            id=ID.format(n),
            created_at=START + timedelta(minutes=n, microseconds=n * 7),
            updated_at=START + timedelta(hours=1),
            project_id=world.projects[project],
            tables=json.dumps(tables, ensure_ascii=False),
            selected=json.dumps([one["index"] for one in tables]),
            current_tables=json.dumps(current, ensure_ascii=False),
            **row | more,
        )
    world.objects["table_set"] = SET
    for model, project in ((MODEL, "mine"), (THEIR_MODEL, "foreign")):
        await world.fill("oe_bim_model", id=model, project_id=world.projects[project], name=f"Modell Ü {project}")
    for n, (kind, name, quantities) in enumerate(
        (
            ("Walls", " W 1 ", {"NetArea": 12.5, "GrossVolume": "3.25", "Mark": "A-1", "Load": True}),
            ("Walls", "W 1", {"NetArea": 0.1255, "Fire": None, "Length": 4}),
            ("Walls", "", {"NetArea": "NaN", "Weight": "0.0004"}),
            ("walls", "W 2", {f"Q{key:02}": key for key in range(14)}),
            (None, None, {}),
            ("  ", "Träger", {"Count": 1200, "Depth": -0.5}),
            ("Slabs", "S 1", {"Area": "1e3", "Höhe": 2.0}),
        )
    ):
        await world.fill(
            "oe_bim_element",
            model_id=MODEL,
            stable_id=f"tables-{n}",
            element_type=kind,
            name=name,
            quantities=json.dumps(quantities, ensure_ascii=False),
        )


async def arrive(world: World) -> None:
    """A model of the shared project, whose models other modules list as well."""
    await world.fill("oe_bim_model", id=SHARED_MODEL, project_id=world.projects["shared"], name="Modell Ü shared")
    await world.fill(
        "oe_bim_element", model_id=SHARED_MODEL, stable_id="tables-shared", element_type="Slabs", name="S 2",
        quantities='{"Area": 8}',
    )  # fmt: skip


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_bim_element WHERE model_id = $1", SHARED_MODEL)
    await world.db.execute("DELETE FROM oe_bim_model WHERE id = $1", SHARED_MODEL)


def of(project: str, rest: str = "") -> str:
    return f"{API}?project_id={{{project}}}{rest}"


def sets(project: str, rest: str = "") -> str:
    return f"{ROOT}sets/?project_id={{{project}}}{rest}"


NEW_SET, TOLD = "INSERT oe_document_tables_set", "oe_integrations_delivery"


def schedule(name: str, *, expect: int = 201, **more: object) -> Case:
    """A schedule of the model above; what is no part of a case is a field of the body."""
    how = {key: more.pop(key) for key in ("who", "by", "check", "again", "together", "leaves") if key in more}
    how.setdefault("leaves", {NEW_SET: 1, f"INSERT {TOLD}": 1, f"UPDATE {TOLD}": 1} if expect == 201 else {})
    body = {"project_id": "{mine}", "model_id": MODEL} | more
    return Case(name, ROOT + "bim-schedules/", method="POST", expect=expect, body=body, **how)


def whole_model(body: dict) -> bool:
    walls = body["tables"][2]
    return (
        [one["title"] for one in body["tables"]] == ["Slabs", "Uncategorised", "Walls", "walls"]
        and [one["header"] for one in walls["columns"][2:4]] == ["NetArea [m2]", "GrossVolume [m3]"]
        and walls["rows"][1]["cells"][:3] == ["W 1", "2", "12.626"]
        and len(body["tables"][3]["columns"]) == 14
        and body["info"] == {"element_count": 7}
    )


CASES = [
    Case("mappings", of("shared"), check=lambda body: body["total"] == 4),
    Case("mappings of one target", of("shared", "&target=boq"), check=lambda body: body["total"] == 2),
    Case("mappings page", of("shared", "&offset=1&limit=1")),
    Case("mappings past the end", of("shared", "&offset=9"), who="viewer"),
    Case("mappings of another project", of("mine"), check=lambda body: body["total"] == 1),
    Case("mappings of a foreign project", of("foreign"), expect=404),
    Case("mappings stranger", of("shared"), who="stranger", expect=404),
    Case("mappings of an unknown target", of("shared", "&target=cost"), expect=422, by="python"),
    Case(
        "table sets, newest first",
        sets("shared"),
        check=lambda body: body["total"] == 5 and [one["table_count"] for one in body["items"]] == [1, 0, 1, 1, 4],
    ),
    Case("table sets of one source", sets("shared", "&source_id=plan-1"), check=lambda body: body["total"] == 2),
    Case("table sets of an empty source", sets("shared", "&source_id="), check=lambda body: body["total"] == 5),
    Case(
        "table sets of one schedule",
        sets("shared", f"&schedule_document_id={PLAN}"),
        check=lambda body: body["total"] == 1 and body["items"][0]["schedule_version"] == 2,
    ),
    Case(
        "a page of table sets",
        sets("shared", "&offset=1&limit=2"),
        check=lambda body: body["total"] == 5 and len(body["items"]) == 2,
    ),
    Case("table sets past the end", sets("shared", "&offset=9"), check=lambda body: body["items"] == []),
    Case("no table sets", sets("mine"), check=lambda body: body["total"] == 0),
    Case("table sets of a foreign project", sets("foreign"), expect=404),
    Case("too many table sets", sets("shared", "&limit=501"), expect=422, by="python"),
    Case("table sets of a long source", sets("shared", "&source_id=" + "x" * 65), expect=422, by="python"),
    Case("table sets of no schedule id", sets("shared", "&schedule_document_id=x"), expect=422, by="python"),
    Case("table sets without a project", ROOT + "sets/", expect=422, by="python"),
    Case(
        "one table set",
        ROOT + "sets/" + SET,
        check=lambda body: len(body["tables"]) == 4 and "own" not in body["tables"][1] and body["info"]["pages"] == 3,
    ),
    Case("an exported table set", ROOT + "sets/" + ID.format(22), check=lambda body: len(body["current_tables"]) == 1),
    Case("a table set without tables", ROOT + "sets/" + ID.format(23), check=lambda body: body["tables"] == []),
    Case("a foreign table set", ROOT + "sets/" + ID.format(24), expect=404),
    Case("no table set", ROOT + "sets/" + UNKNOWN, expect=404),
    Case(
        "findings of a table set",
        ROOT + f"sets/{SET}/validation/",
        check=lambda body: (
            body["status"] == "errors"
            and [one["element_ref"] for one in body["errors"]] == ["table:2"]
            and len(body["warnings"]) == 53
        ),
    ),
    Case(
        "findings in German",
        ROOT + f"sets/{SET}/validation/",
        headers={"Accept-Language": "de"},
        check=lambda body: body["errors"][0]["message"] == "Tabelle #3 ist leer.",
    ),
    Case(
        "a table set without findings",
        ROOT + f"sets/{ID.format(21)}/validation/",
        check=lambda body: body == {"status": "passed", "errors": [], "warnings": []},
    ),
    Case(
        "findings of the exported tables",
        ROOT + f"sets/{ID.format(22)}/validation/",
        check=lambda body: body["status"] == "warnings" and "Blatt 2" in body["warnings"][0]["message"],
    ),
    Case(
        "findings without tables",
        ROOT + f"sets/{ID.format(23)}/validation/",
        check=lambda body: body["errors"][0]["element_ref"] == "table:none",
    ),
    Case("findings of a table without a title", ROOT + f"sets/{ID.format(25)}/validation/", by="python"),
    Case("findings of a foreign table set", ROOT + f"sets/{ID.format(24)}/validation/", expect=404),
    Case("findings of no table set", ROOT + f"sets/{UNKNOWN}/validation/", expect=404),
]
EMPTY = [
    Case("no mappings yet", of("shared"), check=lambda body: body["total"] == 0),
    Case("no table sets yet", sets("shared"), check=lambda body: body["total"] == 0),
]
LARGE = [of("mine")]

ONE = API + "{template_id}"
NEW = {"project_id": "{project_id}", "name": "New", "target": "boq", "column_map": {"quantity": "Menge"}}
BASE |= {"DELETE " + ONE: API + SHARED}
BODY |= {"POST " + API: NEW}


def save(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    if expect != 201:
        how.setdefault("leaves", {})
    return Case(name, API, method="POST", body={**NEW, "project_id": "{mine}", **body}, expect=expect, **how)


def delete(name: str, id: str = SHARED, expect: int = 204, who: str = "manager", **how: Any) -> Case:
    if expect not in (204, 0):
        how.setdefault("leaves", {})
    return Case(name, API + id, method="DELETE", expect=expect, who=who, **how)


ADDED, CHANGED, GONE = {f"INSERT {MAPPING}": 1}, {f"UPDATE {MAPPING}": 1}, {f"DELETE {MAPPING}": 1}
CASES += [
    save("a new mapping", {"name": " Ü ", "column_map": {"unit": "b", "quantity": "a"}}, leaves=ADDED),
    save("without columns", {"column_map": {}}, leaves=ADDED),
    save("saved over", {"name": "Usual"}, leaves=CHANGED),
    save("saved as it was", {"name": "Usual", "column_map": {"description": "Text", "ordinal": "Pos"}}, leaves={}),
    save("an unknown field", {"column_map": {"nothing": "a"}}, 422, by="python"),
    save("another key", {"owner": "x"}, 422, by="python"),
    save("in a foreign project", {"project_id": "{foreign}"}, 404),
    save("saved twice", {}, again=201),
    save("saved at once", {"name": "Usual"}, together=4),
    delete("a mapping deleted", leaves=GONE),
    delete("deleted by an editor", expect=403, who="ann"),
    delete("a foreign mapping deleted", THEIRS, 404, "lead"),
    delete("an unknown mapping deleted", UNKNOWN, 404, by="python"),
    delete("deleted twice", again=404),
    delete("deleted at once", expect=0, together=4, statuses=(204, 404), leaves=GONE),
]
WRITES = [
    schedule("a schedule of a model", check=whole_model),
    schedule("a schedule of a model twice", again=201, leaves={NEW_SET: 2, f"INSERT {TOLD}": 2, f"UPDATE {TOLD}": 2}),
    schedule("schedules of a model at once", together=3, leaves={NEW_SET: 3, f"INSERT {TOLD}": 3}),
    schedule(
        "a schedule of two categories",
        categories=["Slabs", "Walls"],
        check=lambda body: [one["title"] for one in body["tables"]] == ["Slabs", "Walls"],
    ),
    schedule("a schedule of an empty choice", categories=[], check=whole_model),
    schedule("a schedule of every category", categories=None, check=whole_model),
    schedule(
        "a schedule of an unknown category",
        categories=["Roofs"],
        check=lambda body: body["tables"] == [] and body["source_version"] == 0,
    ),
    schedule("a schedule of a foreign model", model_id=THEIR_MODEL, expect=404),
    schedule("a schedule of no model", model_id=UNKNOWN, expect=404),
    schedule("a schedule in a foreign project", project_id="{foreign}", model_id=THEIR_MODEL, expect=404),
    schedule("a schedule as viewer", who="viewer", expect=403),
    schedule("a schedule with a field of its own", title="x", expect=422, by="python"),
    schedule("a schedule of a wrong category", categories=[1], expect=422, by="python"),
    schedule("a schedule of too many categories", categories=["x"] * 201, expect=422, by="python"),
    schedule("a schedule without a model", model_id=None, expect=422, by="python"),
]
CASES += WRITES
