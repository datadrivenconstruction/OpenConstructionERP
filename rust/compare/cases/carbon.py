"""Carbon: the generated rows and cases, long lists, the stage filter, and the reports."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from generated.carbon import CASES as WRITTEN
from generated.carbon import ROWS
from kit import Case, World, put

TABLES = [
    "oe_carbon_report",
    "oe_carbon_target",
    "oe_carbon_company_report",
    "oe_carbon_scope1_entry",
    "oe_carbon_scope2_entry",
    "oe_carbon_scope3_entry",
    "oe_carbon_operational_entry",
    "oe_carbon_lcc_entry",
    "oe_carbon_embodied_entry",
    "oe_carbon_material_factor",
    "oe_carbon_epd_record",
    "oe_carbon_inventory",
]
ROOT = "/api/v1/carbon/"
INVENTORY = ROWS["oe_carbon_inventory"][0]["id"]
OF = ROOT + f"inventories/{INVENTORY}/"
EMBODIED = OF + "embodied"
REPORTS = ROOT + "reports?project_id={shared}"
COMPANY = ROOT + "company/reports"
#: Spellings of a stage that only Python reads or refuses.
ODD = ("stage=%C3%BC", "stage=no%20such%20text", "stage=%25", "stage=")


_BULK = """
INSERT INTO oe_carbon_embodied_entry
    (id, inventory_id, description, quantity, unit, factor_value_used, carbon_kg, stage, source, created_at, updated_at)
SELECT gen_random_uuid()::text, $1, 'Wall ' || lpad(i::text, 5, '0'), 12.5, 'm3', 0.000001, 0,
       (ARRAY['a1a3', 'a4', 'c2'])[1 + i % 3], 'manual', $2::timestamptz + i * interval '1 second',
       $2::timestamptz + i * interval '1 second'
FROM generate_series(0, $3::int - 1) AS i
"""


async def seed(world: World) -> None:
    await put(world, ROWS)
    start = datetime(2025, 1, 1, tzinfo=UTC)
    # One statement for them all: a row at a time does not fit the time of the run.
    await world.db.execute(_BULK, INVENTORY, start, min(max(world.scale, 600), 20000))
    for i in range(3):
        await world.add(
            "oe_carbon_report",
            project_id=world.projects["shared"],
            inventory_id=INVENTORY if i else None,
            period_start=date(2025, 1, 1),
            period_end=date(2025, 12, 31),
            framework="gri",
            narrative=None if i else "Über alles",
            generated_at=date(2026, 1, i + 1) if i else None,
            created_at=start + timedelta(days=i),
        )
    for i, who in enumerate(("ann", "ann", "ben")):
        await world.add(
            "oe_carbon_company_report",
            reporting_year=2040 + i,
            template="vsme",
            company_name=f"Company {i}",
            net_revenue=Decimal("1000.50"),
            currency="EUR",
            status="draft",
            created_by=world.people[who],
        )


def years(*wanted: int) -> object:
    return lambda body: [row["reporting_year"] for row in body["items"] if row["reporting_year"] >= 2040] == list(wanted)


EMPTY = [
    Case("no factors", ROOT + "material-factors", check=lambda body: body == []),
    Case("no company reports", COMPANY, check=lambda body: body["total"] == 0),
]

CASES = [
    *(case for case in WRITTEN if not case.path.endswith(ODD)),
    *(Case(f"stage left to Python: {query}", f"{EMBODIED}?{query}", expect=400, by="python") for query in ODD),
    Case("stage in capitals", EMBODIED + "?stage=A4", by="python"),
    Case("one stage, a page", EMBODIED + "?stage=a4&limit=50&offset=10", check=lambda body: len(body) == 50),
    Case("largest page of entries", EMBODIED + "?limit=2000", check=lambda body: len(body) >= 600),
    Case("sustainability reports", REPORTS, check=lambda body: len(body) == 3 and body[2]["narrative"] == "Über alles"),
    Case("sustainability reports, foreign", ROOT + "reports?project_id={foreign}", who="stranger", expect=404),
    Case("own company reports", COMPANY, check=years(2041, 2040)),
    Case("every company report", COMPANY, who="admin", check=years(2042, 2041, 2040)),
]

LARGE = [EMBODIED + "?limit=2000", EMBODIED + "?stage=a4&limit=500&offset=100"]
