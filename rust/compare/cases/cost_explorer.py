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
