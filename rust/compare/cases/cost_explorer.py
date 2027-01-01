"""How far the resources of the cost items are indexed."""

import json
from typing import Any

from kit import Case, World

TABLES = ["oe_cost_item_resource", "oe_costs_item"]
CATALOGUE = "7d0b0000-0000-4000-8000-000000000001"
STATUS = "/api/v1/cost-explorer/status"


async def seed(world: World) -> None:
    """Without edges, so that the answer does not depend on the cost items of other modules."""


def with_item(region: str | None, *, indexed: bool):  # noqa: ANN201
    async def add(world: World) -> None:
        row: dict[str, Any] = {"code": f"X-{region}", "description": "x", "unit": "m2", "rate": "1", "currency": "EUR"}
        item = await world.add("oe_costs_item", **row, source="cwicr", region=region, is_active=True)
        if indexed:
            edge = {"cost_item_id": item, "rate_code": "X", "resource_code": "R", "region": region}
            await world.add("oe_cost_item_resource", **edge)

    return add


async def of_ben(world: World) -> None:
    await world.add("oe_costs_catalog", id=CATALOGUE, name="Ben", currency="EUR", created_by=world.people["ben"])
    row = {"code": "X-own", "description": "x", "unit": "m2", "rate": "1", "currency": "EUR", "source": "cwicr"}
    await world.add("oe_costs_item", **row, region="COMPARE_C", catalog_id=CATALOGUE, is_active=True)


async def clear(world: World) -> None:
    await world.db.execute("DELETE FROM oe_costs_catalog WHERE id = $1", CATALOGUE)
    for table in TABLES:
        await world.db.execute(f"DELETE FROM {table}")


def counts(edges: int, items: int):  # noqa: ANN201
    return lambda body: (body["indexed_edges"], body["cost_items"]) == (edges, items)


EMPTY = [
    Case("nothing on file", STATUS, check=counts(0, 0)),
    Case("items without an index", STATUS, before=with_item(None, indexed=False), check=counts(0, 1)),
    Case("an indexed region", STATUS, before=with_item("COMPARE_A", indexed=True), check=counts(1, 2)),
    Case("beside the catalogue of somebody else", STATUS, before=of_ben, check=counts(1, 2)),
    Case("with a catalogue of its own", STATUS, who="ben", by="python", check=lambda body: body["cost_items"] == 3),
    Case("a region without an index", STATUS, before=with_item("COMPARE_B", indexed=False), by="python"),
    Case("nothing on file again", STATUS, before=clear, check=counts(0, 0)),
]
#: The items of other modules are in the sum too, all of them without a region the index lacks.
CASES = [Case("beside other modules", STATUS, check=lambda body: body["unindexed_regions"] == [])]


PRICES = "/api/v1/cost-explorer/price-intelligence/"
RESOURCE = "W49-BETON"
BASE = {"/api/v1/cost-explorer/price-intelligence/{resource_code}": PRICES + "W49-NONE"}
MINE = "7d0b0000-0000-4000-8000-000000000049"
ITEM = "7d0b0000-0000-4000-8000-0000000049{:02}"


async def priced(world: World) -> None:
    await world.add("oe_costs_catalog", id=MINE, name="W49", currency="EUR", created_by=world.people["ben"])
    for at, (region, rate, own) in enumerate(
        (
            ("DE_BERLIN", "100.50", False),
            ("DE_BERLIN", "80", False),
            ("DE_BERLIN", "120.125", False),
            ("DE_BERLIN", "0", False),
            ("DE_BERLIN", "", False),
            ("USA_USD", "95.00", False),
            ("DE_BERLIN", "9999", True),
        )
    ):
        await world.add(
            "oe_costs_item",
            id=ITEM.format(at),
            code=f"W49-{at}",
            description=f"Wand {at} Ü",
            unit="m3",
            rate="1",
            currency="EUR",
            source="cwicr",
            region=region,
            is_active=True,
            catalog_id=MINE if own else None,
        )
        edge = {"cost_item_id": ITEM.format(at), "rate_code": f"W49-{at}", "resource_code": RESOURCE}
        await world.add("oe_cost_item_resource", region=region, quantity=f"{at}.5", unit_rate=rate, **edge)
    for region, price in (("DE_BERLIN", "99.00"), ("USA_USD", "101")):
        await world.fill(
            "oe_catalog_resource",
            resource_code=RESOURCE,
            name=f"Beton {region}",
            resource_type="material",
            category="Concrete",
            unit="m3",
            base_price=price,
            min_price="1",
            max_price="200",
            currency="EUR",
            source="cwicr",
            region=region,
            specifications="{}",
        )


