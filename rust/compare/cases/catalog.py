"""The resource catalogue: one resource, the cost items that use it, its tax profile and the removal of a region."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

ROOT = "/api/v1/catalog/"
ONE, USED = ROOT + "{resource_full}", ROOT + "{resource_full}/used-by/"

TABLES = ["oe_catalog_resource", "oe_costs_item"]
BODY = {"/api/v1/catalog/{resource_id}/tax/": {"tax_code": "VAT", "tax_rate": "19.0"}}
# Every count below is different and every usage count is its own, so no order is left open.
KINDS = ["material"] * 9 + ["labor"] * 5 + ["equipment"] * 3 + ["operator"]
PRICES = ("0", "0.00", "12.50", "1000", "-3.5", "0.000001", "123456.789")


async def seed(world: World) -> None:
    start = datetime(2026, 3, 1, 8, 0, 0, tzinfo=UTC)
    ticks = iter(range(1, 1000))

    async def add(table: str, **values: object) -> str:
        moment = start + timedelta(seconds=next(ticks), microseconds=7)
        return await world.add(table, created_at=moment, updated_at=moment, **values)

    regions = ["DE_BERLIN"] * 8 + ["RU_MOSCOW"] * 6 + [None] * 4
    for i, kind in enumerate(KINDS):
        specs: dict[str, object] = {"note": "Ü", "share": 2.5}
        if i == 3:
            specs["used_in_work_items"] = 42
        if i == 4:
            specs["used_in_work_items"] = 0
        row = await add(
            "oe_catalog_resource",
            resource_code=f"ME_{i:02d}",
            name=f"Beton Ü {i}",
            resource_type=kind,
            category="Concrete" if i < 11 else "Cranes" if i < 16 else "Ärger",
            unit="m3" if i % 2 else "h",
            base_price=PRICES[i % 7],
            min_price=PRICES[(i + 1) % 7],
            max_price=PRICES[(i + 2) % 7],
            currency="EUR",
            usage_count=1000 - i * 7,
            source="manual",
            region=regions[i],
            specifications=json.dumps(specs),
            tax_code="VAT" if i % 3 == 0 else None,
            tax_rate="19.0" if i % 3 == 0 else None,
            price_includes_tax=False if i % 3 == 0 else None,
            is_active=i != 17,
            metadata=json.dumps({"n": i, "ü": [1, None]}),
        )
        world.objects["resource_full" if i == 3 else f"resource_{i}"] = row
    for n in range(7):
        code = "ME_03" if n < 5 else "ME_030"
        parts = [{"code": "OTHER", "qty": 1}, {"code": code, "name": "Ünï", "quantity": 1.5, "unit_rate": "3.20"}]
        await add(
            "oe_costs_item",
            code=f"C-{7 - n}",
            description=f"Position Ü {n}",
            unit="m2",
            rate="12.30",
            source="cwicr",
            is_active=True,
            currency="" if n % 2 else "EUR",
            region="DE_BERLIN" if n % 2 else None,
            components=json.dumps(parts),
        )
    own = await add("oe_costs_catalog", name="Own rates", currency="EUR", created_by=world.people["ann"])
    await add(
        "oe_costs_item",
        code="C-0",
        description="Own",
        unit="m2",
        rate="1",
        source="manual",
        is_active=True,
        currency="EUR",
        catalog_id=own,
        components=json.dumps([{"code": "ME_03", "quantity": 1}]),
    )


CHANGED = {"UPDATE oe_catalog_resource": 1}
REGION = ROOT + "region/"


def tax(name: str, body: Any, expect: int = 200, path: str = ONE + "/tax/", **how: Any) -> Case:
    how.setdefault("leaves", CHANGED if expect == 200 else {})
    return Case(name, path, method="PATCH", expect=expect, body=body, **how)


def remove(name: str, region: str, rows: int, **how: Any) -> Case:
    how.setdefault("leaves", {"DELETE oe_catalog_resource": rows} if rows else {})
    how.setdefault("check", lambda body: body["deleted"] == rows)
    return Case(name, REGION + region, method="DELETE", **{"who": "manager", **how})


EVERY = {
    "tax_code": " VAT ",
    "tax_rate": "007.50",
    "tax_status": "taxable",
    "price_includes_tax": True,
    "input_tax_treatment": "recoverable",
}

WRITES = [
    tax("every field", EVERY, check=lambda b: (b["tax_code"], b["tax_rate"]) == ("VAT", "7.50")),
    tax("nothing sent clears all", {}, check=lambda b: b["tax_code"] is None and b["tax_rate"] is None),
    tax("nulls", dict.fromkeys(EVERY)),
    tax("blank texts", {"tax_code": "  ", "tax_rate": " "}, check=lambda b: b["tax_code"] is None),
    tax("a rate as a number", {"tax_rate": 18}, check=lambda b: b["tax_rate"] == "18"),
    tax("a rate as a fraction", {"tax_rate": 18.0}, check=lambda b: b["tax_rate"] == "18.0"),
    tax("the highest rate", {"tax_rate": "100.00"}),
    tax("a field nobody knows", {"colour": "red"}),
    tax("too high a rate", {"tax_rate": "100.01"}, 422, by="python"),
    tax("a negative rate", {"tax_rate": -1}, 422, by="python"),
    tax("a rate that is a word", {"tax_rate": "much"}, 422, by="python"),
    tax("a long code", {"tax_code": "x" * 51}, 422, by="python"),
    tax("another status", {"tax_status": "free"}, 422, by="python"),
    tax("a flag that is a text", {"price_includes_tax": "true"}, by="python"),
    tax("an unknown resource", {}, 404, ROOT + "{none}/tax/"),
    tax("an unknown resource, German", {}, 404, ROOT + "{none}/tax/", headers={"Accept-Language": "de"}),
    tax("an unknown resource and a bad body", {"tax_rate": -1}, 422, ROOT + "{none}/tax/", by="python"),
    tax("a viewer", {}, 403, who="viewer"),
    tax("sent twice", {"tax_code": "A"}, again=200, leaves={"UPDATE oe_catalog_resource": 2}),
    tax("sent four times at once", {"tax_code": "A"}, together=4),
    remove("a region", "DE_BERLIN", 8),
    remove("another region", "RU_MOSCOW", 6),
    remove("a region nobody has", "XX_NONE", 0),
    remove("a region in other letters", "de_berlin", 0),
    Case("an editor may not remove", REGION + "DE_BERLIN", method="DELETE", who="ann", expect=403, leaves={}),
    remove("removed twice", "DE_BERLIN", 8, again=200, check=None),
]

EMPTY = [Case("one, no rows", ONE, expect=404, by="python")]

CASES = [
    Case("one", ONE, check=lambda b: b["used_in_cost_items"] == 42),
    Case("one, a count of zero", ROOT + "{resource_4}", check=lambda b: b["used_in_cost_items"] == 0),
    Case("one, switched off", ROOT + "{resource_17}", check=lambda b: b["is_active"] is False),
    Case("one, unknown id", ROOT + "{none}", expect=404, by="python"),
    Case("used by", USED, check=lambda b: b["total"] == 6 and b["items"][0]["code"] == "C-0"),
    Case("used by, a page", USED + "?limit=2&offset=4", check=lambda b: len(b["items"]) == 2),
    Case("used by, without the items of others", USED, who="ben", check=lambda b: b["total"] == 5),
    Case("used by, an administrator reads all", USED, who="admin", check=lambda b: b["total"] == 6),
    Case("used by nothing", ROOT + "{resource_4}/used-by/", check=lambda b: b["total"] == 0),
    Case("used by, unknown id", ROOT + "{none}/used-by/", expect=404, by="python"),
    Case("used by, limit too high", USED + "?limit=501", expect=422, by="python"),
    *WRITES,
]


# -- A resource of one's own --

NEW = {
    "resource_code": "OWN-1", "name": "Beton Ü", "resource_type": "material", "category": "concrete",
    "unit": "m3", "base_price": "120.50",
}  # fmt: skip
ROOT_NEW = "/api/v1/catalog/"
BODY["POST " + ROOT_NEW] = NEW
ALL_FIELDS = {
    "min_price": "100", "max_price": 130.0, "currency": "CHF", "source": "own", "region": "DE_BERLIN",
    "specifications": {"z": 1, "a": 2, "used_in_work_items": 3}, "metadata": {"z": 1, "a": "ü"},
    "tax_code": " VAT ", "tax_rate": "19.0", "tax_status": "taxable", "price_includes_tax": True,
    "input_tax_treatment": "recoverable",
}  # fmt: skip
ADDED = {f"INSERT {TABLES[0]}": 1}


def resource(name: str, body: dict, expect: int = 201, **how) -> Case:
    how.setdefault("leaves", ADDED if expect == 201 else {})
    return Case(f"new resource: {name}", ROOT_NEW, method="POST", body=NEW | body, expect=expect, **how)


CASES += [
    resource("the least", {}, who="manager"),
    resource("every field", ALL_FIELDS, who="manager"),
    resource("twice", {}, who="manager", again=409),
    resource("outside its band", {"min_price": "130", "max_price": "140"}, 422, who="manager", by="python"),
    resource("a price below nought", {"base_price": "-1"}, 422, who="manager", by="python"),
    resource("no name", {"name": ""}, 422, who="manager", by="python"),
    resource("by a viewer", {}, 403, who="viewer"),
]
