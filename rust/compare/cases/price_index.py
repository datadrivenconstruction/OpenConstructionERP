"""Price index: series with their points, regional factors and the resource-index tables."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

ROOT = "/api/v1/price-index/"
SERIES, FACTORS = ROOT + "series/", ROOT + "location-factors/"
ONE = SERIES + "{series_full}/"
INDICES, NORMS = ROOT + "resource-index/indices/", ROOT + "resource-index/norms/"
SETTINGS = ROOT + "resource-index/boqs/{}/settings/"

TABLES = [
    "oe_boq_boq",
    "oe_price_index_point",
    "oe_price_index_series",
    "oe_price_index_location_factor",
    "oe_price_index_resource_index",
    "oe_price_index_overhead_norm",
]
AMOUNTS = (Decimal("1"), Decimal("0"), Decimal("0.000001"), Decimal("123456.789012"), Decimal("-2.5"))


async def seed(world: World) -> None:
    start = datetime(2026, 3, 1, 8, 0, 0, tzinfo=UTC)
    ticks = iter(range(1, 1000))

    async def add(table: str, **values: object) -> str:
        moment = start + timedelta(seconds=next(ticks), microseconds=7)
        return await world.add(table, created_at=moment, updated_at=moment, **values)

    for name, points in (("full", 5), ("bare", 0), ("Ärger", 2)):
        series = await add(
            "oe_price_index_series",
            name=f"{name} series",
            description="" if points else "Ünï",
            source_attribution="office",
            source_url="",
        )
        world.objects[f"series_{'full' if name == 'full' else 'bare' if name == 'bare' else 'other'}"] = series
        for i in reversed(range(points)):
            await add("oe_price_index_point", series_id=series, period=f"202{i}-Q1", factor=AMOUNTS[i])
    for i, code in enumerate(("DE", "AT", "CH", "zz", "")):
        await add("oe_price_index_location_factor", region_code=code, label=f"region {i} Ü", factor=AMOUNTS[i])
    for region in ("RU-MOW", "DE"):
        for quarter in ("2026-Q1", "2026-Q2"):
            for i, group in enumerate(("labour", "materials", "machines")):
                await add(
                    "oe_price_index_resource_index",
                    region_code=region,
                    quarter=quarter,
                    resource_group=group,
                    index_value=AMOUNTS[i + 1],
                    source="table",
                    is_sample=i == 0,
                )
    chosen = {
        "region_code": "RU-MOW",
        "quarter": "2026-Q2",
        "default_work_type": "10",
        "work_types": {"b": "02", "a": "Ü"},
        "resources_at_base_prices": True,
        "unknown": 1,
    }
    for name, project, metadata in (
        ("set", "shared", {"ru_resource_index": chosen, "other": 1}),
        ("unset", "shared", {}),
        ("odd", "shared", {"ru_resource_index": "none"}),
        ("part", "shared", {"ru_resource_index": {"region_code": "DE"}}),
        ("rough", "shared", {"ru_resource_index": {"region_code": " DE ", "quarter": "2026-q1"}}),
        ("foreign", "foreign", {}),
    ):
        world.objects[f"boq_{name}"] = await add(
            "oe_boq_boq",
            project_id=world.projects[project],
            name=name,
            description="",
            status="draft",
            metadata=json.dumps(metadata),
        )
    shares = (Decimal("12.5"), Decimal("0"), Decimal("0.0001"), Decimal("12345.6789"), Decimal("-2.5"))
    for i, code in enumerate(("10", "01", "02")):
        await add(
            "oe_price_index_overhead_norm",
            work_type_code=code,
            label=f"Arbeiten {i}",
            nr_pct=shares[i],
            sp_pct=shares[i + 2],
            source="",
            is_sample=i == 1,
        )


def paged(label: str, path: str, total: int) -> list[Case]:
    return [
        Case(label, path, check=lambda b: b["total"] == total),
        Case(f"{label}, one page", path + "?limit=2&offset=1", check=lambda b: len(b["items"]) == 2),
        Case(f"{label}, past the end", path + "?offset=999", check=lambda b: b["items"] == []),
        Case(f"{label}, limit too high", path + "?limit=1001", expect=422, by="python"),
        Case(f"{label}, limit zero", path + "?limit=0", expect=422, by="python"),
    ]


EMPTY = [Case("series, no rows", SERIES), Case("factors, no rows", FACTORS), Case("norms, no rows", NORMS)]

CASES = [
    Case("series", SERIES, check=lambda b: sorted(x["point_count"] for x in b) == [0, 2, 5]),
    Case("series, any role", SERIES, who="viewer"),
    Case("series, no token", SERIES, who=None, expect=401),
    Case("one series", ONE, check=lambda b: [p["factor"] for p in b["points"]][:2] == ["1.000000", "0.000000"]),
    Case("series without points", SERIES + "{series_bare}/", check=lambda b: b["points"] == []),
    Case("unknown series", SERIES + "{none}/", expect=404, by="python"),
    Case("no id", SERIES + "nothing/", expect=400, by="python"),
    Case("factors", FACTORS, check=lambda b: len(b) == 5),
    *paged("indices", INDICES, 12),
    *paged("norms", NORMS, 3),
    Case("indices of a region", INDICES + "?region_code=%20ru-mow%20", check=lambda b: b["total"] == 6),
    Case("indices of a quarter", INDICES + "?quarter=2026-q2", check=lambda b: b["total"] == 6),
    Case("indices of both", INDICES + "?region_code=DE&quarter=2026-Q1", check=lambda b: b["total"] == 3),
    Case("indices of empty filters", INDICES + "?region_code=&quarter=", check=lambda b: b["total"] == 12),
    Case("indices of no quarter", INDICES + "?quarter=2026-Q5", expect=422, by="python"),
    Case("indices, quarter too long", INDICES + "?quarter=2026-Q1x", expect=422, by="python"),
    Case("BOQ settings", SETTINGS.format("{boq_set}"), check=lambda b: b["work_types"] == {"b": "02", "a": "Ü"}),
    Case("BOQ settings, none", SETTINGS.format("{boq_unset}"), check=lambda b: b["region_code"] == ""),
    Case("BOQ settings, of another shape", SETTINGS.format("{boq_odd}")),
    Case("BOQ settings, a part", SETTINGS.format("{boq_part}"), check=lambda b: b["region_code"] == "DE"),
    Case("BOQ settings, stored untidy", SETTINGS.format("{boq_rough}"), by="python"),
    Case("BOQ settings, foreign project", SETTINGS.format("{boq_foreign}"), expect=404),
    Case("BOQ settings, unknown id", SETTINGS.format("{none}"), expect=404, by="python"),
]
