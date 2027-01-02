"""Price index: series with their points, regional factors and the resource-index tables."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import UNKNOWN, Case, World

ROOT = "/api/v1/price-index/"
SERIES, FACTORS = ROOT + "series/", ROOT + "location-factors/"
ONE = SERIES + "{series_full}/"
INDICES, NORMS = ROOT + "resource-index/indices/", ROOT + "resource-index/norms/"
SETTINGS = ROOT + "resource-index/boqs/{}/settings/"
COMPUTE, COMPUTE_BOQ = ROOT + "resource-index/compute/", ROOT + "resource-index/boqs/{}/compute/"

TABLES = [
    "oe_boq_boq",
    "oe_price_index_point",
    "oe_price_index_series",
    "oe_price_index_location_factor",
    "oe_price_index_resource_index",
    "oe_price_index_overhead_norm",
]
#: The notes on the seeded samples, which go when a person writes on the row.
INDEX_NOTE = (
    "SAMPLE for demonstration only, not an official value. Replace it with the "
    "value from the Minstroy quarterly letter for your region and quarter."
)
NORM_NOTE = (
    "SAMPLE for demonstration only, not an official value. Replace it with the "
    "percentages Minstroy orders 812/pr (NR) and 774/pr (SP) give for this type of work."
)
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
            point = await add("oe_price_index_point", series_id=series, period=f"202{i}-Q1", factor=AMOUNTS[i])
            world.objects[f"point_{'full' if name == 'full' else 'other'}"] = point
    # Months, for the rules: November 2026 to change, December without a value.
    months = await add(
        "oe_price_index_series", name="Monate", description="", source_attribution="office", source_url=""
    )
    world.objects["series_months"] = months
    for period, value in (("2027-01", "120"), ("2026-11", "119"), ("2026-10", "118.2")):
        point = await add("oe_price_index_point", series_id=months, period=period, factor=Decimal(value))
        world.objects[f"point_{period[5:]}"] = point
    for i, code in enumerate(("DE", "AT", "CH", "zz", "")):
        factor = await add("oe_price_index_location_factor", region_code=code, label=f"region {i} Ü", factor=AMOUNTS[i])
        world.objects[f"factor_{code.lower() or 'blank'}"] = factor
    for region in ("RU-MOW", "DE"):
        for quarter in ("2026-Q1", "2026-Q2"):
            for i, group in enumerate(("labour", "materials", "machines")):
                world.objects["index_sample" if i == 0 else "index_plain"] = await add(
                    "oe_price_index_resource_index",
                    region_code=region,
                    quarter=quarter,
                    resource_group=group,
                    index_value=AMOUNTS[i + 1],
                    source=INDEX_NOTE if i == 0 else "table",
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
    await priced(world)
    shares = (Decimal("12.5"), Decimal("0"), Decimal("0.0001"), Decimal("12345.6789"), Decimal("-2.5"))
    for i, code in enumerate(("10", "01", "02")):
        world.objects["norm_sample" if i == 1 else "norm_plain"] = await add(
            "oe_price_index_overhead_norm",
            work_type_code=code,
            label=f"Arbeiten {i}",
            nr_pct=shares[i],
            sp_pct=shares[i + 2],
            source=NORM_NOTE if i == 1 else "",
            is_sample=i == 1,
        )
    await seed_estimate(world, add)


def resources(*lines: tuple[Any, ...], **more: Any) -> dict[str, Any]:
    """The resources of a position: type, quantity and price of each."""
    return {"resources": [{"type": t, "quantity": q, "unit_rate": p, **more} for t, q, p in lines]}


#: The lines of the bill to price: basis, quantity, metadata and what else differs.
BILL: dict[str, tuple[str | None, str, Any, dict[str, Any]]] = {
    "section": (None, "0", {}, {"unit": "section", "unit_rate": "0"}),
    "blank": (None, "0", {}, {"description": " "}),
    "norm": (
        "norm",
        "12.50",
        resources(("labor", 2, "9.5"), ("machine", "0.5", 100.25), ("operator", "0.5", "12"), ("material", "1.02", 50)),
        {"description": "Trench " + "ü" * 600},
    ),
    "other_type": (" NORM ", "3", resources(("Labour", "1", "10"), code="1-100", name="Mason", unit="h"), {}),
    "unjudged": (None, "4", resources(("material", "1", "7.005"), currency="rub"), {}),
    "invoice": ("invoice", "1", resources(("labor", "1", "1")), {}),
    "bare": ("norm", "1", {"resources": []}, {}),
    "words": ("norm", "1", {"resources": "none"}, {}),
    "mixed": ("norm", "1", {"resources": [1, "a", None]}, {}),
    "shares": ("norm", "1", resources(("labor", "1", "1"), estimated=True), {}),
    "unmapped": ("norm", "1", resources(("tool", "1", "1"), (" ", "1", "1"), ("Crew", "1", "1")), {}),
    "foreign": ("norm", "1", resources(("labor", "1", "1"), currency="usd"), {}),
    "no_operator": ("norm", "1", resources(("equipment", "1", "1")), {}),
    "null": ("norm", "1", resources(("labor", None, "1")), {}),
    "word": ("norm", "1", resources(("labor", "1", "a b")), {}),
    "empty": ("norm", "1", resources(("labor", "", " ")), {}),
    "negative": ("norm", "-1", resources(("labor", "1", "1")), {}),
    "large": ("norm", "123456789", resources(("material", "1.23456789", "98765.4321")), {}),
}


async def seed_estimate(world: World, add: Any) -> None:
    """A region with every group, and work types."""
    groups = {"labor": "31.25", "machine": "12.345678", "operator_wages": "33.1", "material": "8.07"}
    for i, (region, group, value) in enumerate(
        [*(("RU-SPE", group, value) for group, value in groups.items()), ("RU-ZER", "labor", "0")]
    ):
        await add(
            "oe_price_index_resource_index", region_code=region, quarter="2026-Q3", resource_group=group,
            index_value=Decimal(value), source="letter", is_sample=i == 1,
        )  # fmt: skip
    for code, nr, sp in (("earth", "92", "46.5"), ("pipes", "112.25", "0")):
        await add(
            "oe_price_index_overhead_norm", work_type_code=code, label=f"{code} Ü", nr_pct=Decimal(nr),
            sp_pct=Decimal(sp), source="812/pr", is_sample=False,
        )  # fmt: skip
    await world.db.execute("UPDATE oe_projects_project SET currency = 'eur' WHERE id = $1", world.projects["mine"])


async def arrive(world: World) -> None:
    """Bills whose lines are priced or left out, and the rates of Russia. Shipped ones stand aside."""
    for name, project, locked in (("priced", "shared", False), ("locked", "shared", True), ("euro", "mine", False)):
        world.objects[f"boq_{name}"] = await world.fill(
            "oe_boq_boq", project_id=world.projects[project], name=f"{name} Ü", description="", status="draft",
            is_locked=locked, metadata=json.dumps({"z": 1, "a": "ü"}),
        )  # fmt: skip
    lines = {
        **{f"priced_{name}": ("priced", line) for name, line in BILL.items()},
        "euro_norm": ("euro", BILL["other_type"]),
        "euro_foreign": ("euro", BILL["foreign"]),
    }
    for at, (name, (bill, (basis, quantity, metadata, more))) in enumerate(lines.items()):
        row = {"ordinal": f"{at:03}", "description": name, "unit": "m3", "unit_rate": "1", "total": "0", **more}
        world.objects[f"line_{name}"] = await world.fill(
            "oe_boq_position", boq_id=world.objects[f"boq_{bill}"], price_basis=basis, quantity=quantity,
            metadata=json.dumps(metadata), sort_order=at, **row,
        )  # fmt: skip
    await world.db.execute("UPDATE oe_i18n_tax_config SET country_code = 'ZR' WHERE country_code = 'RU'")
    for name, rate, starts, ends, standard in (
        ("compare NDS", "20.0", "2019-01-01", "2025-12-31", True),
        ("compare NDS", "22.0", "2026-01-01", None, True),
        ("compare reduced", "10.0", "2004-01-01", None, False),
    ):
        await world.fill(
            "oe_i18n_tax_config", country_code="RU", tax_name=name, tax_code="NDS", rate_pct=rate, tax_type="vat",
            combination="national", effective_from=starts, effective_to=ends, is_default=standard,
        )  # fmt: skip


async def leave(world: World) -> None:
    bills = [world.objects[f"boq_{name}"] for name in ("priced", "locked", "euro")]
    await world.db.execute("DELETE FROM oe_boq_position WHERE boq_id = ANY($1)", bills)
    await world.db.execute("DELETE FROM oe_boq_boq WHERE id = ANY($1)", bills)
    await world.db.execute("DELETE FROM oe_i18n_tax_config WHERE tax_name LIKE 'compare %' AND country_code = 'RU'")
    await world.db.execute("UPDATE oe_i18n_tax_config SET country_code = 'RU' WHERE country_code = 'ZR'")


#: Regions of these cases alone, and items nobody lists.
NEAR, AWAY = "ESC_NEAR", "ESC_AWAY"


async def priced(world: World) -> None:
    """Cost items with and without a price date, and a BOQ of another project that uses two of them."""
    items = (
        ("good", "100.50", "2026-10-07", NEAR, "Beton", True),
        ("text", "on request", "2026-10-07", NEAR, "Beton", True),
        ("undated", "12", None, NEAR, "Stahl", True),
        ("early", "7.125", "2019-03-31", NEAR, "Stahl", True),
        ("gone", "-3.005", "2026-11-30", NEAR, "Stahl", False),
        ("away", " 0.10 ", "2026-11-01", AWAY, "Ünï", True),
    )
    for name, rate, day, region, collection, active in items:
        world.objects[f"item_{name}"] = await world.fill(
            "oe_costs_item",
            code=f"ESC-{name}",
            description="rate of a month",
            unit="m3",
            rate=rate,
            currency="EUR",
            source="manual",
            region=region,
            classification=json.dumps({"collection": collection}),
            is_active=active,
            price_as_of=day and date.fromisoformat(day),
        )
    world.objects["boq_escalated"] = boq = await world.add(
        "oe_boq_boq",
        project_id=world.projects["own"],
        name="escalated",
        description="",
        status="draft",
        metadata="{}",
    )
    links = (world.objects["item_good"], world.objects["item_gone"], world.objects["item_good"], "typed by hand", "")
    for i, link in enumerate(links):
        await world.fill("oe_boq_position", boq_id=boq, ordinal=f"1.{i}", metadata=json.dumps({"cost_item_id": link}))


def paged(label: str, path: str, total: int) -> list[Case]:
    return [
        Case(label, path, check=lambda b: b["total"] == total),
        Case(f"{label}, one page", path + "?limit=2&offset=1", check=lambda b: len(b["items"]) == 2),
        Case(f"{label}, past the end", path + "?offset=999", check=lambda b: b["items"] == []),
        Case(f"{label}, limit too high", path + "?limit=1001", expect=422, by="python"),
        Case(f"{label}, limit zero", path + "?limit=0", expect=422, by="python"),
    ]


ONE_SERIES, ONE_POINT = SERIES + "{series_id}/", SERIES + "{series_id}/points/{point_id}/"
ONE_FACTOR = FACTORS + "{factor_id}/"
ONE_INDEX, ONE_NORM = INDICES + "{index_id}/", NORMS + "{norm_id}/"
NEW_INDEX = {"region_code": "BY", "quarter": "2027-Q1", "resource_group": "labor", "index_value": "1.5"}
NEW_NORM = {"work_type_code": "99", "nr_pct": "92", "sp_pct": "48.5"}
ESCALATE = ROOT + "escalate-preview/"
BODY = {
    "POST " + ESCALATE: {"target_date": "2027-01-15", "series_id": "{series_months}", "region": NEAR},
    "POST " + SERIES: {"name": "fresh series"},
    "PATCH " + ONE_SERIES: {"description": "changed"},
    "POST " + SERIES + "{series_id}/points/": {"period": "2031-05", "factor": "101.5"},
    "PATCH " + ONE_POINT: {"factor": "102.25"},
    "POST " + FACTORS: {"region_code": "BY", "factor": "1.15"},
    "PATCH " + ONE_FACTOR: {"label": "changed"},
    "POST " + INDICES: NEW_INDEX,
    "PATCH " + ONE_INDEX: {"source": "letter"},
    "POST " + NORMS: NEW_NORM,
    "PATCH " + ONE_NORM: {"label": "changed"},
    "POST " + COMPUTE: {"region_code": "RU-SPE", "quarter": "2026-Q3", "positions": []},
    "POST " + COMPUTE_BOQ.format("{boq_id}"): {"region_code": "RU-SPE", "quarter": "2026-Q3"},
    "PUT " + SETTINGS.format("{boq_id}"): {"region_code": "RU-SPE"},
}


def write(method: str, table: str, name: str, path: str, body: Any = None, expect: int = 0, **how: Any) -> Case:
    """A write of one row, unless `leaves` says otherwise. A refusal leaves nothing."""
    kind = {"POST": "INSERT", "PATCH": "UPDATE", "DELETE": "DELETE"}[method]
    expect = expect or {"POST": 201, "PATCH": 200, "DELETE": 204}[method]
    how.setdefault("leaves", {f"{kind} oe_price_index_{table}": 1} if expect < 300 else {})
    return Case(f"{table} {method}: {name}", path, method=method, body=body, expect=expect, **how)


def removal(table: str, path: str, **how: Any) -> list[Case]:
    """A record removed by its id, `path` with `{}` in the place of the id."""

    def delete(name: str, expect: int = 0, id: str = "", **more: Any) -> Case:
        return write("DELETE", table, name, path.format(id or how["id"]), None, expect, **more)

    return [
        delete("one"),
        delete("unknown", 404, "{none}"),
        delete("unknown, German", 404, "{none}", headers={"Accept-Language": "de"}),
        delete("no id", 400, "nothing", by="python"),
        delete("by a viewer", 403, who="viewer", by="python"),
        delete("twice", again=404),
        delete("at once", together=4, statuses=(204, 404)),
    ]


def series_writes() -> list[Case]:
    def post(name: str, body: Any, expect: int = 0, **how: Any) -> Case:
        return write("POST", "series", name, SERIES, body, expect, **how)

    def patch(name: str, body: Any, expect: int = 0, id: str = "{series_full}", **how: Any) -> Case:
        return write("PATCH", "series", name, SERIES + id + "/", body, expect, **how)

    every = {
        "name": "  Baupreise Ü  ", "description": " quarterly\nfigures ", "source_attribution": " office ",
        "source_url": "https://example.org/a",
    }  # fmt: skip
    full = {"DELETE oe_price_index_series": 1, "DELETE oe_price_index_point": 5}
    return [
        post("every field", every),
        post("a name only", {"name": "n"}),
        post("the name is taken", {"name": "full series"}, 409, by="python"),
        post("a blank name", {"name": "  "}, 422, by="python"),
        post("no name", {}, 422, by="python"),
        post("a long name", {"name": "x" * 256}, 422, by="python"),
        post("a null", {"name": "a", "source_url": None}, 422, by="python"),
        post("twice", {"name": "n"}, again=409),
        post("at once", {"name": "n"}, together=4, statuses=(201, 409)),
        patch("every field", every),
        patch("nulls are ignored", dict.fromkeys(every), leaves={}),
        patch("the same", {"name": "full series", "source_attribution": " office "}, leaves={}),
        patch("nothing", {}, leaves={}),
        patch("a series without points", {"name": "b"}, id="{series_bare}"),
        patch("a name that is taken", {"name": "bare series"}, 409, by="python"),
        patch("unknown", {"name": "x"}, 404, "{none}"),
        patch("unknown, German", {"name": "x"}, 404, "{none}", headers={"Accept-Language": "de"}),
        patch("twice", {"description": "d"}, again=200),
        patch("at once", {"description": "d"}, together=4),
        write("DELETE", "series", "with its points", SERIES + "{series_full}/", leaves=full),
        *removal("series", SERIES + "{}/", id="{series_bare}"),
    ]


def point_writes() -> list[Case]:
    def delete(name: str, series: str, point: str, expect: int = 0, **how: Any) -> Case:
        return write("DELETE", "point", name, f"{SERIES}{series}/points/{point}/", None, expect, **how)

    def post(name: str, period: Any, factor: Any, expect: int = 0, series: str = "{series_months}", **how: Any) -> Case:
        body = {"period": period, "factor": factor}
        return write("POST", "point", name, f"{SERIES}{series}/points/", body, expect, **how)

    def patch(
        name: str, body: Any, expect: int = 0, point: str = "{point_11}", series: str = "{series_months}", **how: Any
    ) -> Case:
        return write("PATCH", "point", name, f"{SERIES}{series}/points/{point}/", body, expect, **how)

    def warns(*rules: str) -> Any:
        return lambda body: [w["rule_id"] for w in body["validation_warnings"]] == [f"price_index.{r}" for r in rules]

    german = {"Accept-Language": "de"}
    return [
        post("the missing month", " 2026-12 ", "119.5", check=warns()),
        post("a month later on", "2027-03", 121, check=warns("no_gaps")),
        post("a slipped point", "2027-02", "1210", check=warns("no_gaps", "monthly_jump")),
        post("a slipped point, German", "2027-02", "12.1", headers=german, check=warns("no_gaps", "monthly_jump")),
        post("a long factor", "2026-12", "119.1234565", check=lambda b: b["factor"] == "119.123457"),
        post("many months missing", "2028-01", "125", check=warns("no_gaps")),
        post("the first value", "2026-01", "1", series="{series_bare}", check=warns()),
        post("beside old values out of range", "2026-01", "1", series="{series_full}", check=warns()),
        post("a month that has a value", "2026-11", "119", 422),
        post("a month that has a value, German", "2026-11", "119", 422, headers=german),
        post("a month that is none", "2026-13", "1", 422, by="python"),
        post("a quarter", "2026-Q1", "1", 422, by="python"),
        post("zero", "2026-12", 0, 422, by="python"),
        post("too large", "2026-12", "1000000000000", 422, by="python"),
        post("a null", "2026-12", None, 422, by="python"),
        post("under an unknown series", "2026-12", "1", 404, "{none}"),
        post("by a viewer", "2026-12", "1", 403, who="viewer", by="python"),
        post("twice", "2026-12", "119.5", again=422),
        post("at once", "2026-12", "119.5", together=4, statuses=(201, 409, 422)),
        patch("a factor", {"factor": "119.25"}, check=warns("no_gaps")),
        patch("a slipped point", {"factor": "1190"}, headers=german, check=warns("no_gaps", "monthly_jump")),
        patch("both", {"period": "2026-12", "factor": 119.5}, check=warns("no_gaps")),
        patch("the month of another", {"period": "2026-10"}, 422),
        patch("the month of a later one, German", {"period": "2027-01"}, 422, headers=german),
        patch("the same, written longer", {"period": "2026-11", "factor": "119.00"}, leaves={}),
        patch("nulls are ignored", {"period": None, "factor": None}, leaves={}),
        patch("nothing", {}, leaves={}),
        patch("an old value out of range", {"factor": "2"}, point="{point_full}", series="{series_full}"),
        patch("zero", {"factor": 0}, 422, by="python"),
        patch("a month that is none", {"period": "2026-00"}, 422, by="python"),
        patch("of another series", {"factor": 2}, 404, series="{series_bare}"),
        patch("unknown", {"factor": 2}, 404, point="{none}"),
        patch("by a viewer", {"factor": 2}, 403, who="viewer", by="python"),
        patch("twice", {"factor": "119.25"}, again=200),
        patch("at once", {"factor": "119.25"}, together=4),
        delete("one", "{series_full}", "{point_full}"),
        delete("of another series", "{series_bare}", "{point_full}", 404),
        delete("under an unknown series", "{none}", "{point_full}", 404),
        delete("unknown", "{series_full}", "{none}", 404),
        delete("unknown, German", "{series_full}", "{none}", 404, headers={"Accept-Language": "de"}),
        delete("by a viewer", "{series_full}", "{point_full}", 403, who="viewer", by="python"),
        delete("twice", "{series_full}", "{point_full}", again=404),
        delete("at once", "{series_full}", "{point_full}", together=4, statuses=(204, 404)),
    ]


def factor_writes() -> list[Case]:
    def post(name: str, body: Any, expect: int = 0, **how: Any) -> Case:
        return write("POST", "location_factor", name, FACTORS, body, expect, **how)

    def patch(name: str, body: Any, expect: int = 0, id: str = "{factor_de}", **how: Any) -> Case:
        return write("PATCH", "location_factor", name, FACTORS + id + "/", body, expect, **how)

    new = {"region_code": "BY", "factor": "1.15"}
    written = ("1.15", "2", 3, 0.5, "1.1234565", "999999999999.999999")
    return [
        post("every field", {**new, "region_code": "  by ü ", "label": " Bayern "}),
        *(post(f"factor {value}", {**new, "factor": value}) for value in written),
        post("zero", {**new, "factor": 0}, 422, by="python"),
        post("below zero", {**new, "factor": "-1"}, 422, by="python"),
        post("too large", {**new, "factor": "1000000000000"}, 422, by="python"),
        post("no factor", {"region_code": "BY"}, 422, by="python"),
        post("no region", {"factor": 1}, 422, by="python"),
        post("the region is taken", {**new, "region_code": "DE"}, 409, by="python"),
        post("twice", new, again=409),
        post("at once", new, together=4, statuses=(201, 409)),
        patch("every field", {"region_code": "DE-BY", "label": "Bayern", "factor": "1.2"}),
        patch("the same value, written shorter", {"factor": "1"}, leaves={}, check=lambda b: b["factor"] == "1"),
        patch("a long one", {"factor": "2.00000049"}),
        patch("nulls are ignored", {"region_code": None, "label": None, "factor": None}, leaves={}),
        patch("nothing", {}, leaves={}),
        patch("a region that is taken", {"region_code": "AT"}, 409, by="python"),
        patch("zero", {"factor": 0}, 422, by="python"),
        patch("unknown", {"label": "x"}, 404, "{none}"),
        patch("unknown, German", {"label": "x"}, 404, "{none}", headers={"Accept-Language": "de"}),
        patch("twice", {"label": "x"}, again=200),
        patch("at once", {"label": "x"}, together=4),
        *removal("location_factor", FACTORS + "{}/", id="{factor_de}"),
    ]


def index_writes() -> list[Case]:
    def post(name: str, expect: int = 0, **values: Any) -> Case:
        how = {key: values.pop(key) for key in ("by", "again", "together", "statuses") if key in values}
        return write("POST", "resource_index", name, INDICES, {**NEW_INDEX, **values}, expect, **how)

    def patch(name: str, body: Any, expect: int = 0, id: str = "{index_sample}", **how: Any) -> Case:
        return write("PATCH", "resource_index", name, INDICES + id + "/", body, expect, **how)

    return [
        post("every field", region_code=" by ", quarter=" 2027-q2 ", source=" letter 1 "),
        *(post(f"value {value}", index_value=value) for value in (7, 8.25, "9.1234565", "999999999999")),
        post("zero", 422, index_value=0, by="python"),
        post("too large", 422, index_value="1000000000001", by="python"),
        post("no such quarter", 422, quarter="2027-Q5", by="python"),
        post("no such group", 422, resource_group="labour", by="python"),
        post("twice", again=409),
        post("at once", together=4, statuses=(201, 409)),
        patch("a value", {"index_value": "2.5"}, check=lambda b: b["source"] == "" and not b["is_sample"]),
        patch("a source", {"source": "letter 2"}),
        patch("both", {"index_value": 3, "source": " letter 3 "}),
        patch("a value of zero", {"index_value": "0.00000"}, 422, by="python"),
        patch("the same source", {"source": INDEX_NOTE}, leaves={}),
        patch("a plain row", {"index_value": "4"}, id="{index_plain}"),
        patch("nulls are ignored", {"index_value": None, "source": None}, leaves={}),
        patch("nothing", {}, leaves={}),
        patch("unknown", {"source": "x"}, 404, "{none}"),
        patch("unknown, German", {"source": "x"}, 404, "{none}", headers={"Accept-Language": "de"}),
        patch("twice", {"source": "x"}, again=200),
        patch("at once", {"source": "x"}, together=4),
        *removal("resource_index", INDICES + "{}/", id="{index_plain}"),
    ]


def norm_writes() -> list[Case]:
    def post(name: str, expect: int = 0, **values: Any) -> Case:
        how = {key: values.pop(key) for key in ("by", "again", "together", "statuses") if key in values}
        return write("POST", "overhead_norm", name, NORMS, {**NEW_NORM, **values}, expect, **how)

    def patch(name: str, body: Any, expect: int = 0, id: str = "{norm_sample}", **how: Any) -> Case:
        return write("PATCH", "overhead_norm", name, NORMS + id + "/", body, expect, **how)

    return [
        post("every field", work_type_code=" 12.1 ", label=" Erdarbeiten ", source=" 812/pr "),
        *(post(f"share {value}", nr_pct=value) for value in (0, 10000, 12.5, "1.23455")),
        post("below zero", 422, sp_pct=-1, by="python"),
        post("too large", 422, sp_pct="10000.1", by="python"),
        post("the code is taken", 409, work_type_code="10", by="python"),
        post("twice", again=409),
        post("at once", together=4, statuses=(201, 409)),
        patch("a share", {"nr_pct": "90"}, check=lambda b: b["source"] == "" and not b["is_sample"]),
        patch("every field", {"label": " x ", "nr_pct": 1, "sp_pct": "2.00005", "source": "774/pr"}),
        patch("the same", {"label": "Arbeiten 1", "nr_pct": "0", "source": NORM_NOTE}, leaves={}),
        patch("a plain row", {"sp_pct": "3"}, id="{norm_plain}"),
        patch("nulls are ignored", {"label": None, "nr_pct": None}, leaves={}),
        patch("nothing", {}, leaves={}),
        patch("unknown", {"label": "x"}, 404, "{none}"),
        patch("unknown, German", {"label": "x"}, 404, "{none}", headers={"Accept-Language": "de"}),
        patch("twice", {"label": "x"}, again=200),
        patch("at once", {"label": "x"}, together=4),
        *removal("overhead_norm", NORMS + "{}/", id="{norm_plain}"),
    ]


def escalations() -> list[Case]:
    def ask(name: str, expect: int = 200, **values: Any) -> Case:
        how = {key: values.pop(key) for key in ("who", "by", "check", "headers") if key in values}
        body = {"target_date": "2027-01-15", "series_id": "{series_months}", **values}
        return Case(f"escalate: {name}", ESCALATE, method="POST", body=body, expect=expect, leaves={}, **how)

    def codes(*names: str) -> Any:
        return lambda body: sorted(line["code"] for line in body["results"]) == sorted(f"ESC-{n}" for n in names)

    german = {"Accept-Language": "de"}
    return [
        ask("a region", region=f" {NEAR} ", check=codes("good", "text", "undated", "early")),
        ask("a region, by a viewer", region=NEAR, who="viewer"),
        ask("a class of work", category="Ünï", check=codes("away")),
        ask("both", region=NEAR, category="Beton", check=lambda body: body["escalatable_count"] == 1),
        ask(
            "named, even when no longer active",
            cost_item_ids=["{item_gone}", "{item_good}", UNKNOWN],
            check=codes("gone", "good"),
        ),  # fmt: skip
        ask("named, of another region", cost_item_ids=["{item_gone}"], region=AWAY, check=codes()),
        ask("a month the series does not have", region=NEAR, target_date="2030-01-01"),
        ask("a month without growth", region=AWAY, target_date="2026-11-30"),
        ask("a series without points", region=AWAY, series_id="{series_bare}"),
        ask("the items of a project", project_id="{own}", who="lead", check=codes("good", "gone")),
        ask("the items of a project in a class", project_id="{own}", category="Beton", who="lead", check=codes("good")),
        ask("a project that names none", project_id="{mine}", region=NEAR, check=lambda b: b["project_fallback"]),
        ask("a project that names none, by class", project_id="{mine}", region=AWAY, category="Stahl", check=codes()),
        ask("one of several series", 400, region=NEAR, series_id=None),
        ask("one of several series, German", 400, region=NEAR, series_id=None, headers=german),
        ask("no such series", 404, region=NEAR, series_id=UNKNOWN),
        ask("no such series, German", 404, region=NEAR, series_id=UNKNOWN, headers=german),
        ask("a foreign project", 404, project_id="{foreign}", who="stranger"),
        ask("no such project", 404, project_id=UNKNOWN),
        ask("nothing chosen", 422, region=" ", cost_item_ids=[], by="python"),
        ask("no day", 422, region=NEAR, target_date="2027-01", by="python"),
        ask("no id", 422, cost_item_ids=["x"], by="python"),
        ask("signed out", 401, region=NEAR, who=None),
    ]


WRITES = [*escalations(), *series_writes(), *point_writes(), *factor_writes(), *index_writes(), *norm_writes()]

EMPTY = [Case("series, no rows", SERIES), Case("factors, no rows", FACTORS), Case("norms, no rows", NORMS)]

CASES = [
    Case("series", SERIES, check=lambda b: sorted(x["point_count"] for x in b) == [0, 2, 3, 5]),
    Case("series, any role", SERIES, who="viewer"),
    Case("series, no token", SERIES, who=None, expect=401),
    Case("one series", ONE, check=lambda b: [p["factor"] for p in b["points"]][:2] == ["1.000000", "0.000000"]),
    Case("series without points", SERIES + "{series_bare}/", check=lambda b: b["points"] == []),
    Case("unknown series", SERIES + "{none}/", expect=404, by="python"),
    Case("no id", SERIES + "nothing/", expect=400, by="python"),
    Case("factors", FACTORS, check=lambda b: len(b) == 5),
    *paged("indices", INDICES, 17),
    *paged("norms", NORMS, 5),
    Case("indices of a region", INDICES + "?region_code=%20ru-mow%20", check=lambda b: b["total"] == 6),
    Case("indices of a quarter", INDICES + "?quarter=2026-q2", check=lambda b: b["total"] == 6),
    Case("indices of both", INDICES + "?region_code=DE&quarter=2026-Q1", check=lambda b: b["total"] == 3),
    Case("indices of empty filters", INDICES + "?region_code=&quarter=", check=lambda b: b["total"] == 17),
    Case("indices of no quarter", INDICES + "?quarter=2026-Q5", expect=422, by="python"),
    Case("indices, quarter too long", INDICES + "?quarter=2026-Q1x", expect=422, by="python"),
    Case("BOQ settings", SETTINGS.format("{boq_set}"), check=lambda b: b["work_types"] == {"b": "02", "a": "Ü"}),
    Case("BOQ settings, none", SETTINGS.format("{boq_unset}"), check=lambda b: b["region_code"] == ""),
    Case("BOQ settings, of another shape", SETTINGS.format("{boq_odd}")),
    Case("BOQ settings, a part", SETTINGS.format("{boq_part}"), check=lambda b: b["region_code"] == "DE"),
    Case("BOQ settings, stored untidy", SETTINGS.format("{boq_rough}"), by="python"),
    Case("BOQ settings, foreign project", SETTINGS.format("{boq_foreign}"), expect=404),
    Case("BOQ settings, unknown id", SETTINGS.format("{none}"), expect=404, by="python"),
    *WRITES,
]

LINES = [
    {"kind": "labor", "code": " 1-100 ", "name": "Mason", "unit": "h", "quantity": "2.50", "base_unit_price": 9.5},
    {"kind": "machine", "quantity": 0.5, "base_unit_price": "100.255"},
    {"kind": "operator", "quantity": 0.5, "base_unit_price": "12"},
    {"kind": "material", "quantity": "1.02", "base_unit_price": "50.01"},
]
TRENCH = {"quantity": "10", "work_type": " earth ", "resources": LINES}
CHOSEN = {"region_code": " ru-spe ", "quarter": "2026-q3", "default_work_type": "earth"}


def adds_up(**totals: str) -> Any:
    return lambda body: {name: body["totals"][name] for name in totals} == totals


def refused(code: str, **facts: Any) -> Any:
    return lambda body: body["detail"]["code"] == code and {n: body["detail"][n] for n in facts} == facts


def estimates() -> list[Case]:
    """Positions that are sent. Nothing is written."""

    def post(name: str, positions: Any, expect: int = 200, *, by: str = "rust", **how: Any) -> Case:
        known = {key: how.pop(key) for key in ("who", "check", "headers") if key in how}
        body = {"region_code": "ru-spe", "quarter": "2026-Q3", "on_date": "2026-05-06", "positions": positions, **how}
        return Case(f"estimate: {name}", COMPUTE, method="POST", body=body, expect=expect, by=by, leaves={}, **known)

    def one(**changes: Any) -> list[dict[str, Any]]:
        return [{**TRENCH, **changes}]

    def line(kind: str, **changes: Any) -> list[dict[str, Any]]:
        return one(resources=[{"kind": kind, "quantity": 1, "base_unit_price": 1, **changes}])

    def sources(body: Any) -> bool:
        return [line["ref"] for line in body["positions"]] == ["1", "r", "3"]

    pipes = {"ref": "r", "ordinal": "1.1", "description": " Rohr Ü ", "unit": "m", "quantity": 3, "work_type": "pipes"}
    gone = refused("missing_index", groups=["labor", "machine", "material", "operator_wages"])
    return [
        post("one position", one(), check=adds_up(base_ot="237.50", base_em="561.28", base_otm="60.00", ot="7421.88")),
        post("several, two work types", [TRENCH, pipes, TRENCH], check=sources),
        post("none", [], check=adds_up(total_with_vat="0.00")),
        post("by a viewer", one(), who="viewer"),
        post("the rate of an earlier year", one(), on_date="2025-12-31", check=adds_up(vat_rate_pct="20")),
        post("today", one(), on_date=None, check=adds_up(vat_rate_pct="22")),
        post("only the reduced rate", one(), 422, on_date="2018-06-01", by="python"),
        post("no rate on file", one(), 422, on_date="1999-06-01", check=refused("vat_unresolved")),
        post("no index", one(), 422, region_code="RU-XXX", check=gone),
        post("no index of some groups", one(), 422, region_code="RU-ZER"),
        post("an index of zero", line("labor"), 422, region_code="RU-ZER", check=refused("invalid_index")),
        post("no norm", [pipes, {**TRENCH, "work_type": "x"}], 422, check=refused("missing_overhead_norm")),
        post("a norm below zero", one(work_type="02"), 422, check=refused("invalid_input")),
        post("a machine without an operator", line("machine"), 422, check=refused("missing_operator_wages")),
        post("an operator alone", line("operator")),
        post("large figures", line("material", quantity="1000000000", base_unit_price="999999.999")),
        post("many digits", line("material", quantity="1.123456789012", base_unit_price="2.123456789")),
        post("a negative quantity", one(quantity=-1), 422, by="python"),
        post("another kind", line("tool"), 422, by="python"),
        post("no work type", one(work_type=" "), 422, by="python"),
        post("no such quarter", one(), 422, quarter="2026-Q5", by="python"),
        post("no such day", one(), 422, on_date="2026-02-30", by="python"),
        post("no region", one(), 422, region_code="", by="python"),
    ]


def bill_estimates() -> list[Case]:
    def post(name: str, expect: int = 200, boq: str = "{boq_priced}", *, by: str = "rust", **how: Any) -> Case:
        known = {key: how.pop(key) for key in ("who", "check", "headers") if key in how}
        path, body = COMPUTE_BOQ.format(boq), {**CHOSEN, "on_date": "2026-05-06", **how}
        return Case(f"bill: {name}", path, method="POST", body=body, expect=expect, by=by, leaves={}, **known)

    def left_out(*reasons: str) -> Any:
        return lambda body: [line["reason"] for line in body["excluded"]] == list(reasons)

    always = (
        "not_base_prices", "no_resources", "no_resources", "no_resources", "estimated_resources",
        "unmapped_resource_type", "foreign_currency", "machine_without_operator_wages", "bad_number", "bad_number",
        "bad_number",
    )  # fmt: skip
    chosen = {"{line_priced_norm}": " pipes ", "{line_priced_empty}": "", "x": "earth"}
    return [
        post("lines on a norm", check=left_out("base_prices_unconfirmed", *always)),
        post("base prices confirmed", resources_at_base_prices=True, check=left_out(*always)),
        post("work types of their own", work_types=chosen, check=lambda b: b["positions"][0]["work_type"] == "pipes"),
        post("no default work type", default_work_type="", work_types=chosen, check=lambda b: b["priced_count"] == 1),
        post("today", on_date=None),
        post("without lines", boq="{boq_set}", check=lambda b: b["is_complete"] and b["positions"] == []),
        post("a locked bill", boq="{boq_locked}"),
        post("in another currency", boq="{boq_euro}", check=left_out("foreign_currency", "foreign_currency")),
        post("by a viewer", who="viewer"),
        post("no region", 422, region_code="", check=refused("settings_incomplete")),
        post("no quarter", 422, quarter=" ", check=refused("settings_incomplete")),
        post("no index", 422, region_code="RU-XXX", check=refused("missing_index")),
        post("no norm", 422, default_work_type="y", check=refused("missing_overhead_norm", work_types=["y"])),
        post("no rate on file", 422, on_date="1999-06-01", check=refused("vat_unresolved")),
        post("a long work type", 422, work_types={"a": "x" * 65}, by="python"),
        post("a quarter that is none", 422, quarter="2026", by="python"),
        post("of a foreign project", 404, "{boq_foreign}"),
        post("unknown", 404, "{none}"),
        post("unknown, German", 404, "{none}", headers={"Accept-Language": "de"}),
        post("no id", 400, "nothing", by="python"),
    ]


def settings_writes() -> list[Case]:
    def put(name: str, body: Any, expect: int = 200, boq: str = "{boq_set}", **how: Any) -> Case:
        how.setdefault("leaves", {"UPDATE oe_boq_boq": 1} if expect == 200 else {})
        return Case(f"choices: {name}", SETTINGS.format(boq), method="PUT", body=body, expect=expect, **how)

    every = {**CHOSEN, "work_types": {"b": " 02 ", "a": "", "c": "Ü"}, "resources_at_base_prices": True}
    german = {"Accept-Language": "de"}
    return [
        put("every field", every, check=lambda b: b["region_code"] == "RU-SPE" and b["work_types"] == {"b": "02", "c": "Ü"}),
        put("nothing, which empties them", {}, check=lambda b: b["region_code"] == ""),
        put("the first ones of a bill", every, boq="{boq_priced}"),
        put("over a value of another shape", CHOSEN, boq="{boq_odd}"),
        put("a null", {"region_code": None}, 422, by="python"),
        put("a quarter that is none", {"quarter": "2026"}, 422, by="python"),
        put("a long region", {"region_code": "x" * 65}, 422, by="python"),
        put("a locked bill", CHOSEN, 409, "{boq_locked}"),
        put("a locked bill, German", CHOSEN, 409, "{boq_locked}", headers=german),
        put("a foreign project", CHOSEN, 404, "{boq_foreign}"),
        put("unknown", CHOSEN, 404, "{none}"),
        put("by a viewer", CHOSEN, 403, who="viewer", by="python"),
        put("twice", CHOSEN, again=200),
        put("at once", CHOSEN, together=4),
    ]  # fmt: skip


CASES += [*estimates(), *bill_estimates(), *settings_writes()]