async def unpriced(world: World) -> None:
    await world.db.execute("DELETE FROM oe_cost_item_resource WHERE resource_code = $1", RESOURCE)
    await world.db.execute("DELETE FROM oe_costs_item WHERE code LIKE 'W49-%'")
    await world.db.execute("DELETE FROM oe_costs_catalog WHERE id = $1", MINE)
    await world.db.execute("DELETE FROM oe_catalog_resource WHERE resource_code = $1", RESOURCE)


def spread(count: int, usage: int):  # noqa: ANN201
    return lambda body: (body["stats"]["count"], body["usage_count"]) == (count, usage)


CASES += [
    Case("a resource nobody uses", PRICES + "W49-NONE", check=spread(0, 0)),
    Case("prices of a resource", PRICES + RESOURCE, before=priced, check=spread(3, 6)),
    Case("prices with the own catalogue of another", PRICES + RESOURCE, who="ben", check=spread(4, 7)),
    Case("prices, an administrator", PRICES + RESOURCE, who="admin", check=spread(4, 7)),
    Case("prices of one region", PRICES + RESOURCE + "?region=USA_USD", check=spread(1, 1)),
    Case("prices of a region without any", PRICES + RESOURCE + "?region=FR_PARIS", check=spread(0, 0)),
    Case("prices, a role without the permission", PRICES + RESOURCE, who="nobody", expect=403),
    Case("prices, taken away", PRICES + RESOURCE, before=unpriced, check=spread(0, 0)),
]


USES = "/api/v1/cost-explorer/by-resources"
COMPARE = "/api/v1/cost-explorer/compare"
SUBSTITUTE = "/api/v1/cost-explorer/substitute"
WORK = "7d0b0000-0000-4000-8000-0000000050{:02}"


async def works(world: World) -> None:
    """Two resources in works of two regions, one of them in somebody else's catalogue. Those of an earlier case go first."""
    await world.db.execute("DELETE FROM oe_cost_item_resource WHERE rate_code LIKE 'W50-%'")
    await world.db.execute("DELETE FROM oe_costs_item WHERE code LIKE 'W50-%'")
    await world.db.execute("DELETE FROM oe_costs_catalog WHERE id = $1", WORK.format(99))
    await world.db.execute("DELETE FROM oe_catalog_resource WHERE resource_code = 'W50-NEW'")
    await world.add("oe_costs_catalog", id=WORK.format(99), name="W50", currency="EUR", created_by=world.people["ben"])
    for at, (code, region, rate, cement, steel) in enumerate(
        (
            ("W50-A", "DE_BERLIN", "200", "40.5", "20"),
            ("W50-A", "USA_USD", "180.00", "60", None),
            ("W50-A", None, "0", "1", None),
            # Only works without a region can share a code.
            ("W50-B", None, "100", "25", None),
            ("W50-B", None, "100", "25", None),
            ("W50-C", "DE_BERLIN", "50", "49", None),
        )
    ):
        lines = [
            {"code": "W50-CEM", "name": "Zement", "unit": "t", "quantity": 0.25, "unit_rate": "162", "cost": cement},
            "not a line",
            {"code": "", "quantity": 1},
        ]
        if steel:
            lines.append({"code": "W50-ST", "name": "Stahl", "unit": "kg", "quantity": "12.50", "unit_rate": 1.6})
        await world.add(
            "oe_costs_item",
            id=WORK.format(at),
            code=code,
            description=f"Wand {at} Ü",
            unit="m3",
            rate=rate,
            currency="" if at == 1 else "EUR",
            source="cwicr",
            region=region,
            is_active=True,
            classification=json.dumps({"din276": "331", "a": 1.5}),
            components=json.dumps(lines),
            catalog_id=WORK.format(99) if code == "W50-C" else None,
        )
        for resource, cost in (("W50-CEM", cement), ("W50-ST", steel)):
            if cost:
                await world.add(
                    "oe_cost_item_resource",
                    cost_item_id=WORK.format(at),
                    rate_code=code,
                    resource_code=resource,
                    resource_name=resource.title(),
                    region=region,
                    quantity="0.25",
                    unit_rate="162",
                    cost=cost,
                )
    for region, price, unit in (("DE_BERLIN", "175.50", "t"), ("USA_USD", "150", "kg")):
        await world.fill(
            "oe_catalog_resource",
            id=WORK.format(60 if unit == "t" else 61),
            resource_code="W50-NEW",
            name=f"Zement neu {region}",
            resource_type="material",
            category="Cement",
            unit=unit,
            base_price=price,
            min_price="1",
            max_price="200",
            currency="EUR",
            source="cwicr",
            region=region,
            specifications="{}",
        )


