"""Assemblies: each caller's recipes and their uses, the figures and the templates."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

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
READERS = {
    "/api/v1/assemblies/{assembly_id}": Reader(("ann",), refused=404),
    "POST /api/v1/assemblies/{assembly_id}/reorder-components/": Reader(("ann", "viewer"), refused=404),
}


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
PARTS, ASSEMBLY = "oe_assemblies_component", "oe_assemblies_assembly"


async def arrive(world: World) -> None:
    """An assembly of two components that only the reorder changes."""
    world.objects["ordered"] = await world.fill("oe_assemblies_assembly", owner_id=world.people["ann"], code="ORD")
    for at, name in enumerate(("first", "second")):
        world.objects[name] = await world.fill(PARTS, assembly_id=world.objects["ordered"], sort_order=at)
    #: An assembly to change, one with parameters and one with a number the rules refuse.
    ann, bare = world.people["ann"], {"currency": "EUR", "total_rate": "28.75", "bid_factor": "1.15"}
    kept = json.dumps({"tags": ["a"], "b": 1, "note": "x"})
    world.objects["edited"] = await world.fill(ASSEMBLY, owner_id=ann, code="EDIT", metadata=kept, **bare)
    asked = json.dumps([{"name": "h", "kind": "input", "value": "2.5", "unit": "m", "description": ""}])
    world.objects["asked"] = await world.fill(ASSEMBLY, owner_id=ann, code="ASKS", parameters=asked, **bare)
    world.objects["broken"] = await world.fill(ASSEMBLY, owner_id=ann, code="BROKEN", **bare)
    world.objects["empty"] = await world.fill(ASSEMBLY, owner_id=ann, code="EMPTY", **bare)
    part = {"unit": "m3", "unit_cost": "10.00", "quantity": "2.5", "total": "25.00", "description": "Beton"}
    for name, assembly, factor in (("part", "edited", "1.0"), ("other", "edited", "1"), ("wrong", "broken", "11")):
        values = {**part, "assembly_id": world.objects[assembly], "factor": factor, "metadata": '{"waste_pct": "5"}'}
        world.objects[name] = await world.fill(PARTS, resource_type="material", sort_order=3, **values)


async def leave(world: World) -> None:
    seeded = [world.objects[name] for name in ("ordered", "edited", "asked", "broken", "empty")]
    await world.db.execute("DELETE FROM oe_assemblies_assembly WHERE id = ANY($1)", seeded)


BODY = {
    "POST /api/v1/assemblies/{assembly_id}/reorder-components/": ORDER,
    "POST /api/v1/assemblies/": {"code": "NEW", "name": "x", "unit": "m2"},
    "PATCH /api/v1/assemblies/{assembly_id}": {"name": "x"},
    "POST /api/v1/assemblies/{assembly_id}/components/": {"unit": "m3"},
    "PATCH /api/v1/assemblies/{assembly_id}/components/{component_id}": {"factor": 2},
    "POST /api/v1/assemblies/{assembly_id}/clone/": {},
    "PATCH /api/v1/assemblies/{assembly_id}/tags/": {"tags": ["x"]},
}
BASE = {
    "PATCH /api/v1/assemblies/{assembly_id}/components/{component_id}": ROOT + "{edited}/components/{part}",
    "DELETE /api/v1/assemblies/{assembly_id}/components/{component_id}": ROOT + "{edited}/components/{part}",
}

CASES += [
    Case("reorder", REORDER, method="POST", body=ORDER, leaves={f"UPDATE {PARTS}": 2}),
    Case("reorder too few", REORDER, method="POST", body={"component_ids": ["{first}"]}, expect=400, by="python"),
    Case("reorder, an outsider", REORDER, who="stranger", method="POST", body=ORDER, expect=404, by="python"),
]


def heard(events: int) -> dict[str, int]:
    """The deliveries of the webhook that the events of a change leave."""
    return {"INSERT oe_integrations_delivery": events, "UPDATE oe_integrations_delivery": events}


def one(name: str, method: str, path: str, expect: int = 200, body: Any = None, **how: Any) -> Case:
    if expect >= 400:
        how = {"leaves": {}, "by": "python", **how}
    return Case(name, ROOT + path, method=method, expect=expect, body=body, **how)


def new(name: str, body: dict[str, Any] | None = None, expect: int = 201, **how: Any) -> Case:
    if expect == 201:
        how.setdefault("leaves", {f"INSERT {ASSEMBLY}": 1, **heard(1)})
    return one(
        f"new: {name}", "POST", "", expect, {"code": " NEU 1 ", "name": "Wand", "unit": "m2", **(body or {})}, **how
    )


def edit(name: str, body: Any, expect: int = 200, of: str = "{edited}", times: int = 1, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", {f"UPDATE {ASSEMBLY}": times, **heard(1)})
    return one(f"edit: {name}", "PATCH", of, expect, body, **how)


def add(name: str, body: dict[str, Any], expect: int = 201, of: str = "{edited}", **how: Any) -> Case:
    if expect == 201:
        how.setdefault("leaves", {f"INSERT {PARTS}": 1, f"UPDATE {ASSEMBLY}": 1, **heard(1)})
    return one(f"add: {name}", "POST", of + "/components/", expect, {"unit": "m3", **body}, **how)


def part(name: str, body: Any, expect: int = 200, of: str = "{edited}/components/{part}", **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", {f"UPDATE {PARTS}": 1, f"UPDATE {ASSEMBLY}": 1, **heard(1)})
    return one(f"component: {name}", "PATCH", of, expect, body, **how)


FACTORS = {" de ": 1, "at": "1.25", "x": "NaN", "y": -1, "z": True, " ": 1, "w": {}, "v": None}
WHOLE = {
    "description": " Zeile ", "category": " Beton ", "classification": {"din276": "331", "a": None}, "currency": "TRY",
    "bid_factor": 1.25, "regional_factors": FACTORS, "parameters": [], "is_template": False,
    "metadata": {"tags": ["Ö"], "b": {"z": 1}}, "x": 1,
}  # fmt: skip
TAX = {
    "tax_code": " DE19 ", "tax_rate": "19.0", "tax_status": "taxable", "price_includes_tax": False,
    "input_tax_treatment": "recoverable",
}  # fmt: skip
PART = {
    **TAX, "name": " Stahl ", "description": " ", "factor": 0.5, "quantity": 8, "quantity_formula": " ",
    "unit_cost": 0, "unit_rate": "40.10", "resource_type": "Labor", "metadata": {"burden_pct": 12.5, "crew_size": 2},
}  # fmt: skip
CLONED = {f"INSERT {ASSEMBLY}": 1, f"INSERT {PARTS}": 2, **heard(1)}
CASES += [
    new("the least of it", check=lambda body: (body["code"], body["currency"], body["bid_factor"]) == ("NEU 1", "EUR", 1)),
    new("all of it", WHOLE, check=lambda body: body["regional_factors"] == {"de": 1.0, "at": 1.25}),
    new("no factors at all", {"regional_factors": "x"}),
    new("a code that is taken", {"code": "EDIT"}, 409),
    new("a code that is taken, German", {"code": "EDIT"}, 409, headers={"Accept-Language": "de"}),
    new("no name", {"name": " "}, 422),
    new("a negative bid factor", {"bid_factor": -1}, 422),
    new("with parameters", {"parameters": [{"name": "h", "value": "2.5"}]}, by="python", leaves=None),
    new("of a project", {"project_id": "{mine}"}, by="python", leaves=None),
    new("by a viewer", None, 403, who="viewer", by="rust"),
    edit("the name", {"name": " Decke "}, check=lambda body: (body["name"], body["component_count"]) == ("Decke", 2)),
    edit("all of it", WHOLE, times=2, check=lambda body: body["total_rate"] == 62.5),
    edit("nothing", {}, leaves={}),
    edit("metadata, one key away", {"metadata": {"b": None, "c": 1}}, check=lambda body: "b" not in body["metadata"]),
    edit("metadata and tags", {"metadata": {"tags": ["z"]}, "tags": [" Wand", "wand", ""]},
         check=lambda body: body["tags"] == ["wand"]),
    edit("null metadata", {"metadata": None, "tags": None}),
    edit("into a project", {"project_id": "{mine}"}, check=lambda body: body["project_id"]),
    edit("into somebody else's project", {"project_id": "{foreign}"}, 404),
    edit("out of any project", {"project_id": None}),
    edit("switched off", {"is_active": False}),
    edit("a code that is taken", {"code": "ORD"}, 409),
    edit("its own code", {"code": "EDIT"}),
    edit("a bid factor the rules refuse", {"bid_factor": 11}, 422),
    edit("a bid factor the rules refuse, German", {"bid_factor": 11}, 422, headers={"Accept-Language": "de"}),
    edit("a bid factor that only warns", {"bid_factor": 2.5}, times=2),
    edit("beside an old fault", {"bid_factor": 1.1}, of="{broken}", times=2),
    edit("one with parameters", {"name": "x"}, of="{asked}", by="python"),
    edit("a null name", {"name": None}, 0, by="python", leaves=None),
    edit("by an outsider", {"name": "x"}, 404, who="ben"),
    edit("by an admin", {"name": "x"}, who="admin"),
    edit("unknown", {"name": "x"}, 404, of=UNKNOWN),
    edit("four at once", {"bid_factor": 1.3}, times=2, together=4, leaves=None),
    one("tags", "PATCH", "{edited}/tags/", body={"tags": [" B ", "b", "", "Ü"]},
        leaves={f"UPDATE {ASSEMBLY}": 1, **heard(1)}, check=lambda body: body["tags"] == ["b", "ü"]),
    one("tags, none", "PATCH", "{edited}/tags/", body={}, leaves={f"UPDATE {ASSEMBLY}": 1, **heard(1)}),
    one("tags, too many", "PATCH", "{edited}/tags/", 422, {"tags": ["x"] * 21}),
    one("tags by an outsider", "PATCH", "{edited}/tags/", 404, {"tags": []}, who="ben"),
    one("copied", "POST", "{edited}/clone/", 201, {}, leaves=CLONED,
        check=lambda body: (body["code"], body["component_count"]) == ("EDIT-copy", 2)),
    one("copied under a code", "POST", "{edited}/clone/", 201, {"new_code": " Z "}, leaves=CLONED),
    one("copied, nothing in it", "POST", "{empty}/clone/", 201, {}, leaves={f"INSERT {ASSEMBLY}": 1, **heard(1)}),
    one("copied twice", "POST", "{edited}/clone/", 201, {}, leaves=None, again=409),
    one("copied to a code that is taken", "POST", "{edited}/clone/", 409, {"new_code": "ORD"}),
    one("copied into a project", "POST", "{edited}/clone/", 201, {"project_id": "{mine}"}, by="python", leaves=None),
    one("copied by an outsider", "POST", "{edited}/clone/", 404, {}, who="ben"),
    add("the least of it", {}, check=lambda body: (body["total"], body["sort_order"]) == ("0.00", 4)),
    add("all of it", PART, check=lambda body: (body["description"], body["unit_cost"]) == ("Stahl", "40.1")),
    add("material with waste", {"unit_cost": "10.00", "resource_type": "material", "metadata": {"waste_pct": 5}}),
    add("a machine with fuel", {"unit_cost": 100, "resource_type": "equipment",
                               "metadata": {"rental_days": 3, "fuel_cost": "20.5", "resource_type": "x"}}),
    add("waste that is no number", {"unit_cost": 1, "resource_type": "material", "metadata": {"waste_pct": "NaN"}}),
    add("the first", {"unit_cost": 3}, of="{empty}", check=lambda body: body["sort_order"] == 0),
    add("a factor the rules refuse", {"factor": 10.5}, 422),
    add("a factor the rules refuse, German", {"factor": 10.5}, 422, headers={"Accept-Language": "de"}),
    add("beside an old fault", {"factor": 1}, of="{broken}"),
    add("a formula", {"quantity_formula": "2*3"}, by="python"),
    add("to one with parameters", {}, of="{asked}", by="python"),
    add("a negative price", {"unit_cost": -1}, 422),
    add("a tax rate that is none", {"tax_rate": "101"}, 422),
    add("a cost item that is none", {"cost_item_id": UNKNOWN}, 0, by="python", leaves=None),
    add("by an outsider", {}, 404, who="ben"),
    add("four at once", {"unit_cost": 1}, alone=(201,) * 4, leaves={f"INSERT {PARTS}": 4, f"UPDATE {ASSEMBLY}": 1}),
    part("the quantity", {"quantity": 4}, check=lambda body: body["total"] == "42.00000"),
    part("all of it", {**PART, "unit_cost": "7.50", "sort_order": 1, "cost_item_id": None}),
    part("nulls", dict.fromkeys(["resource_type", "quantity_formula", "tax_code", "tax_rate", "cost_item_id"])),
    part("nothing", {}, check=lambda body: body["total"] == "26.25000"),
    part("a factor the rules refuse", {"factor": 12}, 422),
    part("beside an old fault", {"quantity": 1}, of="{broken}/components/{wrong}"),
    part("another fault in its place", {"factor": 12}, 422, of="{broken}/components/{wrong}"),
    part("a null factor", {"factor": None}, 0, by="python", leaves=None),
    part("of another assembly", {"factor": 1}, 404, of="{edited}/components/{wrong}"),
    part("by an outsider", {"factor": 1}, 404, who="ben"),
    one("component deleted", "DELETE", "{edited}/components/{part}", 204,
        leaves={f"DELETE {PARTS}": 1, f"UPDATE {ASSEMBLY}": 1, **heard(1)}),
    one("component deleted twice", "DELETE", "{edited}/components/{part}", 204, leaves=None, again=404),
    one("component deleted, of another", "DELETE", "{edited}/components/{wrong}", 404),
    one("component deleted by an outsider", "DELETE", "{edited}/components/{part}", 404, who="ben"),
    one("deleted", "DELETE", "{edited}", 204, leaves={f"DELETE {ASSEMBLY}": 1, f"DELETE {PARTS}": 2, **heard(1)}),
    one("deleted by an outsider", "DELETE", "{edited}", 404, who="ben"),
    one("deleted by a viewer", "DELETE", "{edited}", 403, who="viewer", by="rust"),
    one("deleted, unknown", "DELETE", UNKNOWN, 404),
]  # fmt: skip
