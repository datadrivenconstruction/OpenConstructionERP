"""Assemblies: each caller's recipes and their uses, the figures and the templates."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, Reader, World

TABLES = [
    "oe_assemblies_component",
    "oe_assemblies_assembly",
    "oe_assemblies_template",
    "oe_boq_position",
    "oe_boq_boq",
]
ROOT = "/api/v1/assemblies/"
STATS, TEMPLATES = ROOT + "stats/", ROOT + "templates/"
START = datetime(2026, 2, 3, 6, 0, 0, 450000, tzinfo=UTC)
ID = "a55e0000-0000-4000-8000-{:012d}"
UNKNOWN = ID.format(999)

ONE = ROOT + "{}"
#: The record of the general cases is ann's; anyone else but an administrator is told it is not there.
READERS = {"/api/v1/assemblies/{assembly_id}": Reader(("ann",), refused=404)}


async def seed(world: World) -> None:
    ann, ben, mine = world.people["ann"], world.people["ben"], world.projects["mine"]
    # number, code, owner, category, unit, rate, project, template, active, tags
    for number, code, owner, category, unit, rate, project, template, active, tags in (
        (1, "B-wall", ann, "concrete", "m3", "185.50", mine, False, True, ["a", "b"]),
        (2, "A-slab", ann, "", "m2", "0", None, True, True, []),
        (3, "C-roof", ann, "concrete", "m2", "12.3456", None, False, True, None),
        (4, "D-bens", ben, "steel", "kg", "4.20", world.projects["shared"], False, True, None),
        (5, "E-gone", ann, "concrete", "m3", "1", None, False, False, None),
        (6, "F-nobody", None, "timber", "m", "7", None, True, True, None),
    ):
        await world.add(
            "oe_assemblies_assembly",
            id=ID.format(number),
            code=code,
            name=f"Aufbau «{code}»",
            description="Zeile\n" if number == 1 else "",
            unit=unit,
            category=category,
            classification=json.dumps({"din276": "330"} if number == 1 else {}),
            total_rate=rate,
            currency="EUR" if number == 1 else "",
            bid_factor="1.15" if number == 1 else "1.0",
            regional_factors=json.dumps({"de": 1.1, "at": 1} if number == 1 else {}),
            parameters=json.dumps([]),
            is_template=template,
            project_id=project,
            owner_id=owner,
            is_active=active,
            metadata=json.dumps({} if tags is None else {"tags": tags, "note": {"z": None}}),
            created_at=START + timedelta(days=number),
        )
    for number, sort, factor, quantity, cost, total in (
        (11, 2, "1.0", "2.5", "10.00", "25.00"),
        (12, 1, "0.0125", "1000", "0.000001", "1000"),
        (13, 3, "1", "0", "", "0"),
    ):
        await world.add(
            "oe_assemblies_component",
            id=ID.format(number),
            assembly_id=ID.format(1),
            cost_item_id=None,
            catalog_resource_id=None,
            description=f"Teil {number}",
            resource_type="material" if number == 11 else None,
            factor=factor,
            quantity=quantity,
            quantity_formula="2*a" if number == 12 else None,
            tax_code="DE19" if number == 11 else None,
            tax_rate="19" if number == 11 else None,
            tax_status="taxable" if number == 11 else None,
            price_includes_tax=False if number == 11 else None,
            input_tax_treatment=None,
            unit="m3",
            unit_cost=cost,
            total=total,
            sort_order=sort,
            metadata=json.dumps({"share": 0.5}),
        )
    for number, owner, project in ((51, ann, mine), (52, ben, world.projects["foreign"])):
        await world.add(
            "oe_boq_boq",
            id=ID.format(number),
            project_id=project,
            name="LV",
            description="",
            status="draft",
            is_locked=False,
            metadata=json.dumps({}),
        )
    # Recipe 3 is used twice by ann, recipe 1 once by ann and twice in ben's project.
    for number, boq, recipe, source in (
        (61, 51, 3, "assembly"),
        (62, 51, 3, "assembly"),
        (63, 51, 1, "assembly"),
        (64, 52, 1, "assembly"),
        (65, 52, 1, "assembly"),
        (66, 51, 2, "manual"),
    ):
        await world.add(
            "oe_boq_position",
            id=ID.format(number),
            boq_id=ID.format(boq),
            ordinal=str(number),
            description="Position",
            unit="m2",
            quantity="1",
            unit_rate="1",
            total="1",
            source=source,
            classification=json.dumps({}),
            validation_status="pending",
            cad_element_ids=json.dumps([]),
            sort_order=number,
            version=1,
            metadata=json.dumps({"assembly_id": ID.format(recipe)}),
        )
    for number, category, name in ((71, "walls", "Wand B"), (72, "slabs", "Decke"), (73, "walls", "Wand A")):
        await world.add(
            "oe_assemblies_template",
            id=ID.format(number),
            name=name,
            name_translations=json.dumps({"de": name} if number == 71 else {}),
            category=category,
            unit="m2",
            components=json.dumps([{"description": "x", "factor": 1.5}, {"description": "y"}] if number == 71 else []),
            classification=json.dumps({"din276": "330"}),
            tags=json.dumps(["a"]),
            is_builtin=number != 73,
        )


def ids(*numbers: int):  # noqa: ANN201
    """An admin also sees the assemblies that other modules seed."""
    return lambda body: [i["id"] for i in body["items"] if i["id"][:8] == ID[:8]] == [ID.format(n) for n in numbers]


EMPTY = [
    Case("no assemblies", ROOT, check=lambda body: body["items"] == [] and body["total"] == 0),
    Case("no figures", STATS, check=lambda body: body["total"] == 0),
    Case("no templates", TEMPLATES, check=lambda body: body["total"] == 0),
]
CASES = [
    Case("own assemblies by code", ROOT, check=ids(2, 1, 3)),
    Case("another person's", ROOT, who="ben", check=ids(4)),
    Case("an admin sees every one", ROOT, who="admin", check=ids(2, 1, 3, 4, 6)),
    Case("assemblies, German", ROOT, headers={"Accept-Language": "de"}),
    Case("one category", ROOT + "?category=concrete", check=ids(1, 3)),
    Case("an empty category filter", ROOT + "?category=&unit=", check=ids(2, 1, 3)),
    Case("one unit", ROOT + "?unit=m2", check=ids(2, 3)),
    Case("of one project", ROOT + "?project_id={mine}", check=ids(1)),
    Case("of a project that is none", ROOT + "?project_id=nothing", expect=422, by="python"),
    Case("templates of one's own", ROOT + "?is_template=true", check=ids(2)),
    Case("a page", ROOT + "?offset=1&limit=1", check=ids(1)),
    Case("a page past the end", ROOT + "?offset=9", check=ids()),
    Case("a limit too large", ROOT + "?limit=501", expect=422, by="python"),
    Case("a word search is Python's", ROOT + "?q=wall", by="python"),
    Case("a tag filter is Python's", ROOT + "?tag=a", by="python"),
    Case(
        "figures",
        STATS,
        check=lambda body: body["total"] == 3 and [m["usage_count"] for m in body["most_used"]] == [2, 1],
    ),
    Case("figures of an admin", STATS, who="admin", check=lambda body: body["total"] >= 5),
    Case("templates by category and name", TEMPLATES, check=ids(72, 73, 71)),
    Case("templates of one category", TEMPLATES + "?category=walls", check=ids(73, 71)),
    Case("a page of templates", TEMPLATES + "?offset=2&limit=2", check=ids(71)),
    Case("a template search is Python's", TEMPLATES + "?din276=330", by="python"),
    Case("one template", TEMPLATES + ID.format(71), check=lambda body: body["component_count"] == 2),
    Case("unknown template", TEMPLATES + UNKNOWN, expect=404, by="python"),
    Case("template id that is none", TEMPLATES + "nothing", expect=0, by="python"),
    Case("one assembly with components", ONE.format(ID.format(1)), check=lambda b: len(b["components"]) == 3),
    Case("an admin opens any assembly", ONE.format(ID.format(4)), who="admin"),
    Case("somebody else's assembly", ONE.format(ID.format(4)), expect=404, by="python"),
    Case("an assembly nobody owns", ONE.format(ID.format(6)), expect=404, by="python"),
    Case("unknown assembly", ONE.format(UNKNOWN), expect=404, by="python"),
    Case("assembly id that is none", ONE.format("nothing"), expect=0, by="python"),
]

REORDER = "/api/v1/assemblies/{ordered}/reorder-components/"
ORDER = {"component_ids": ["{second}", "{first}"]}
PARTS = "oe_assemblies_component"


async def arrive(world: World) -> None:
    """An assembly of two components that only the reorder changes."""
    world.objects["ordered"] = await world.fill("oe_assemblies_assembly", owner_id=world.people["ann"], code="ORD")
    for at, name in enumerate(("first", "second")):
        world.objects[name] = await world.fill(PARTS, assembly_id=world.objects["ordered"], sort_order=at)


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_assemblies_assembly WHERE id = $1", world.objects["ordered"])


BODY = {"POST /api/v1/assemblies/{assembly_id}/reorder-components/": ORDER}

CASES += [
    Case("reorder", REORDER, method="POST", body=ORDER, leaves={f"UPDATE {PARTS}": 2}),
    Case("reorder too few", REORDER, method="POST", body={"component_ids": ["{first}"]}, expect=400, by="python"),
    Case("reorder, an outsider", REORDER, who="stranger", method="POST", body=ORDER, expect=404, by="python"),
]