def ask(name: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", {})
    if path == SUBSTITUTE:
        how.setdefault("before", works)
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def uses(*codes: str, **more: Any) -> dict[str, Any]:
    return {"resources": [{"code": code} for code in codes], **more}


def at(number: int, **more: Any) -> dict[str, Any]:
    return {"cost_item_id": WORK.format(number), "resource_code": "W50-CEM", **more}


def answers(count: int):  # noqa: ANN201
    return lambda body: body["result_count"] == count


def rate(new: str):  # noqa: ANN201
    return lambda body: body["new_rate"] == new


CASES += [
    ask(
        "works that use two resources",
        USES,
        uses("W50-CEM", " W50-ST "),
        before=works,
        unordered=True,
        check=answers(5),
    ),
    ask("works of one region", USES, uses("W50-CEM", region="USA_USD"), check=answers(1)),
    ask("works of a source without any", USES, uses("W50-CEM", sources=["none"]), check=answers(0)),
    ask("works of a resource nobody uses", USES, uses("W50-NONE", region="x", sources=["cwicr"]), check=answers(0)),
    ask("works, only blank codes", USES, uses("  "), check=answers(0)),
    ask("works, one only", USES, uses("W50-ST", limit=1), check=answers(1)),
    ask("works with the own catalogue of another", USES, uses("W50-CEM"), who="ben", unordered=True, check=answers(6)),
    ask("works without a resource", USES, {"resources": []}, 422, by="python"),
    ask("works, a role without the permission", USES, uses("W50-CEM"), 403, who="nobody"),
    ask("one code across regions", COMPARE, {"code": "W50-A"}, check=lambda body: body["region_count"] == 3),
    ask("the code of a work", COMPARE, {"cost_item_id": WORK.format(0)}, check=lambda body: body["code"] == "W50-A"),
    ask(
        "a code twice in one region",
        COMPARE,
        {"code": "W50-B"},
        unordered=True,
        check=lambda body: len(body["rows"]) == 2,
    ),
    ask("an unknown code", COMPARE, {"code": "W50-NONE"}, check=lambda body: body["rows"] == []),
    ask("an unknown work", COMPARE, {"cost_item_id": WORK.format(77)}, check=lambda body: body["code"] == ""),
    ask("a code of another's catalogue", COMPARE, {"code": "W50-C"}, check=lambda body: body["rows"] == []),
    ask("neither code nor work", COMPARE, {}, 422, by="python"),
    ask("a price given", SUBSTITUTE, at(0, new_unit_rate="170.5"), check=rate("202.125")),
    ask("a price that empties the rate", SUBSTITUTE, at(3, new_unit_rate="0"), check=rate("59.50")),
    ask("a price of the catalogue", SUBSTITUTE, at(0, substitute_resource_code="W50-NEW"), check=rate("203.3750")),
    ask("a price of the same currency elsewhere", SUBSTITUTE, at(2, substitute_resource_code="W50-NEW")),
    ask("a resource without a price", SUBSTITUTE, at(0, substitute_resource_code="W50-NONE"), 404, by="python"),
    ask("a resource the work has not", SUBSTITUTE, at(0, resource_code="W50-X", new_unit_rate="1"), 404, by="python"),
    ask("a work of another's catalogue", SUBSTITUTE, at(5, new_unit_rate="1"), 404, by="python"),
    ask("no replacement", SUBSTITUTE, at(0), 422, by="python"),
    ask("a price that is no number", SUBSTITUTE, at(0, new_unit_rate="abc"), 422, by="python"),
]
