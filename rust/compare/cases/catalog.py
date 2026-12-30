"""The resource catalogue: one resource and the cost items that use it."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

ROOT = "/api/v1/catalog/"
ONE, USED = ROOT + "{resource_full}", ROOT + "{resource_full}/used-by/"

TABLES = ["oe_catalog_resource", "oe_costs_item"]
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
]
