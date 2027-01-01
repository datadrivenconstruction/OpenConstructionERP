"""Cases for production norms and their materials."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

API = "/api/v1/norm-expansion/norms"
ID = "3a6e0000-0000-4000-8000-{:012}"
ONE = f"{API}/{ID.format(0)}"
LINE = "3a6f0000-0000-4000-8000-{:012}"

TABLES = ["oe_norm_expansion_material", "oe_norm_expansion_norm"]


async def seed(world: World) -> None:
    norms = [("WALL.brick", "Mauerwerk «Süd»", "masonry", True), ("SLAB_c30", "Decke", "concrete", False),
             ("x-1", "50% sand", "masonry", True)]  # fmt: skip
    for at, (key, name, category, active) in enumerate(norms):
        await world.add(
            "oe_norm_expansion_norm", id=ID.format(at), work_key=key, name=name, unit="m2", category=category,
            labor_hours_per_unit=Decimal("1.250000"), machine_hours_per_unit=Decimal("0"), notes="", is_active=active,
            created_at=datetime(2026, 2, 1, tzinfo=UTC) + timedelta(hours=at),
        )  # fmt: skip
    for at, (norm, order) in enumerate(((0, 2), (0, 1), (1, 0))):
        await world.add(
            "oe_norm_expansion_material", id=LINE.format(at), norm_id=ID.format(norm), name=f"Material {at}", unit="kg",
            qty_per_unit=Decimal("0.000001") if at else Decimal("12345.5"), sort_order=order,
        )  # fmt: skip


EMPTY = [Case("no norms", f"{API}/", check=lambda body: body == [])]

CASES = [
    Case("norms", f"{API}/", check=lambda body: len(body) == 3 and len(body[2]["materials"]) == 2),
    Case("search by name", f"{API}/?q=%20MAUER%20", check=lambda body: len(body) == 1),
    Case("search by key", f"{API}/?q=slab", check=lambda body: len(body) == 1),
    Case("search with a wildcard", f"{API}/?q=%25"),
    Case("one category, active", f"{API}/?category=masonry&active_only=true", check=lambda body: len(body) == 2),
    Case("a page", f"{API}/?offset=1&limit=1"),
    Case("too many", f"{API}/?limit=501", expect=422, by="python"),
    Case("one norm", ONE, check=lambda body: body["materials"][0]["sort_order"] == 1),
    Case("no such norm", f"{API}/{ID.format(9)}", expect=404, by="python"),
]

BASE = {API + "/{norm_id}": ONE}

# ── Writes ─────────────────────────────────────────────────────────────────

ROOT = "/api/v1/norm-expansion"
ADD = API + "/{norm_id}/materials/"
MATERIAL = ROOT + "/materials/{material_id}"
EXPAND, BATCH = f"{ROOT}/expand", f"{ROOT}/expand-batch"
NOTHING = ID.format(99)
ADDED = {"INSERT oe_norm_expansion_material": 1}
NORM_GONE = {"DELETE oe_norm_expansion_norm": 1, "DELETE oe_norm_expansion_material": 2}
LINE_GONE = {"DELETE oe_norm_expansion_material": 1}
ITEM = {"work_key": "WALL.brick", "quantity": "2.5"}

NEW = {"work_key": "PLASTER", "unit": "m2"}

BODY = {
    f"POST {API}/": NEW,
    "PATCH " + API + "/{norm_id}": {"name": "New"},
    f"POST {ADD}": {"name": "Sand", "unit": "kg"},
    f"POST {EXPAND}": ITEM,
    f"POST {BATCH}": {"items": [ITEM]},
}
BASE |= {
    "PATCH " + API + "/{norm_id}": ONE,
    "DELETE " + API + "/{norm_id}": ONE,
    f"POST {ADD}": f"{ONE}/materials/",
    f"DELETE {MATERIAL}": f"{ROOT}/materials/{LINE.format(0)}",
}


def add(what: str, body: dict, expect: int = 201, norm: str = ID.format(0), **how: object) -> Case:
    how.setdefault("leaves", ADDED if expect == 201 else {})
    body = {"name": "Sand", "unit": "kg"} | body
    return Case(f"material: {what}", f"{API}/{norm}/materials/", method="POST", body=body, expect=expect, **how)


def grow(what: str, body: object, expect: int = 200, path: str = EXPAND, **how: object) -> Case:
    return Case(f"expand: {what}", path, method="POST", body=body, expect=expect, leaves={}, **how)


def drop(
    what: str, path: str, expect: int = 204, leaves: dict | None = None, who: str = "manager", **how: object
) -> Case:
    return Case(what, path, who=who, method="DELETE", expect=expect, leaves=leaves or {}, **how)


GERMAN = {"Accept-Language": "de"}
FIRST = f"{ROOT}/materials/{LINE.format(0)}"
CASES += [
    add(
        "every field",
        {"name": " Kalk ", "qty_per_unit": "1.5", "sort_order": 7},
        check=lambda body: (body["name"], body["qty_per_unit"], body["sort_order"]) == ("Kalk", "1.5", 7),
    ),
    add("defaults", {}, check=lambda body: (body["qty_per_unit"], body["sort_order"]) == ("0", 3)),
    add("order nought is the next", {"sort_order": 0}, check=lambda body: body["sort_order"] == 3),
    add("more decimals", {"qty_per_unit": "0.12345678"}, check=lambda body: body["qty_per_unit"] == "0.123457"),
    add("a float", {"qty_per_unit": 0.1}),
    add("a norm without materials", {}, norm=ID.format(2), check=lambda body: body["sort_order"] == 0),
    add("a negative quantity", {"qty_per_unit": "-1"}, 422, by="python"),
    add("a null quantity", {"qty_per_unit": None}, 422, by="python"),
    add("no unit", {"unit": " "}, 422, by="python"),
    add("an order too late", {"sort_order": 100001}, 422, by="python"),
    add("an unknown norm", {}, 404, norm=NOTHING),
    add("an unknown norm, German", {}, 404, norm=NOTHING, headers=GERMAN),
    add("by a viewer", {}, 403, who="viewer"),
    add("twice", {"sort_order": 5}, again=201, leaves={"INSERT oe_norm_expansion_material": 2}),
    add("at once", {"sort_order": 5}, together=3, leaves={"INSERT oe_norm_expansion_material": 3}),
    drop("norm: removed", ONE, leaves=NORM_GONE),
    drop("norm: twice", ONE, leaves=NORM_GONE, again=404),
    drop("norm: at once", ONE, 0, NORM_GONE, together=4, statuses=(204, 404)),
    drop("norm: unknown", f"{API}/{NOTHING}", 404),
    drop("norm: unknown, German", f"{API}/{NOTHING}", 404, headers=GERMAN),
    drop("norm: by an editor", ONE, 403, who="ann"),
    drop("line: removed", FIRST, leaves=LINE_GONE, who="ann"),
    drop("line: twice", FIRST, leaves=LINE_GONE, again=404),
    drop("line: at once", FIRST, 0, LINE_GONE, together=4, statuses=(204, 404)),
    drop("line: unknown", f"{ROOT}/materials/{NOTHING}", 404),
    drop("line: unknown, German", f"{ROOT}/materials/{NOTHING}", 404, headers=GERMAN),
    drop("line: by a viewer", FIRST, 403, who="viewer"),
    grow("a wall", ITEM, check=lambda body: body["labor_hours"] == "3.1250" and len(body["materials"]) == 2),
    grow("by a viewer", ITEM, who="viewer"),
    grow("a padded key and a number", {"work_key": " WALL.brick ", "quantity": 2.50}),
    grow("zeros that stay", {"work_key": "WALL.brick", "quantity": "2.500"}, check=lambda b: b["quantity"] == "2.500"),
    grow("many digits", {"work_key": "WALL.brick", "quantity": "1234.567890123456789012345678901"}, by="python"),
    grow("the most", {"work_key": "WALL.brick", "quantity": "1000000000"}),
    grow("an inactive norm", {"work_key": "SLAB_c30", "quantity": "1"}),
    grow("an unknown key", {"work_key": "none", "quantity": "1"}, 404, by="python"),
    grow("no quantity", {"work_key": "WALL.brick", "quantity": "0"}, 422, by="python"),
    grow("too much", {"work_key": "WALL.brick", "quantity": "1000000001"}, 422, by="python"),
    grow(
        "a batch",
        {"items": [ITEM, {"work_key": "none", "quantity": 1}, {"work_key": "x-1", "quantity": "3"}, ITEM]},
        path=BATCH,
        check=lambda body: len(body["results"]) == 3 and body["unmatched"] == ["none"],
    ),
    grow("a batch of nothing known", {"items": [{"work_key": "none", "quantity": 1}]}, path=BATCH),
    grow("a batch at once", {"items": [ITEM]}, path=BATCH, together=3),
    grow("an empty batch", {"items": []}, 422, path=BATCH, by="python"),
    grow("a batch too long", {"items": [ITEM] * 501}, 422, path=BATCH, by="python"),
]

# ── Norms, with what their rules find ──────────────────────────────────────


def norm(what: str, body: object, expect: int = 201, lines: int = 0, **how: object) -> Case:
    made = {"INSERT oe_norm_expansion_norm": 1} | ({"INSERT oe_norm_expansion_material": lines} if lines else {})
    if expect:
        how.setdefault("leaves", made if expect == 201 else {})
    sent = NEW | body if isinstance(body, dict) else body
    return Case(f"new norm: {what}", f"{API}/", method="POST", body=sent, expect=expect, **how)


def edit(what: str, body: object, expect: int = 200, path: str = ONE, **how: object) -> Case:
    how.setdefault("leaves", {"UPDATE oe_norm_expansion_norm": 1} if expect == 200 else {})
    return Case(f"norm: {what}", path, method="PATCH", body=body, expect=expect, **how)


def warned(*rules: str) -> object:
    """The answer warns of these rules, in this order."""
    return lambda body: [w["rule_id"] for w in body["validation_warnings"]] == [f"norm_expansion.{r}" for r in rules]


SAND = {"name": "Sand", "unit": "t", "qty_per_unit": "1.50"}
CASES += [
    norm("nothing in it", {}, check=warned("norm_has_demand")),
    norm("nothing in it, German", {}, headers=GERMAN, check=warned("norm_has_demand")),
    norm(
        "every field",
        {
            "work_key": " plaster_ü ",
            "name": " Putz ",
            "category": "finishes",
            "labor_hours_per_unit": "0.40",
            "machine_hours_per_unit": 0.05,
            "notes": "a\nb",
            "is_active": False,
            "materials": [
                SAND,
                {"name": "Lime", "unit": "kg", "qty_per_unit": "2", "sort_order": 9},
                SAND | {"unit": "kg"},
            ],
        },
        lines=3,
        check=lambda body: (
            body["labor_hours_per_unit"] == "0.40"
            and [line["sort_order"] for line in body["materials"]] == [0, 9, 2]
            and body["materials"][0]["qty_per_unit"] == "1.50"
            and body["validation_warnings"] == []
        ),
    ),
    norm(
        "a material without a quantity and one twice",
        {"materials": [SAND, {"name": "Gypsum", "unit": "kg"}, SAND | {"name": "sand"}]},
        lines=3,
        check=lambda body: (
            warned("material_qty_positive", "no_duplicate_material")(body)
            and body["validation_warnings"][0]["params"] == {"materials": ["Gypsum"]}
            and body["validation_warnings"][0]["suggestion"] is None
        ),
    ),
    norm("only machines", {"machine_hours_per_unit": "0.0000004"}, check=warned("norm_has_demand")),
    norm("a key in use", {"work_key": "x-1"}, 409),
    norm("a key in use, German", {"work_key": "x-1"}, 409, headers=GERMAN),
    norm("a key in another case", {"work_key": "X-1"}),
    norm("no unit", {"unit": ""}, 422, by="python"),
    norm("negative hours", {"labor_hours_per_unit": "-1"}, 422, by="python"),
    norm("too many hours", {"labor_hours_per_unit": "1000000000.0000001"}, 422, by="python"),
    norm("a null for the materials", {"materials": None}, 422, by="python"),
    norm("a material without a name", {"materials": [SAND | {"name": " "}]}, 422, by="python"),
    norm("no body", "[]", 422, by="python"),
    norm("by a viewer", {}, 403, who="viewer"),
    norm("sent again", {}, again=409, leaves={"INSERT oe_norm_expansion_norm": 1}),
    norm("at once", {}, 0, together=3, statuses=(201, 409, 500), leaves={"INSERT oe_norm_expansion_norm": 1}),
    edit(
        "texts",
        {"name": " Neu ", "category": "", "notes": "x", "unit": "m3"},
        check=lambda body: body["name"] == "Neu" and body["labor_hours_per_unit"] == "1.250000",
    ),
    edit("hours", {"labor_hours_per_unit": "1.50"}, check=lambda body: body["labor_hours_per_unit"] == "1.50"),
    edit("no demand but materials", {"labor_hours_per_unit": 0}, check=warned()),
    edit("no demand", {"labor_hours_per_unit": 0}, path=f"{API}/{ID.format(2)}", check=warned("norm_has_demand")),
    edit("the same", {"name": "Decke", "labor_hours_per_unit": "1.25"}, path=f"{API}/{ID.format(1)}", leaves={}),
    edit("nothing", {}, leaves={}),
    edit("a new key", {"work_key": "WALL.new"}),
    edit("its own key", {"work_key": "WALL.brick"}, leaves={}),
    edit("a key in use", {"work_key": "x-1"}, 409),
    edit("a null", {"name": None}, 422, by="python"),
    edit("a null nobody asks for", {"other": None}, 422, by="python"),
    edit("an unknown norm", {"name": "x"}, 404, path=f"{API}/{NOTHING}"),
    edit("an unknown norm, German", {"name": "x"}, 404, path=f"{API}/{NOTHING}", headers=GERMAN),
    edit("by a viewer", {"name": "x"}, 403, who="viewer"),
    edit("twice", {"name": "x"}, again=200),
    edit("at once", {"name": "x"}, together=3, python_repeats=True),
]
