"""Sets of requirements to a model."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_bim_requirement", "oe_bim_requirement_set"]
ROOT = "/api/v1/bim-requirements/sets/"
LIST = ROOT + "?project_id={shared}"
FULL, BARE, FOREIGN = (f"7d030000-0000-4000-8000-00000000000{i}" for i in range(1, 4))
UNKNOWN = "7d030000-0000-4000-8000-000000000009"
BASE = {ROOT + "{set_id}/": f"{ROOT}{FULL}/"}
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)


async def seed(world: World) -> None:
    async def requirement_set(at: int, row: str, project: str = "shared", **values: Any) -> None:
        plain = {
            "name": f"set {at}",
            "description": "",
            "source_format": "Excel",
            "source_filename": "a.xlsx",
            "created_by": world.people["ann"],
            "created_at": START + timedelta(minutes=at),
        }
        await world.add("oe_bim_requirement_set", id=row, project_id=world.projects[project], **{**plain, **values})

    async def requirement(at: int, **values: Any) -> None:
        plain = {
            "requirement_set_id": FULL,
            "property_name": f"property {at}",
            "source_format": "Excel",
            "source_ref": f"row {at}",
            "is_active": True,
            "created_at": START + timedelta(seconds=at),
        }
        await world.add("oe_bim_requirement", **{**plain, **values})

    await requirement_set(1, FULL, name="Türen", description="Огнестойкость", metadata='{"rows": 2, "share": 0.5}')
    await requirement_set(2, BARE)
    await requirement_set(3, FOREIGN, "foreign")
    await requirement(
        2,
        property_group="Pset_DoorCommon",
        element_filter=json.dumps({"ifc_class": "IfcDoor"}),
        constraint_def=json.dumps({"datatype": "string", "enum": ["T30", "T90"]}),
        context=json.dumps({"phase": "LP5"}),
    )
    await requirement(1, is_active=False, context="null")


EMPTY = [Case("no sets", LIST, check=lambda body: body == [])]
CASES = [
    Case("newest first", LIST, check=lambda body: [row["name"] for row in body] == ["set 2", "Türen"]),
    Case("a page", LIST + "&limit=1&offset=1", check=lambda body: [row["name"] for row in body] == ["Türen"]),
    Case("a page that is too long", LIST + "&limit=101", expect=422, by="python"),
    Case("no project", ROOT, expect=422, by="python"),
    Case(
        "one set",
        f"{ROOT}{FULL}/",
        check=lambda body: [row["property_name"] for row in body["requirements"]] == ["property 1", "property 2"],
    ),
    Case("a set without requirements", f"{ROOT}{BARE}/", check=lambda body: body["requirements"] == []),
    Case("a set of a foreign project", f"{ROOT}{FOREIGN}/", who="stranger", expect=404, by="python"),
    Case("an unknown set", f"{ROOT}{UNKNOWN}/", expect=404, by="python"),
]


def drop(name: str, set_id: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, ROOT + set_id + "/", method="DELETE", expect=expect, **how)


GONE = {"DELETE oe_bim_requirement_set": 1, "DELETE oe_bim_requirement": 2}
CASES += [
    drop("delete a set", FULL, leaves=GONE, again=404),
    drop("delete an empty set", BARE, leaves={"DELETE oe_bim_requirement_set": 1}),
    drop("delete at once", BARE, together=4, statuses=(204, 404)),
    drop("delete someone else's set", FOREIGN, 404, who="stranger", leaves={}),
    drop("delete no set", "7d030000-0000-4000-8000-0000000000ff", 404, leaves={}),
    drop("delete, viewer", FULL, 403, who="viewer", leaves={}),
    drop("delete, no sign-in", FULL, 401, who=None),
]
