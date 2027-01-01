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
    *WRITES,
]
