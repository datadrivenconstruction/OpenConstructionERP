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
    world.objects["stock_free"] = items[2]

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
    Case("locations", of("locations"), check=lambda body: len(body) == 3),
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

PLACE, THING = "oe_site_inventory_location", "oe_site_inventory_item"
MOVE = "oe_site_inventory_movement"
PLACES = ROOT + "{}/locations"
ONE_PLACE = ROOT + "{}/locations/{}"
ONE_THING = ROOT + "{}/items/{}"
FREE, FAR_PLACE, FREE_THING, FAR_THING = (f"51000000-0000-4000-8000-{n:012d}" for n in range(1, 5))
BODY = {"POST " + PLACES.format("{project_id}"): {"name": "Lager"}}
BASE = {
    "DELETE " + ONE_PLACE.format("{project_id}", "{location_id}"): ONE_PLACE.format("{shared}", "{location_id_shared}"),
    "DELETE " + ONE_THING.format("{project_id}", "{item_id}"): ONE_THING.format("{shared}", "{item_id_shared}"),
}

rows_first = seed


async def seed(world: World) -> None:  # noqa: F811
    await rows_first(world)
    for project, place, thing in (("own", FREE, FREE_THING), ("foreign", FAR_PLACE, FAR_THING)):
        owner = world.projects[project]
        await world.add(PLACE, id=place, project_id=owner, name="frei", is_active=True, metadata="{}")
        await world.add(
            THING, id=thing, project_id=owner, name="frei", unit="kg", currency="EUR", is_active=True, metadata="{}"
        )
    spare = await world.add(
        PLACE, project_id=world.projects["shared"], name="frei", is_active=True, created_at=at(3), metadata="{}"
    )
    await world.spread(PLACE, "location_id", spare)
    await world.spread(THING, "item_id", world.objects["stock_free"])


