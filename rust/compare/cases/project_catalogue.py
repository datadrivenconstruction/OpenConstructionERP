"""The rates of a project, their sources and the bill lines they can price."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = ["oe_project_catalogue_item", "oe_catalog_resource"]
ROOT = "/api/v1/project-catalogue/"
ITEMS = ROOT + "projects/{shared}/items"
SOURCES = ROOT + "projects/{shared}/sources"
ID = "7d0a0000-0000-4000-8000-0000000000{:02}"
SAME, CHANGED, OVER, GONE, MANUAL, OWN, FOREIGN = (ID.format(i) for i in range(1, 8))
COST, IDLE, STEEL, SAND, CATALOGUE, BILL, OTHER_BILL = (ID.format(i) for i in range(11, 18))
UNKNOWN = ID.format(99)
POSITIONS = ROOT + "items/{}/positions"
OWN_ITEMS = ROOT + "projects/{own}/items"
BASE = {POSITIONS.format("{item_id}"): POSITIONS.format(SAME)}
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)

_MANY = """
    INSERT INTO oe_project_catalogue_item (id, created_at, updated_at, project_id, code, description, unit, rate, currency,
                                           source_type)
    SELECT gen_random_uuid()::text, $1, $1, $2, 'M-' || lpad(i::text, 5, '0'), 'Mauerwerk ' || i, 'm2', i * 1.2345, 'EUR',
           'manual'
      FROM generate_series(1, $3::int) AS i"""


async def seed(world: World) -> None:
    async def item(at: int, row: str, code: str, rate: str, project: str = "shared", **values: Any) -> None:
        plain = {"description": f"item {at}", "unit": "m2", "currency": "EUR", "source_type": "manual"}
        moment = START + timedelta(minutes=at)
        owner = world.projects[project]
        row_values = {
            **plain,
            "id": row,
            "project_id": owner,
            "code": code,
            "rate": Decimal(rate),
            "created_at": moment,
        }
        await world.add("oe_project_catalogue_item", **{**row_values, **values})

    async def resource(row: str, code: str, name: str, price: str, **values: Any) -> None:
        kind = {"resource_type": "material", "category": "x", "unit": "kg", "min_price": "0", "max_price": "0"}
        more = {"currency": "EUR", "usage_count": 0, "source": "manual", "is_active": True}
        cells = {"resource_code": code, "name": name, "base_price": price}
        await world.add("oe_catalog_resource", id=row, **{**kind, **more, **cells, **values})

    def copied(source: str, rate: str | None, kind: str = "catalog_resource") -> dict[str, Any]:
        taken = {"source_rate": rate and Decimal(rate), "source_currency": "EUR", "source_synced_at": START}
        return {"source_type": kind, "source_id": source, "source_label": "Quelle", "source_code": "Q", **taken}

    await resource(STEEL, "PCX-1", "Stahl Süd", "12.5", region="DE_BERLIN")
    await resource(SAND, "PCX-2", "Sand 100%", "n/a", source="", unit="t")
    await resource(IDLE, "PCX-3", "Kies", "3", is_active=False)
    await item(1, SAME, "B-1", "12.5", note="Übernommen", **copied(STEEL, "12.5"))
    await item(2, CHANGED, "B-2", "7.1230", **copied(SAND, "7.123"))
    await item(3, GONE, "B-3", "1", **copied(IDLE, None))
    await item(4, MANUAL, "A-9", "0", description="Большой Кран", unit="h")
    await item(5, OWN, "C-1", "10", "own", unit=" M2 ")
    await item(6, OVER, "C-2", "11", "own", **copied(STEEL, "8"))
    await item(7, FOREIGN, "C-1", "10", "foreign")
    await world.db.execute(_MANY, START, world.projects["mine"], min(world.scale, 2000))

    await world.db.execute("DELETE FROM oe_boq_boq WHERE id = ANY($1)", [BILL, OTHER_BILL])
    for row, name in ((BILL, "PCX Bill B"), (OTHER_BILL, "PCX Bill A")):
        plain = {"description": "", "status": "draft"}
        await world.add("oe_boq_boq", id=row, project_id=world.projects["own"], name=name, **plain)
    for order, (bill, ordinal, unit, rate, link) in enumerate(
        (
            (BILL, "PCX.1", "m2", "10.00", OWN),
            (BILL, "PCX.2", "M2", "9", OWN),
            (BILL, "PCX.3", "kg", "", OVER),
            (BILL, "PCX.4", " ", "1", None),
            (OTHER_BILL, "PCX.5", "m2", "", ""),
        )
    ):
        price = {"quantity": "" if order == 0 else "2.5", "unit_rate": rate, "total": "0", "sort_order": order}
        rest = {"source": "manual", "validation_status": "pending", "description": f"PCX Wände {order}"}
        metadata = json.dumps({"project_catalogue_item_id": link} if link is not None else {})
        await world.add("oe_boq_position", boq_id=bill, ordinal=ordinal, unit=unit, metadata=metadata, **price, **rest)


async def cost_items(world: World) -> None:
    """Late, because the module of the cost items counts what is on file."""
    await world.db.execute("DELETE FROM oe_costs_item WHERE code LIKE 'PCX-%'")
    await world.db.execute("DELETE FROM oe_costs_catalog WHERE id = $1", CATALOGUE)
    await world.add(
        "oe_costs_catalog", id=CATALOGUE, name="Katalog Süd", currency="EUR", created_by=world.people["ann"]
    )
    for row, code, catalogue, region in ((COST, "PCX-7", CATALOGUE, None), (OVER, "PCX-8", None, "COMPARE_PC")):
        cells = {"description": "Mauerwerk", "unit": "m2", "rate": "45.678", "currency": "EUR", "source": "cwicr"}
        await world.add(
            "oe_costs_item", id=row, code=code, catalog_id=catalogue, region=region, is_active=True, **cells
        )


async def taken(world: World) -> None:
    source = {"source_type": "cost_item", "source_id": COST, "source_rate": Decimal("45.678")}
    cells = {"code": "B-5", "description": "Mauerwerk", "rate": Decimal(50), "project_id": world.projects["shared"],
             "unit": "m2", "currency": "EUR"}  # fmt: skip
    await world.add("oe_project_catalogue_item", **source, **cells)


def codes(*wanted: str):  # noqa: ANN201
    return lambda body: [row["code"] for row in body["items"]] == list(wanted) and body["total"] == len(wanted)


def ordinals(*wanted: str):  # noqa: ANN201
    return lambda body: [row["ordinal"] for row in body["items"]] == list(wanted) and body["total"] == len(wanted)


OF_OWN = POSITIONS.format(OWN) + "?q=pcx"
EMPTY = [
    Case("no rates", ITEMS, check=lambda body: body["items"] == [] and body["summary"]["total"] == 0),
    Case("no resources", SOURCES + "?source_type=catalog_resource", check=lambda body: body["total"] == 0),
]
CASES = [
    Case(
        "the rates by code",
        ITEMS,
        check=lambda body: (
            [row["status"] for row in body["items"]] == ["manual", "in_sync", "source_changed", "source_missing"]
            and body["items"][2]["rate"] == "7.123"
            and body["items"][2]["current_source_rate"] == "0.00"
        ),
    ),
    Case(
        "rates and the lines that use them",
        OWN_ITEMS,
        who="lead",
        check=lambda body: (
            [row["linked_positions"] for row in body["items"]] == [2, 1]
            and [row["stale_positions"] for row in body["items"]] == [1, 1]
            and body["items"][1]["deviation_percent"] == "37.5"
        ),
    ),
    Case("rates of one state", ITEMS + "?status=manual", check=codes("A-9")),
    Case("rates of an empty state", ITEMS + "?status=&limit=1&offset=1", check=lambda body: body["total"] == 4),
    Case("rates of an unknown state", ITEMS + "?status=nothing", expect=422, by="python"),
    Case("search in capitals", ITEMS + "?q=%20%D0%BA%D0%A0%D0%90%D0%9D%20", check=codes("A-9")),
    Case("search by code", ITEMS + "?q=b-", check=codes("B-1", "B-2", "B-3")),
    Case("search with a sharp s", ITEMS + "?q=stra%C3%9Fe", by="python"),
    Case("a page that is too long", ITEMS + "?limit=501", expect=422, by="python"),
    Case(
        "resources",
        SOURCES + "?source_type=catalog_resource&q=pcx",
        check=lambda body: (
            [(row["label"], row["rate"], row["already_added"]) for row in body["items"]]
            == [("manual DE_BERLIN", "12.50", True), ("", "0.00", True)]
        ),
    ),
    Case("resources of a region", SOURCES + "?source_type=catalog_resource&q=S&region=DE_BERLIN", check=codes("PCX-1")),
    Case("a percent sign", SOURCES + "?source_type=catalog_resource&q=100%25", check=codes("PCX-2")),
    Case(
        "cost items",
        SOURCES + "?q=pcx",
        before=cost_items,
        check=lambda body: (
            [(row["label"], row["rate"]) for row in body["items"]]
            == [("Katalog Süd", "45.678"), ("cwicr COMPARE_PC", "45.678")]
        ),
    ),
    Case("cost items without the catalogue of somebody else", SOURCES + "?q=PCX", who="ben", check=codes("PCX-8")),
    Case("cost items of an administrator", SOURCES + "?q=PCX", who="admin", check=codes("PCX-7", "PCX-8")),
    Case("cost items of a region", SOURCES + "?region=COMPARE_PC", check=codes("PCX-8")),
    Case("a page of cost items", SOURCES + "?q=PCX&limit=1&offset=1", check=lambda body: body["total"] == 2),
    Case("a rate of its own beside a cost item", ITEMS + "?status=overridden", before=taken, check=codes("B-5")),
    Case(
        "a rate from the catalogue of somebody else",
        ITEMS + "?q=B-5&status=source_missing",
        who="ben",
        check=codes("B-5"),
    ),
    Case("a cost item that is taken", SOURCES + "?q=PCX-7", check=lambda body: body["items"][0]["already_added"]),
    Case("sources of another kind", SOURCES + "?source_type=other", expect=422, by="python"),
    Case("a page of sources that is too long", SOURCES + "?limit=101", expect=422, by="python"),
    Case("lines of the same unit", OF_OWN, who="lead", check=ordinals("PCX.5", "PCX.1", "PCX.2")),
    Case(
        "lines of every unit",
        OF_OWN + "&same_unit=false",
        who="lead",
        check=ordinals("PCX.5", "PCX.1", "PCX.2", "PCX.3"),
    ),
    Case("lines by text", POSITIONS.format(OWN) + "?q=W%C3%84NDE%201", who="lead", check=ordinals("PCX.2")),
    Case("lines, a page", OF_OWN + "&limit=1&offset=1", who="lead", check=lambda body: len(body["items"]) == 1),
    Case("lines for a rate of the project", POSITIONS.format(SAME)),
    Case("lines for a foreign rate", POSITIONS.format(FOREIGN), who="stranger", expect=404, by="python"),
    Case("lines for an unknown rate", POSITIONS.format(UNKNOWN), expect=404, by="python"),
]
LARGE = [ITEMS.replace("shared", "mine") + "?limit=500"]

ONE_ITEM = ROOT + "items/{}"
BASE["DELETE " + ONE_ITEM.format("{item_id}")] = ONE_ITEM.format(SAME)
BASE["PATCH " + ONE_ITEM.format("{item_id}")] = ONE_ITEM.format(SAME)


def remove(name: str, item: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {"DELETE oe_project_catalogue_item": 1} if expect == 204 else {})
    return Case(name, ONE_ITEM.format(item), method="DELETE", expect=expect, **how)


CASES += [
    remove("remove a rate", SAME),
    remove("remove an own rate", OWN, who="lead"),
    remove("a rate of a foreign project", FOREIGN, 404),
    remove("an outsider removes a rate", SAME, 404, who="stranger"),
    remove("remove an unknown rate", UNKNOWN, 404, by="python"),
    remove("a rate removed twice", SAME, again=404),
]


def _write(name: str, path: str, body: dict, method: str = "POST", expect: int = 200, **how: Any) -> Case:
    return Case(name, path, method=method, body=body, expect=expect, **how)


NEW = {"code": " W-1 ", "description": "Writer rate", "unit": "m2", "rate": "4.5", "currency": "eur"}
SYNC = ITEMS + "/sync"
ADDED = {"INSERT oe_project_catalogue_item": 1}
CASES += [
    _write("a typed rate", ITEMS, NEW, expect=201, leaves={"INSERT oe_project_catalogue_item": 1}),
    _write("a typed rate that is too fine", ITEMS, {**NEW, "rate": "1.23456"}, expect=201, by="python", leaves=ADDED),
    _write("a typed rate of a stranger", ITEMS, NEW, expect=404, who="stranger"),
    _write("sources are taken", SYNC, {"action": "take_source"}, check=lambda body: body["updated"] >= 1),
    _write("rates are kept", SYNC, {"action": "keep_local", "item_ids": [CHANGED, GONE, UNKNOWN]}),
    _write("nothing to decide", SYNC, {"action": "keep_local", "item_ids": []}),
    _write("an unknown decision", SYNC, {"action": "drop"}, expect=422, by="python"),
    _write("a rate is renamed", ONE_ITEM.format(SAME), {"note": "checked"}, "PATCH"),
    _write("a rate of nobody", ONE_ITEM.format(UNKNOWN), {"note": "x"}, "PATCH", expect=404, by="python"),
]
CASES += [
    _write("a rate typed into a clean project", OWN_ITEMS, NEW, expect=201, who="lead", leaves=ADDED),
    _write("a note on a rate that prices nothing", ONE_ITEM.format(FOREIGN), {"note": " checked "}, "PATCH", who="ben"),
    _write("a new price", ONE_ITEM.format(FOREIGN), {"rate": "12.3456", "currency": " eur "}, "PATCH", who="ben"),
]


async def leave(world: World) -> None:
    await world.db.execute("UPDATE oe_project_catalogue_item SET unit = 'h' WHERE id = $1", MANUAL)


async def without_a_unit(world: World) -> None:
    await world.db.execute("UPDATE oe_project_catalogue_item SET unit = '' WHERE id = $1", MANUAL)


CASES += [
    _write(
        "a rate beside one without a unit", ITEMS, NEW, expect=201, before=without_a_unit, by="python", leaves=ADDED
    ),
]
MOMENTS = {OWN_ITEMS: ("created_at", "updated_at"), ONE_ITEM.format(FOREIGN): ("updated_at",)}

CHECKS = ROOT + "projects/{}/validate"
_rated = seed


async def seed(world: World) -> None:  # noqa: F811
    """Also, in the project mine, a rate for every rule to find."""
    await _rated(world)
    plain = {"description": "x", "unit": "m2", "currency": "EUR", "source_type": "manual"}
    source = {"source_type": "catalog_resource", "source_id": STEEL, "source_label": "", "source_code": "Q"}
    for at, (code, rate, more) in enumerate(
        (
            ("A-1", "-4.5", {}),
            ("A-2", "2000000000000", {"unit": " "}),
            ("A-3", "10", {"currency": ""}),
            ("A-3", "10", {"currency": "chf"}),
            ("a-3 ", "0", {"currency": ""}),
            (" ", "3", {"unit": ""}),
            ("A-4", "50", {**source, "source_rate": Decimal("12.5"), "source_currency": "EUR"}),
            ("A-5", "4.00", {**source, "source_id": SAND, "source_rate": Decimal("8.10"), "source_currency": "EUR"}),
        )
    ):
        row = {"id": ID.format(20 + at), "project_id": world.projects["mine"], "code": code, "rate": Decimal(rate)}
        await world.add("oe_project_catalogue_item", **{**plain, **row, **more})


def judged(status: str, *rules: str) -> Any:
    def check(body: dict) -> bool:
        return body["status"] == status and {one["rule_id"].split(".")[1] for one in body["findings"]} >= set(rules)

    return check


def _judge(name: str, project: str, **how: Any) -> Case:
    return Case(name, CHECKS.format(project), method="POST", leaves={}, **how)


EVERY_RULE = (
    "rate_in_range",
    "unit_present",
    "currency_stated",
    "duplicate_code",
    "override_plausible",
    "source_current",
)
CASES += [
    _judge("rules", "{shared}", check=judged("errors", "unit_present", "source_current")),
    _judge("rules, all of them", "{mine}", check=judged("errors", *EVERY_RULE)),
    _judge("rules, all of them, German", "{mine}", headers={"Accept-Language": "de"}),
    _judge("rules that only tell", "{own}", who="lead", check=judged("info", "source_current")),
    _judge("rules, a viewer", "{shared}", who="viewer"),
    _judge("rules of a foreign project", "{foreign}", who="stranger", expect=404),
    _judge("rules, a role that is none", "{shared}", who="nobody", expect=403),
]
