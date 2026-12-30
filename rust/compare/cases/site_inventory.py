"""The stock of a project: the order of its records, quantities and prices with their digits."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_site_inventory_movement",
    "oe_site_inventory_item",
    "oe_site_inventory_location",
]
ROOT = "/api/v1/site-inventory/projects/"
NOBODY = "00000000-0000-4000-8000-000000000000"


def at(day: int) -> datetime:
    return datetime(2026, 5, day, 8, 0, 0, 120 if day % 2 else 0, tzinfo=UTC)


async def seed(world: World) -> None:
    project = world.projects["shared"]
    yard = await world.add(
        "oe_site_inventory_location",
        project_id=project,
        name="Lager Süd",
        code="S1",
        latitude=Decimal("52.520007"),
        longitude=Decimal("-0.000001"),
        address="Am Hof 2",
        is_active=True,
        created_at=at(1),
        metadata="{}",
    )
    bay = await world.add(
        "oe_site_inventory_location",
        project_id=project,
        name="Container",
        is_active=False,
        created_at=at(2),
        metadata="{}",
    )
    items = []
    for day, name, price in ((3, "Zement", "12.5"), (4, "Stahl", "0"), (5, "Sand", None)):
        items.append(
            await world.add(
                "oe_site_inventory_item",
                project_id=project,
                name=name,
                sku=f"SKU-{day}" if price else None,
                unit="kg",
                default_location_id=yard if price else None,
                standard_unit_cost=None if price is None else Decimal(price),
                currency="EUR",
                reorder_point=Decimal("100.25") if price else None,
                is_active=True,
                created_at=at(day),
                metadata="{}",
            )
        )
    moves = (
        (6, items[0], "receipt", "250", "12.5", yard, None),
        (7, items[0], "transfer", "10.0001", "12.5", yard, bay),
        (8, items[1], "waste", "-3", "0", bay, None),
        (9, items[1], "receipt", "99999999.9999", "1234.5678", None, None),
    )
    for day, item, kind, quantity, cost, source, target in moves:
        await world.add(
            "oe_site_inventory_movement",
            project_id=project,
            item_id=item,
            movement_type=kind,
            quantity=Decimal(quantity),
            unit_cost=Decimal(cost),
            currency="EUR",
            location_id=source,
            to_location_id=target,
            occurred_at=at(day),
            actor_id=world.people["ann"] if day % 2 else None,
            note="Zeile\nzwei" if day == 7 else None,
            created_at=at(day),
            metadata="{}",
        )
    world.objects["stock_item"] = items[0]
    world.objects["stock_bay"] = bay

    # A ledger of the real kinds of movement, in a project of its own.
    mine = world.projects["mine"]

    async def add(table: str, **values: Any) -> str:
        return await world.add(table, project_id=mine, metadata="{}", **values)

    store = await add("oe_site_inventory_location", name="Halle", is_active=True, created_at=at(1))
    crane = await add("oe_site_inventory_location", name="Kran", is_active=True, created_at=at(2))
    rebar, gravel = [
        await add("oe_site_inventory_item", name=name, unit="t", currency="EUR", is_active=True, created_at=at(day))
        for day, name in ((3, "Betonstahl"), (4, "Kies"))
    ]
    ledger = (
        (5, rebar, "INBOUND", "100", store, None),
        (6, rebar, "TRANSFER", "40.5", store, crane),
        (7, rebar, "CONSUMPTION", "30", crane, None),
        (9, rebar, "WASTE", "0.3333", store, None),
        (11, gravel, "INBOUND", "7", None, None),
    )
    for day, item, kind, quantity, source, target in ledger:
        await add(
            "oe_site_inventory_movement",
            item_id=item,
            movement_type=kind,
            quantity=Decimal(quantity),
            unit_cost=Decimal("3"),
            currency="EUR",
            location_id=source,
            to_location_id=target,
            occurred_at=at(day),
            created_at=at(day),
        )
    world.objects["stock_crane"] = crane


def of(tail: str) -> str:
    return ROOT + "{shared}/" + tail


EMPTY = [Case("no items yet", ROOT + "{shared}/items", check=lambda body: body == [])]
CASES = [
    Case("items", of("items"), check=lambda body: len(body) == 3),
    Case("locations", of("locations"), check=lambda body: len(body) == 2),
    Case("movements", of("movements"), check=lambda body: len(body) == 4),
    Case("movements of an item", of("movements?item_id={stock_item}"), check=lambda body: len(body) == 2),
    Case("movements of a place", of("movements?location_id={stock_bay}"), check=lambda body: len(body) == 2),
    Case("movements of a kind", of("movements?movement_type=receipt&limit=1"), check=lambda body: len(body) == 1),
    Case("movements of an unknown kind", of("movements?movement_type=none"), check=lambda body: body == []),
    Case("movements of a bad item", of("movements?item_id=x"), expect=422, by="python"),
    Case("too many movements", of("movements?limit=5001"), expect=422, by="python"),
    Case("stock on hand", ROOT + "{mine}/stock-on-hand", check=lambda body: body["item_count"] == 2),
    Case(
        "stock at the crane",
        ROOT + "{mine}/stock-on-hand?location_id={stock_crane}",
        check=lambda body: body["rows"][0]["on_hand"] == "10.5000",
    ),
    Case("stock, lower-case kinds", of("stock-on-hand"), check=lambda body: body["item_count"] == 2),
    Case(
        "stock at an unknown place",
        of("stock-on-hand?location_id=5f0c6c1e-93d6-4b8e-9d55-0a4a7c1b2d3e"),
        expect=404,
        by="python",
    ),
    Case("stock at a place of another project", of("stock-on-hand?location_id={stock_crane}"), expect=404, by="python"),
    Case("stock of a foreign project", ROOT + "{foreign}/stock-on-hand", who="stranger", expect=404),
    Case("stock, a role without the permission", of("stock-on-hand"), who="nobody", expect=403),
    Case("stock, no sign-in", of("stock-on-hand"), who=None, expect=401),
    Case("waste", ROOT + "{mine}/reports/waste", check=lambda body: body["waste_ratio"] == "0.011110"),
    Case("waste, with an opening stock", ROOT + "{mine}/reports/waste?opening_stock=12.5&period_days=30"),
    Case("waste, nothing held and no period", ROOT + "{mine}/reports/waste?opening_stock=-1000&period_days=0"),
    Case(
        "waste, numbers with an exponent", ROOT + "{mine}/reports/waste?opening_stock=1e-7&period_days=1E3", by="python"
    ),
    Case("waste, not a number", ROOT + "{mine}/reports/waste?opening_stock=x", expect=422, by="python"),
    Case("waste of no movements", ROOT + "{own}/reports/waste", who="lead"),
    Case("waste of the shared project", of("reports/waste")),
    Case("waste of a foreign project", ROOT + "{foreign}/reports/waste", who="stranger", expect=404),
]
