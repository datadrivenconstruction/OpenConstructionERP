"""How far the resources of the cost items are indexed."""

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
CASES = [Case("no index", STATUS, check=lambda body: body["indexed_edges"] == 0)]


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
