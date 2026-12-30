"""The resource catalogue: list, counts, one resource and the cost items that use it."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

ROOT = "/api/v1/catalog/"
REGIONS, STATS = ROOT + "regions/", ROOT + "stats/"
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


EMPTY = [
    Case("regions, no rows", REGIONS, check=lambda b: b == []),
    Case("list, no rows", ROOT, check=lambda b: b["total"] == 0),
    Case("counts, no rows", STATS, check=lambda b: b["total"] == 0),
]

CASES = [
    Case("list", ROOT, check=lambda b: b["total"] == 17),
    Case("list, a page", ROOT + "?limit=4&offset=3", check=lambda b: len(b["items"]) == 4),
    Case("list, past the end", ROOT + "?offset=999", check=lambda b: b["items"] == []),
    Case("list, a type", ROOT + "?resource_type=labor", check=lambda b: b["total"] == 5),
    Case("list, a category", ROOT + "?category=%C3%84rger", check=lambda b: b["total"] == 1),
    Case("list, a region and a unit", ROOT + "?region=DE_BERLIN&unit=h"),
    Case("list, empty filters", ROOT + "?resource_type=&category=&region=&unit=&q="),
    Case("list, unknown type", ROOT + "?resource_type=nope", check=lambda b: b["total"] == 0),
    Case("list, search text", ROOT + "?q=beton", by="python"),
    Case("list, price range", ROOT + "?min_price=1&max_price=100", by="python"),
    Case("list, limit too high", ROOT + "?limit=101", expect=422, by="python"),
    Case("list, offset below zero", ROOT + "?offset=-1", expect=422, by="python"),
    Case("list, no sign-in", ROOT, who=None, by="python"),
    Case("regions", REGIONS, check=lambda b: len(b) == 2),
    Case("counts", STATS, check=lambda b: b["total"] == 17),
    Case("counts, one region", STATS + "?region=RU_MOSCOW", check=lambda b: b["total"] == 6),
    Case("counts, unknown region", STATS + "?region=nope", check=lambda b: b["by_type"] == []),
    Case("one", ONE, check=lambda b: b["used_in_cost_items"] == 42),
    Case("one, a count of zero", ROOT + "{resource_4}", check=lambda b: b["used_in_cost_items"] == 0),
    Case("one, switched off", ROOT + "{resource_17}", check=lambda b: b["is_active"] is False),
    Case("one, unknown id", ROOT + "{none}", expect=404, by="python"),
    Case("used by", USED, check=lambda b: b["total"] == 5 and b["items"][0]["component"]["code"] == "ME_03"),
    Case("used by, a page", USED + "?limit=2&offset=4", check=lambda b: len(b["items"]) == 1),
    Case("used by nothing", ROOT + "{resource_4}/used-by/", check=lambda b: b["total"] == 0),
    Case("used by, unknown id", ROOT + "{none}/used-by/", expect=404, by="python"),
    Case("used by, limit too high", USED + "?limit=501", expect=422, by="python"),
]
