"""Costs: regions, categories, the classification tree, catalogues, one item and its rate."""

import asyncio
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import shipped
from kit import Case, Intended, Reader, World

TABLES = [
    "oe_boq_position",
    "oe_boq_boq",
    "oe_job_run",
    "oe_cost_item_usage",
    "oe_regional_indices",
    "oe_costs_item",
    "oe_costs_catalog",
]
COSTS = "/api/v1/costs"
STATS = f"{COSTS}/regions/stats/"
REGIONS = f"{COSTS}/regions/"
CATEGORIES = f"{COSTS}/categories/"
TREE = f"{COSTS}/category-tree/"
CATALOGS = f"{COSTS}/catalogs/"
INDICES = f"{COSTS}/regional-indices/"
ADJUST = f"{COSTS}/regional-adjust/"
TODAY = datetime.now(UTC).date()
#: The query a route needs for a plain answer.
QUERY = {
    CATEGORIES: "?region=DE_BERLIN",
    TREE: "?region=DE_BERLIN",
    INDICES: "?region=DE_BERLIN",
    ADJUST: "?region=DE_BERLIN&category=concrete&base_rate=100",
}
#: Clears nothing, but makes both servers drop their cached totals: after the seed and for the cold timing.
REFRESH = [("DELETE", "/api/v1/costs/actions/clear-region/COMPARE_NONE")]

_ITEMS = """
    INSERT INTO oe_costs_item (id, code, description, unit, rate, currency, source, region, catalog_id, is_active)
    SELECT gen_random_uuid()::text, $1 || i, 'compare', 'm2', '1.50', 'EUR', 'compare', $2, $3, $4
      FROM generate_series(1, $5::int) AS i"""


async def items(world: World, region: str | None, count: int, catalog: str | None = None, active: bool = True) -> None:
    await world.db.execute(_ITEMS, uuid.uuid4().hex, region, catalog, active, count)