def make(name: str, body: dict, expect: int = 201, project: str = "shared", **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {PLACE}": 1} if expect == 201 else {})
    return Case(name, PLACES.format("{" + project + "}"), method="POST", body=body, expect=expect, **how)


def remove(name: str, path: str, table: str, expect: int = 204, who: str = "lead", **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {table}": 1} if expect == 204 else {})
    return Case(name, path, method="DELETE", who=who, expect=expect, **how)


FULL_PLACE = {
    "name": " Lager «Ü» ",
    "code": "",
    "latitude": "52.520007",
    "longitude": "-0.5",
    "address": " Am Hof ",
    "is_active": False,
    "metadata": {"z": " x ", "a": [1.5, None]},
}

CASES += [
    make("a location with every field", FULL_PLACE),
    make("a location by name", {"name": "n", "code": None, "latitude": None}),
    make("a long coordinate", {"name": "n", "latitude": "52.5200071234"}, by="python"),
    make("a coordinate that is none", {"name": "n", "latitude": "north"}, 422, by="python"),
    make("a blank name", {"name": "  "}, 422, by="python"),
    make("a location in a foreign project", {"name": "n"}, 404, project="foreign"),
    make("an outsider adds a location", {"name": "n"}, 404, who="stranger"),
    make("a location twice", {"name": "n"}, again=201, leaves={f"INSERT {PLACE}": 2}),
    remove("remove a free location", ONE_PLACE.format("{own}", FREE), PLACE),
    remove("remove a free item", ONE_THING.format("{own}", FREE_THING), THING),
    remove("remove a used location", ONE_PLACE.format("{shared}", "{stock_bay}"), PLACE, 409, "ann", by="python"),
    remove("remove a moved item", ONE_THING.format("{shared}", "{stock_item}"), THING, 409, "ann", by="python"),
    remove("a location of another project", ONE_PLACE.format("{own}", FAR_PLACE), PLACE, 404, by="python"),
    remove("an item of another project", ONE_THING.format("{own}", FAR_THING), THING, 404, by="python"),
    remove("an outsider removes a location", ONE_PLACE.format("{own}", FREE), PLACE, 404, "stranger"),
    remove("a location removed twice", ONE_PLACE.format("{own}", FREE), PLACE, again=404),
    remove("an item removed twice", ONE_THING.format("{own}", FREE_THING), THING, again=404),
]

# Writes: the record of a material.

STOCK = ROOT + "{shared}/items"
MOVED, FREE_STOCK = STOCK + "/{stock_item}", STOCK + "/{stock_free}"
BODY |= {
    "POST /api/v1/site-inventory/projects/{project_id}/items": {"name": "Kies"},
    "PATCH /api/v1/site-inventory/projects/{project_id}/items/{item_id}": {"name": "Kies"},
}
MADE = {"INSERT oe_site_inventory_item": 1}
KEPT = {"UPDATE oe_site_inventory_item": 1}


def stock(name: str, body: dict[str, Any], expect: int = 201, leaves: dict | None = None, **how: Any) -> Case:
    leaves = MADE if leaves is None else leaves
    return Case(name, STOCK, method="POST", body=body, expect=expect, leaves=leaves, **how)


def restock(name: str, body: dict[str, Any], path: str = FREE_STOCK, leaves: dict | None = None, **how: Any) -> Case:
    how = {"expect": 200, **how}
    return Case(name, path, method="PATCH", body=body, leaves=KEPT if leaves is None else leaves, **how)


CASES += [
    stock("a material by its name alone", {"name": " Kies Ü "}),
    stock(
        "a material with every field",
        {
            "name": "Kies",
            "sku": "K-1",
            "unit": "t",
            "default_location_id": "{stock_bay}",
            "standard_unit_cost": "12.50",
            "currency": "EUR",
            "reorder_point": "0.0001",
            "is_active": False,
            "metadata": {"b": 1, "a": "ü"},
        },
        check=lambda b: b["standard_unit_cost"] == "12.50",
    ),
    stock("a material at a place that is none", {"name": "x", "default_location_id": NOBODY}, 404, {}),
    stock("a material of an unknown bill position", {"name": "x", "boq_position_id": NOBODY}, 404, {}),
    stock("a material of an unknown requisition line", {"name": "x", "procurement_req_item_id": NOBODY}, 404, {}),
    stock("a material with more decimals than kept", {"name": "x", "standard_unit_cost": "1.00001"}, by="python"),
    stock("a material with a price below nothing", {"name": "x", "reorder_point": "-1"}, 422, {}, by="python"),
    stock("a material without a name", {}, 422, {}, by="python"),
    stock("a material by a stranger", {"name": "x"}, 404, {}, who="stranger"),
    restock("a material renamed", {"name": "Sand 0/2"}),
    restock("a price echoed as sent", {"standard_unit_cost": "3.5"}, check=lambda b: b["standard_unit_cost"] == "3.5"),
    restock("the price a material already has", {"standard_unit_cost": "12.5"}, MOVED, {}),
    restock("a price taken from a material", {"reorder_point": None, "default_location_id": None}, MOVED),
    restock("a material set to nothing", {}, leaves={}),
    restock("a moved material renamed", {"name": "Zement CEM II", "unit": "kg"}, MOVED),
    restock("the unit of a moved material", {"unit": "t"}, MOVED, {}, expect=409, by="python"),
    restock("the price of a moved material", {"standard_unit_cost": "13"}, MOVED, {}, expect=409, by="python"),
    restock("a material moved to no place", {"default_location_id": NOBODY}, leaves={}, expect=404),
    restock("an unknown material", {"name": "x"}, f"{STOCK}/{NOBODY}", {}, expect=404),
    restock("a material changed by a stranger", {"name": "x"}, leaves={}, who="stranger", expect=404),
    restock("a material changed twice", {"name": "y"}, again=200),
    restock("a material changed at once", {"name": "z"}, together=2),
]

LEDGER = ROOT + "{}/movements"
BODY |= {
    "POST /api/v1/site-inventory/projects/{project_id}/movements": {
        "item_id": "{item_id}",
        "movement_type": "INBOUND",
        "quantity": "1",
    },
}


def move(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    sent = {"item_id": "{stock_free}", "movement_type": "INBOUND", "quantity": "12.5", **body}
    how.setdefault("leaves", {f"INSERT {MOVE}": 1} if expect == 201 else {})
    return Case(name, LEDGER.format("{shared}"), method="POST", body=sent, expect=expect, **how)


CASES += [
    move("a receipt by its quantity alone", {}),
    move(
        "a priced receipt with every field",
        {
            "unit_cost": "3.25",
            "currency": " EUR ",
            "location_id": "{stock_bay}",
            "occurred_at": "2026-05-06T07:08:09+02:00",
            "note": " Lieferschein 7 ",
            "metadata": {"ü": [1]},
        },
    ),
    move("a removal with no history", {"movement_type": "CONSUMPTION"}),
    move("a transfer without a target", {"movement_type": "TRANSFER"}, 422, by="python"),
    move("a quantity of nothing", {"quantity": "0"}, 422, by="python"),
    move("a price in the currency of the material", {"unit_cost": "1"}, leaves={f"INSERT {MOVE}": 1}),
    move("a day to come", {"occurred_at": "2999-01-01T00:00:00Z"}, 422, by="python"),
    move("an unknown material moved", {"item_id": NOBODY}, 404),
    move("a material of another project", {"item_id": FAR_THING}, 404),
    move("a location of another project", {"location_id": FAR_PLACE}, 404),
    move("a movement by a stranger", {}, 404, who="stranger"),
    move("two receipts at once", {}, together=2, leaves={f"INSERT {MOVE}": 2}),
]