def fixed(name: str) -> str:
    """An id that a case can name before the row is there."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"compare:{name}"))


def of(name: str, rest: str = "") -> str:
    return f"{COSTS}/{fixed(name)}{rest}"


VARIANTS = [{"label": "A", "price": 12.5}, {"label": "B", "price": 14}]
STATS_OF_VARIANTS = {"min": 12.5, "max": 14.0, "unit": "100 Stück, m", "group": "m²=Geonetze, Stück=Kies, Kies"}

#: One item each. The first one has everything.
ITEMS: dict[str, dict] = {
    "full": {
        "description": "Stahlbetonwand C30/37",
        "descriptions": {"en": "Reinforced concrete wall", "ru": "Железобетонная стена"},
        "rate": "185.50",
        "classification": {
            "collection": "Beton",
            "department": "Wände",
            "section": "Ortbeton",
            "subsection": "C30/37",
            "category": "HOCHBAU",
            "resource_type": "material",
        },
        "components": [
            {"name": "Beton", "type": "material", "unit": "m³", "quantity": 0.25, "unit_rate": 120.4, "cost": 30.1},
            {"name": "Arbeit", "type": "labor", "unit": "Std", "quantity": 1.35, "unit_rate": 41.17, "cost": 0},
            {"name": "Schrauben", "unit": "100 Stück", "quantity": None, "unit_rate": "7.005"},
            {"name": "Rest", "unit": "", "cost": "n/a", "quantity": 0, "unit_rate": 5},
        ],
        "tags": ["wall", "Стена", "wall"],
        "mass_per_unit": "44.7",
        "mass_basis": "t",
        "metadata": {"b": 1.0, "a": [0.0001, 1e15, 12345678901234567890], "nested": {"x": None, "y": True}},
        "price_as_of": TODAY - timedelta(days=800),
    },
    "bare": {"classification": {}, "region": None, "currency": "", "rate": "0"},
    "hazard": {"description": "ASBESTOS cement sheet", "classification": {"collection": "dach", "section": "Dach"}},
    "no hazard": {
        "description": "Asbestos-free board",
        "descriptions": {"de": "Asbestfreie Platte"},
        "classification": {"collection": " Beton ", "department": " "},
    },
    "hazard in another language": {
        "description": "Лист",
        "descriptions": {"ru": "АСБЕСТОЦЕМЕНТНЫЙ лист", "de": "Asbestfrei"},
        "classification": {"collection": "", "department": "Lost"},
    },
    "variants": {
        "metadata": {"variants": VARIANTS, "variant_stats": STATS_OF_VARIANTS},
        "components": [{"cost": 5, "unit": "Stück"}],
        "classification": {"collection": "Ziegel", "department": "Wände", "category": "nothing on the list"},
    },
    "one variant": {
        "metadata": {"variants": VARIANTS[:1], "variant_stats": {"unit": "m²", "group": None}},
        "components": [{"cost": -5.125}, {"cost": "1.10"}],
    },
    "variant slot": {
        "components": [{"cost": 3, "available_variants": VARIANTS, "available_variant_stats": {"min": 1}}],
    },
    "not active": {"is_active": False, "classification": {"collection": "Gone"}},
    "long amounts": {
        "rate": "123456789012345.123456",
        "components": [{"quantity": 123456789.123456, "unit_rate": 98765.4321}],
        "price_as_of": TODAY - timedelta(days=365),
    },
    "price due soon": {"price_as_of": TODAY - timedelta(days=300), "source": ""},
    "price of tomorrow": {"price_as_of": TODAY + timedelta(days=2)},
    "free and old": {"rate": "0.00", "price_as_of": TODAY - timedelta(days=5000)},
    "very old": {"rate": "0.05", "price_as_of": TODAY - timedelta(days=4000)},
    "far too old": {"rate": "12.34", "price_as_of": date(1950, 1, 1)},
    # What only Python knows how to read.
    "exponent": {"metadata": {"tiny": 1e-7}},
    "currency of the region": {"currency": ""},
    "other spelling of a type": {"classification": {"resource_type": "Labour"}},
    "rate with an exponent": {"rate": "1E+3", "price_as_of": TODAY - timedelta(days=400)},
}
PRIVATE = {"of ann": "ann", "of ben": "ben"}


async def item(world: World, name: str, **values) -> None:  # noqa: ANN003
    row = {
        "description": name,
        "descriptions": {},
        "unit": "m2",
        "rate": "1.50",
        "currency": "EUR",
        "source": "compare",
        "region": "DE_BERLIN",
        "classification": {},
        "components": [],
        "tags": [],
        "metadata": {},
        "is_active": True,
    } | values
    row = {key: json.dumps(value) if isinstance(value, dict | list) else value for key, value in row.items()}
    await world.add("oe_costs_item", **{"id": fixed(name), "code": f"ITEM {name}"} | row)


async def used(world: World, name: str, *days: float) -> None:
    for ago in days:
        await world.add(
            "oe_cost_item_usage",
            cost_item_id=fixed(name),
            project_id=str(uuid.uuid4()),
            used_at=datetime.now(UTC) - timedelta(days=ago),
            unit_rate_at_use=1,
        )


#: Region, category, subcategory, factor, source, days since it came into force.
INDEX_ROWS = [
    ("DE_BERLIN", "concrete", None, "1.1000", "old", 700),
    ("DE_BERLIN", "concrete", None, "1.2345", "current", 10),
    ("DE_BERLIN", "concrete", None, "9.0000", "to come", -20),
    ("DE_BERLIN", "concrete", "walls", "0.9500", "", 100),
    ("de_berlin", "Steel", None, "0.0000", "a mistake", 5),
    ("FR_PARIS", "concrete", "walls", "1.0500", "only the finer slice", 5),
]


async def details(world: World, catalogs: dict[str, str]) -> None:
    for name, values in ITEMS.items():
        await item(world, name, **values)
    for name, owner in PRIVATE.items():
        await item(world, name, catalog_id=catalogs[owner], region="PL_WARSAW", classification={"collection": name})
    await used(world, "full", *(20.5 + day for day in range(12)))
    await used(world, "bare", 400.5, 500.5)
    await used(world, "hazard", 1200.5)
    await used(world, "price of tomorrow", -3.5)
    for region, category, finer, factor, source, ago in INDEX_ROWS:
        await world.add(
            "oe_regional_indices",
            region_code=region,
            category=category,
            subcategory=finer,
            factor=Decimal(factor),
            source=source,
            effective_date=TODAY - timedelta(days=ago),
        )


JOB = f"{COSTS}/import/pricelist/jobs/"
#: A job is read by the one who started it, and by no administrator. A viewer is named too: the
#: permission refuses that role before the job is looked for.
READERS = {JOB + "{job_id}": Reader(("ann", "viewer"), refused=404, admin=False)}


async def jobs(world: World) -> None:
    """Price list jobs in each state, of two people."""
    preview, imported = "costs.pricelist_preview", "costs.pricelist_import"
    refusal = {"code": "bad_header", "message": "Spalte fehlt", "params": {"n": 2}}
    for name, who, kind, status, result in (
        ("running", "ann", preview, "started", {"progress_message": "reading", "rows_read": 10}),
        ("done", "ann", preview, "success", {"preview": {"rows": [1.5, "Ü"]}, "rows_read": 3}),
        ("stored", "ann", imported, "success", {"result": None, "imported": 7}),
        ("refused", "ann", imported, "success", {"refused": refusal}),
        ("broken", "ann", imported, "failed", None),
        ("theirs", "ben", preview, "success", {"preview": {}}),
        ("other", "ann", "something.else", "success", {}),
    ):
        await world.fill(
            "oe_job_run",
            id=fixed(f"job {name}"),
            kind=kind,
            status=status,
            progress_percent=40,
            payload_jsonb=json.dumps({"owner_user_id": world.people[who], "upload_id": "u-1"}),
            result_jsonb=None if result is None else json.dumps(result),
        )


async def lines(world: World) -> None:
    """Lines of a bill to save as cost items."""
    resources = [
        {"name": " Beton ", "code": "B1", "type": "material", "unit": "m3", "quantity": 1.05, "unit_rate": "98.5"},
        {"name": "Lohn", "quantity": "x", "unit_rate": None, "currency": " EUR "},
        {"name": " "},
        7,
    ]
    for project in ("mine", "foreign"):
        await world.fill("oe_boq_boq", id=fixed(f"bill {project}"), project_id=world.projects[project], name="Rohbau")
    for name, bill, values in (
        ("priced", "mine", {"metadata": json.dumps({"resources": resources, "cost_item_region": " DE_BERLIN "})}),
        ("plain", "mine", {"unit": " m2 ", "unit_rate": "n/a", "metadata": json.dumps({"currency": "CHF"})}),
        ("section", "mine", {"unit": "Section"}),
        ("below zero", "mine", {"unit_rate": "-1"}),
        ("theirs", "foreign", {}),
    ):
        row = {"description": " Wand Süd ", "unit": "m3", "unit_rate": "185.50", "metadata": "{}", **values}
        await world.fill("oe_boq_position", id=fixed(f"line {name}"), boq_id=fixed(f"bill {bill}"), **row)
    # What the standard cases save, one line in every project.
    row = {"description": "Decke", "unit": "m2", "unit_rate": "40", "metadata": json.dumps({"currency": "CHF"})}
    for project in ("own", "shared", "company", "foreign", "archived"):
        bill = await world.fill("oe_boq_boq", project_id=world.projects[project], name="Decken")
        world.objects[f"position_id_{project}"] = await world.fill("oe_boq_position", boq_id=bill, **row)


async def seed(world: World) -> None:
    await jobs(world)
    # A price belongs to no project, so the standard cases use one for all.
    for project in ("own", "shared", "company", "foreign", "archived"):
        world.objects[f"item_id_{project}"] = fixed("variants")
    catalogs = {
        who: await world.add(
            "oe_costs_catalog", id=fixed(f"catalogue of {who}"), name=who, description="Notes", currency="EUR",
            created_by=world.people[who]
        )
        for who in ("ann", "ben")
    }
    await world.add(
        "oe_costs_catalog",
        name="Каталог, empty",
        description="Nothing in it",
        currency="CHF",
        source="import",
        created_by=world.people["ann"],
    )
    await items(world, "DE_BERLIN", max(5, world.scale))
    for region in ("fr_paris", "PL_WARSAW", "AT_WIEN"):
        await items(world, region, 2)
    await items(world, "__xlate_staging", 9)
    await items(world, None, 4)
    await items(world, "", 1)
    await items(world, "ES_MADRID", 8, active=False)
    await details(world, catalogs)
    await items(world, "ANN_ONLY", 2, catalogs["ann"])
    await items(world, "BEN_ONLY", 1, catalogs["ben"])
    await lines(world)
    # Statistics as a server that has been running for a while would have them.
    await world.db.execute("ANALYZE oe_costs_item")


#: Other modules have cost items and catalogues of their own.
OURS = ("DE_BERLIN", "PL_WARSAW", "ANN_ONLY", "AT_WIEN", "fr_paris", "BEN_ONLY")
CATALOGUES = ("ann", "ben", "Каталог, empty")


def regions(*names: str):  # noqa: ANN201
    return lambda body: [row["region"] for row in body if row["region"] in OURS] == list(names)


def listed(*names: str):  # noqa: ANN201
    return lambda body: [name for name in body if name in OURS] == list(names)


def owned(*counts: int):  # noqa: ANN201
    return lambda body: [row["item_count"] for row in body if row["name"] in CATALOGUES] == list(counts)


async def alike(world: World) -> None:
    for name in ("Kies", "kies"):
        await item(
            world, name, catalog_id=fixed("catalogue of ben"), region="BEN_ONLY", classification={"collection": name}
        )


async def new_region(world: World) -> None:
    await items(world, "ZZ_NEW", 1)


def named(*names: str):  # noqa: ANN201
    return lambda body: [node["name"] for node in body] == list(names)


OF_ANN = f"catalog_id={fixed('catalogue of ann')}"
OF_BEN = f"catalog_id={fixed('catalogue of ben')}"
DE = "region=DE_BERLIN"


async def one_more(world: World) -> None:
    await items(world, "PL_WARSAW", 1)
    # Rust may hold the shared counts for five seconds.
    await asyncio.sleep(6)


NEW_CATALOG = {
    "name": "  Site prices  ",
    "currency": "chf",
    "description": "From the yard",
}
ADDED = {"INSERT oe_costs_catalog": 1}
BODY = {"POST " + CATALOGS: {"name": "Compare catalogue", "currency": "EUR"}}


def catalog(name: str, body: Any = None, expect: int = 201, who: str = "ann", **rest: Any) -> Case:
    rest.setdefault("by", "rust" if expect == 201 else "python")
    rest.setdefault("leaves", ADDED if expect == 201 else {})
    sent = NEW_CATALOG if body is None else body
    return Case(name, CATALOGS, method="POST", body=sent, who=who, expect=expect, **rest)


CATALOG_WRITES = [
    catalog(
        "a new catalogue",
        check=lambda b: (b["name"], b["currency"], b["item_count"]) == ("Site prices", "CHF", 0),
    ),
    catalog("a new catalogue without a description", {"name": "Bare", "currency": "EUR"}),
    catalog("a catalogue of a manager", who="manager"),
    catalog("a viewer adds no catalogue", expect=403, who="viewer", by="rust"),
    catalog("no token for a catalogue", expect=401, who=None, by="rust"),
    catalog("a name of the own catalogue", {"name": " ANN ", "currency": "EUR"}, 409),
    catalog("a name of another person's catalogue", {"name": "Ben", "currency": "EUR"}, 409),
    catalog(
        "a name in use, German",
        {"name": "ben", "currency": "EUR"},
        409,
        headers={"Accept-Language": "de"},
    ),
    catalog("no currency", {"name": "x"}, 422),
    catalog("a currency of digits", {"name": "x", "currency": "123"}, 422),
    catalog("an empty name", {"name": "", "currency": "EUR"}, 422),
    catalog("a name too long", {"name": "x" * 256, "currency": "EUR"}, 422),
    catalog(
        "the same name four times at once",
        together=4,
        statuses=(201, 409),
        leaves=ADDED,
        by="rust",
    ),
]


EMPTY = [
    *(
        Case("nothing on file", path, check=lambda body: body == [])
        for path in (STATS, REGIONS, f"{CATEGORIES}?{DE}", f"{TREE}?{DE}", CATALOGS, f"{INDICES}?{DE}")
    ),
    Case(
        "no index on file", f"{ADJUST}?{DE}&category=concrete&base_rate=2.50", check=lambda b: b["source"] == "baseline"
    ),
    Case("unknown item", of("full"), expect=404),
]
CASES = [
    Case(
        "shared rows and the own catalogue",
        STATS,
        check=regions("DE_BERLIN", "PL_WARSAW", "ANN_ONLY", "AT_WIEN", "fr_paris"),
    ),
    Case(
        "another user's catalogue stays hidden",
        STATS,
        who="ben",
        check=regions("DE_BERLIN", "PL_WARSAW", "AT_WIEN", "fr_paris", "BEN_ONLY"),
    ),
    Case("a reader without a catalogue", STATS, who="viewer"),
    Case(
        "an administrator reads everything",
        STATS,
        who="admin",
        check=lambda body: {row["region"] for row in body} >= {*OURS},
    ),
    Case(
        "a row written by another process",
        STATS,
        who="viewer",
        before=one_more,
        check=lambda body: {row["region"]: row["count"] for row in body}["PL_WARSAW"] == 3,
        intended=Intended(
            "costs-stats-are-current",
            "Python keeps the shared counts for an hour in each process and only drops them for "
            "writes that process made itself. Rust keeps them for five seconds.",
            fields=("body", "content-length"),
        ),
    ),
    # Regions.
    Case(
        "sorted by code point",
        REGIONS,
        check=listed("ANN_ONLY", "AT_WIEN", "DE_BERLIN", "PL_WARSAW", "fr_paris"),
    ),
    Case("the regions of another user", REGIONS, who="ben", check=lambda b: "BEN_ONLY" in b and "ANN_ONLY" not in b),
    Case("the regions of everybody", REGIONS, who="admin", check=lambda body: {*body} >= {*OURS}),
    # Categories.
    Case("of one region", f"{CATEGORIES}?{DE}", check=lambda body: body == [" Beton ", "Beton", "Ziegel", "dach"]),
    Case("of a region without any", f"{CATEGORIES}?region=AT_WIEN", check=lambda body: body == []),
    Case("of an unknown region", f"{CATEGORIES}?region=nowhere", check=lambda body: body == []),
    Case("the own ones", f"{CATEGORIES}?region=PL_WARSAW", check=lambda body: body == ["of ann"]),
    Case("the own ones of another user", f"{CATEGORIES}?region=PL_WARSAW", who="ben", check=lambda b: b == ["of ben"]),
    Case("none of them", f"{CATEGORIES}?region=PL_WARSAW", who="viewer", check=lambda body: body == []),
    Case("all of them", f"{CATEGORIES}?region=PL_WARSAW", who="admin", check=lambda b: b == ["of ann", "of ben"]),
    Case("of one catalogue", f"{CATEGORIES}?{OF_ANN}", check=lambda body: body == ["of ann"]),
    Case("of one catalogue and another region", f"{CATEGORIES}?{OF_ANN}&{DE}", check=lambda body: body == []),
    Case("of all regions", CATEGORIES, by="python"),
    Case("of an empty region", f"{CATEGORIES}?region=", by="python"),
    # The tree.
    Case(
        "of one region",
        f"{TREE}?{DE}",
        check=lambda b: [n["name"] for n in b] == ["Beton", "dach", "Ziegel", "__unspecified__"] and b[0]["count"] == 2,
    ),
    Case("top level", f"{TREE}?{DE}&depth=1", check=lambda body: all(node["children"] == [] for node in body)),
    Case("two levels", f"{TREE}?{DE}&depth=2"),
    Case("three levels", f"{TREE}?{DE}&depth=3"),
    Case("no levels", f"{TREE}?{DE}&depth=0", expect=422, by="python"),
    Case("too many levels", f"{TREE}?{DE}&depth=5", expect=422, by="python"),
    Case("no number of levels", f"{TREE}?{DE}&depth=x", expect=422, by="python"),
    Case("below a name", f"{TREE}?{DE}&parent_path=Beton/", check=named("Beton")),
    Case("slashes in front", f"{TREE}?{DE}&parent_path=//W%C3%A4nde", check=lambda body: body == []),
    Case("any second level", f"{TREE}?{DE}&parent_path=Beton//Ortbeton", check=named("Beton")),
    Case("a gap in the path", f"{TREE}?{DE}&parent_path=Beton//Ortbeton/C30", check=lambda body: body == []),
    Case("below nothing given", f"{TREE}?{DE}&parent_path=__unspecified__/Lost", check=named("__unspecified__")),
    Case("below a blank level", f"{TREE}?{DE}&parent_path=%20Beton%20/__unspecified__"),
    Case("below an unknown name", f"{TREE}?{DE}&parent_path=nothing", check=lambda body: body == []),
    Case("a path that is too long", f"{TREE}?{DE}&parent_path=Beton/W%C3%A4nde/Ortbeton/C30%2F37/x"),
    Case("of one catalogue", f"{TREE}?{OF_ANN}", check=named("of ann", "__unspecified__")),
    Case("own items beside the shared ones", f"{TREE}?region=PL_WARSAW"),
    Case("everybody's items", f"{TREE}?region=PL_WARSAW", who="admin"),
    Case("of all regions", TREE, by="python"),
    *(
        case
        for route in (CATEGORIES, TREE)
        for case in (
            Case("a catalogue of somebody else", f"{route}?{OF_BEN}", expect=404),
            Case(
                "a catalogue of somebody else, German",
                f"{route}?{OF_BEN}",
                expect=404,
                headers={"Accept-Language": "de"},
            ),
            Case("a catalogue of somebody else, administrator", f"{route}?{OF_BEN}", who="admin"),
            Case("an unknown catalogue", f"{route}?catalog_id={uuid.uuid4()}", who="admin", expect=404),
            Case("no catalogue id", f"{route}?catalog_id=x", expect=422, by="python"),
        )
    ),
    # Catalogues.
    Case("the own ones, newest first", CATALOGS, check=owned(0, 3)),
    Case("of another user", CATALOGS, who="ben", check=lambda b: len(b) == 1 and b[0]["name"] == "ben"),
    Case("none", CATALOGS, who="viewer", check=lambda body: body == []),
    Case("of everybody", CATALOGS, who="admin", check=lambda body: {row["name"] for row in body} >= {*CATALOGUES}),
    # One item. The first case is also the one for sign-in and timing.
    Case("everything filled", of("full"), check=lambda body: body["buildup_rate"] == "92.68"),
    *(
        Case(name, of(name))
        for name in ITEMS
        if name
        not in ("full", "exponent", "currency of the region", "other spelling of a type", "rate with an exponent")
    ),
    *(
        Case(name, of(name), by="python")
        for name in ("exponent", "currency of the region", "other spelling of a type", "rate with an exponent")
    ),
    Case("the hazard is named", of("hazard"), check=lambda body: body["hazards"] == ["asbestos"]),
    Case("a denied hazard is not", of("no hazard"), check=lambda body: body["hazards"] == []),
    *(
        Case(f"localized: {query}, {header}", of(name, query), headers={"Accept-Language": header} if header else {})
        for name in ("full", "variants")
        for query, header in (
            ("?locale=ro", None),
            ("?locale=BG-bg", "de"),
            ("?locale=fr", "sv"),
            ("?locale=", "xx, it;q=0.2, de;q=0.9"),
            ("", "ja-JP,ja;q=0.9"),
            ("", "ru,fr"),
            ("", "*"),
        )
    ),
    Case("a language name that is too long", of("full", "?locale=abcdefghijk"), expect=422, by="python"),
    Case("no sign-in", of("full"), who=None, by="python"),
    Case("item of the own catalogue", of("of ann")),
    Case("item of somebody else", of("of ben"), expect=404),
    Case("item of somebody else, German", of("of ben"), expect=404, headers={"Accept-Language": "de"}),
    Case("item of somebody else, administrator", of("of ben"), who="admin", expect=404, by="python"),
    Case("unknown item", of("nothing"), expect=404),
    Case("an id in capitals", of("full").upper().replace("/API/V1/COSTS", COSTS), expect=0, by="python"),
    Case("no id", f"{COSTS}/nothing", expect=0, by="python"),
    # How far its rate can be trusted.
    Case("proven", of("full", "/certainty/"), check=lambda b: b["confidence_badge"] == "green" and b["reprice_due"]),
    *(
        Case(f"trust in: {name}", of(name, "/certainty/"))
        for name in ITEMS
        if name not in ("full", "far too old", "rate with an exponent")
    ),
    Case("a price that is far too old", of("far too old", "/certainty/"), by="python"),
    Case("a price with an exponent", of("rate with an exponent", "/certainty/"), by="python"),
    Case("never used", of("variants", "/certainty/"), check=lambda body: body["age_days"] == 999999),
    Case("of somebody else", of("of ben", "/certainty/"), expect=404),
    Case("of the own catalogue", of("of ann", "/certainty/")),
    Case("of somebody else, administrator", of("of ben", "/certainty/"), who="admin"),
    Case("of an unknown item", of("nothing", "/certainty/"), expect=404),
    Case("of no id", f"{COSTS}/nothing/certainty/", expect=0, by="python"),
    # Indices of a region.
    Case("in any case", f"{INDICES}?region=%20de_Berlin%20", check=lambda body: len(body) == 5),
    Case("of a region without any", f"{INDICES}?region=nowhere", check=lambda body: body == []),
    Case("of a blank region", f"{INDICES}?region=%20%20", check=lambda body: body == []),
    Case("no region", INDICES, expect=422, by="python"),
    Case("a region of one letter", f"{INDICES}?region=x", expect=422, by="python"),
    Case("a region that is too long", f"{INDICES}?region={'x' * 65}", expect=422, by="python"),
    # A rate in another region.
    *(
        Case(f"adjust {query}", f"{ADJUST}?{query}")
        for query in (
            f"{DE}&category=concrete&base_rate=0",
            f"{DE}&category=concrete&base_rate=0.00005",
            f"{DE}&category=%20CONCRETE&base_rate=123.4567",
            f"{DE}&category=concrete&base_rate=99.90&subcategory=%20Walls",
            f"{DE}&category=concrete&base_rate=99.90&subcategory=roofs",
            f"{DE}&category=concrete&base_rate=99.90&subcategory=",
            f"{DE}&category=steel&base_rate=10.1",
            f"{DE}&category=timber&base_rate=10.10",
            "region=fr_paris&category=concrete&base_rate=7",
            "region=fr_paris&category=concrete&base_rate=7&subcategory=walls",
            "region=%20%20&category=concrete&base_rate=7",
        )
    ),
    *(
        Case(f"adjust {query}", f"{ADJUST}?{query}", expect=expect, by="python")
        for query, expect in (
            (f"{DE}&category=concrete", 422),
            (f"{DE}&category=concrete&base_rate=-1", 422),
            (f"{DE}&category=concrete&base_rate=x", 422),
            (f"{DE}&category=concrete&base_rate=1e2", 200),
            (f"{DE}&category=c&base_rate=1", 422),
            ("category=concrete&base_rate=1", 422),
            (f"{DE}&category=concrete&base_rate=1&subcategory={'x' * 65}", 422),
        )
    ),
    # Last, because these change what is on file.
    Case(
        "a region written by another process",
        REGIONS,
        before=new_region,
        check=lambda body: "ZZ_NEW" in body,
        intended=Intended(
            "costs-regions-are-current",
            "Python keeps the shared regions for an hour in each process. Rust reads them on every call.",
            fields=("body", "content-length"),
        ),
    ),
    Case("names that differ only in case", f"{TREE}?{OF_BEN}", who="ben", before=alike, by="python"),
    *(
        Case(f"a price list job, {name}", JOB + fixed(f"job {name}"))
        for name in ("running", "done", "stored", "refused", "broken")
    ),
    Case("a price list job of another person", JOB + fixed("job theirs"), expect=404, by="python"),
    Case("a job of another kind", JOB + fixed("job other"), expect=404, by="python"),
    Case("a price list job, no sign-in", JOB + fixed("job done"), who=None, expect=401),
    Case("a price list job, a role without the permission", JOB + fixed("job done"), who="nobody", expect=403),
    *CATALOG_WRITES,
]
CASES += shipped.cases("/api/v1/costs/available-databases/")


# The badges of a list page, and the note that a rate was applied.
BADGES = f"{COSTS}/certainty/batch/"
USAGE = f"{COSTS}/{{item_id}}/record-usage/"
RECORD = f"{COSTS}/{fixed('variants')}/record-usage/"
_APPLIED = {"project_id": "{mine}", "unit_rate_at_use": "1.50"}
RECORDS = {f"POST {USAGE}": True}
BASE = {f"POST {BADGES}": BADGES, f"POST {USAGE}": RECORD}
BODY |= {f"POST {BADGES}": {"ids": [fixed("full")]}, f"POST {USAGE}": _APPLIED | {"project_id": "{project_id}"}}


def badges(name: str, ids: list[str], expect: int = 200, **how) -> Case:  # noqa: ANN003
    return Case(f"badges: {name}", BADGES, method="POST", body={"ids": ids}, expect=expect, leaves={}, **how)


def applied(name: str, body: dict, expect: int = 201, path: str = RECORD, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {"INSERT oe_cost_item_usage": 1} if expect == 201 else {})
    return Case(f"applied: {name}", path, method="POST", body=_APPLIED | body, expect=expect, **how)


CASES += [
    badges("in the order asked", [fixed(name) for name in ("price due soon", "full", "very old")]),
    badges("asked twice", [fixed("full"), fixed("full")], check=lambda body: len(body) == 1),
    badges("unknown ones are dropped", [fixed("nothing"), fixed("full")], check=lambda body: len(body) == 1),
    badges("only unknown ones", [fixed("nothing")], check=lambda body: body == []),
    badges("of the catalogue of somebody else", [fixed("of ben")], check=lambda body: body == []),
    badges("a price with an exponent", [fixed("rate with an exponent")], by="python"),
    badges("none", [], 422, by="python"),
    badges("too many", [fixed("full")] * 201, 422, by="python"),
    badges("no id", ["nothing"], 422, by="python"),
    badges("without sign-in", [fixed("full")], who=None, by="python"),
    applied("a rate", {"context": "tender", "currency_at_use": " chf "}),
    applied("a blank currency", {"currency_at_use": "  "}, check=lambda body: body["currency_at_use"] is None),
    applied("no currency", {"currency_at_use": None, "unit_rate_at_use": 0}),
    applied("more places than the column", {"unit_rate_at_use": "1.000005"}),
    applied("twice", {}, again=201, leaves={"INSERT oe_cost_item_usage": 2}),
    applied("of the catalogue of somebody else", {}, 404, path=f"{COSTS}/{fixed('of ben')}/record-usage/"),
    applied("of an unknown item", {}, 404, path=f"{COSTS}/{fixed('nothing')}/record-usage/"),
    applied("in a project of someone else", {"project_id": "{foreign}"}, 404),
    applied("in an unknown project", {"project_id": fixed("no project")}, 404),
    applied("a rate below zero", {"unit_rate_at_use": -1}, 422, by="python"),
    applied("no number", {"unit_rate_at_use": "x"}, 422, by="python"),
    applied("another context", {"context": "site"}, 422, by="python"),
    applied("a currency too long", {"currency_at_use": "x" * 11}, 422, by="python"),
    applied("by an outsider", {"project_id": "{shared}"}, 404, who="stranger"),
]
ANNS = f"{CATALOGS}{fixed('catalogue of ann')}"
CATALOG_ROUTE = "/api/v1/costs/catalogs/{catalog_id}"
READERS[CATALOG_ROUTE] = Reader(("ann",), refused=404)
BASE = {**globals().get("BASE", {}), CATALOG_ROUTE: ANNS}


def patched(name: str, body: dict[str, object], expect: int = 200, **how: object) -> Case:
    how.setdefault("leaves", {"UPDATE oe_costs_catalog": 1} if expect == 200 else {})
    return Case(f"catalogue {name}", ANNS, method="PATCH", body=body, expect=expect, **how)


CASES += [
    patched("renamed", {"name": "  Mine Ü  ", "description": "neu"}),
    patched("the same again", {"name": "ann", "description": "Notes"}, leaves={}),
    patched("description that is null", {"description": None}, leaves={"UPDATE oe_costs_catalog": 1}),
    patched("its currency with items", {"currency": "chf"}, 409, by="python"),
    patched("its own currency", {"currency": "eur"}, leaves={}),
    patched("a name in use", {"name": "BEN"}, 409, by="python"),
    patched("a name of null", {"name": None}, 500, by="python"),
    patched("of another person", {"name": "x"}, 404, who="ben", by="python"),
    patched("as administrator", {"description": "seen"}, who="admin"),
    patched("as viewer", {"name": "x"}, 403, who="viewer"),
]


# New items, sent in full or taken from a line of a bill.
FROM_LINE = f"{COSTS}/from-boq-position/{{position_id}}/"
_NEW = {"code": " NEW 1 ", "unit": " m2 ", "rate": "12.50", "currency": "EUR"}
RECORDS |= {f"POST {FROM_LINE}": True}
BASE |= {f"POST {FROM_LINE}": f"{COSTS}/from-boq-position/{{position_id_shared}}/"}
BODY |= {f"POST {COSTS}/": _NEW, f"POST {FROM_LINE}": {}}
_ADDED = {
    "INSERT oe_costs_item": 1,
    "INSERT oe_integrations_delivery": 1,
    "UPDATE oe_integrations_delivery": 1,
}
_FROM_LINE = _ADDED | {"INSERT oe_cost_item_resource": 1}
_FULL = {
    "description": " Stahl\u00adbeton ",
    "descriptions": {"en": "Concrete", "de": "Beton"},
    "rate": 1.005,
    "currency": " chf ",
    "source": "manual",
    "classification": {"resource_type": "material", "din276": "330"},
    "components": [{"name": "Beton", "factor": 1.5, "unit_rate": "10"}, {"name": "Lohn", "cost": 7, "quantity": ""}],
    "tags": [" a ", ""],
    "region": "DE_BERLIN",
    "mass_per_unit": 44.7,
    "mass_basis": " Tonne ",
    "metadata": {"b": 1, "a": {"z": None}},
    "x": 1,
}


def new_item(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", _ADDED if expect == 201 else {})
    return Case(f"new item: {name}", f"{COSTS}/", method="POST", body=_NEW | body, expect=expect, **how)


def from_line(name: str, body: dict | None = None, expect: int = 201, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", _FROM_LINE if expect == 201 else {})
    path = f"{COSTS}/from-boq-position/{fixed(f'line {name}')}/"
    return Case(
        f"from the line {name}: {sorted(body or {})}", path, method="POST", body=body or {}, expect=expect, **how
    )


CASES += [
    new_item("no more than needed", {}, check=lambda body: (body["code"], body["unit"]) == ("NEW 1", "m2")),
    new_item("everything", _FULL, check=lambda body: body["buildup_rate"] == "22.00" and body["mass_basis"] == "t"),
    new_item("in the own catalogue", {"currency": " ", "catalog_id": fixed("catalogue of ann")},
             check=lambda body: body["currency"] == "EUR"),
    new_item("in the catalogue of somebody else", {"catalog_id": fixed("catalogue of ben")}, 404),
    new_item("in the catalogue of somebody else, administrator", {"catalog_id": fixed("catalogue of ben")},
             who="admin"),
    new_item("in no catalogue there is", {"catalog_id": fixed("nothing")}, 404),
    new_item("no currency at all", {"currency": ""}),
    new_item("the currency of its region", {"currency": "", "region": "DE_BERLIN"}, by="python"),
    new_item("a code that is taken", {"code": "ITEM full", "region": "DE_BERLIN"}, 0, leaves=None),
    new_item("twice", {}, again=409),
    new_item("a rate below zero", {"rate": "-1"}, 422, by="python"),
    new_item("a rate beyond reason", {"rate": "1000000000000001"}, 422, by="python"),
    new_item("a blank code", {"code": " "}, 422, by="python"),
    new_item("two words for one quantity", {"components": [{"factor": 1, "quantity": 2}]}, 422, by="python"),
    new_item("another spelling of the kind", {"classification": {"resource_type": "Labour"}}, 0, by="python",
             leaves=None),
    new_item("a mass in another unit", {"mass_basis": "lb"}, 422, by="python"),
    new_item("by a viewer", {}, 403, who="viewer"),
    from_line("priced", check=lambda body: (body["region"], body["buildup_rate"]) == ("DE_BERLIN", "103.43")),
    from_line("priced", {"code": " S-1 ", "region": " MINE ", "catalog_id": fixed("catalogue of ann")}),
    from_line("priced", {"catalog_id": fixed("catalogue of ben")}, 404),
    from_line("priced", again=409),
    from_line("plain", leaves=_ADDED, check=lambda body: (body["currency"], body["rate"], body["region"]) == ("CHF", "0", "CUSTOM")),
    from_line("section", expect=422),
    from_line("below zero", expect=422),
    from_line("theirs", expect=404),
    from_line("theirs", {"code": "S-2"}, expect=404, headers={"Accept-Language": "de"}),
    from_line("nowhere", expect=404),
    from_line("priced", expect=403, who="viewer"),
]  # fmt: skip
