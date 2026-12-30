"""Carbon: the generated rows and cases, long lists, the stage filter, and the reports."""

import json
import re
from dataclasses import replace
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
TOTALS = OF + "totals"
TARGET = ROWS["oe_carbon_target"][0]["id"]
PROGRESS = ROOT + f"targets/{TARGET}/progress"
DASHBOARD = ROOT + "dashboard?project_id={shared}"
EPD = ROOT + "epd"
OWN_EPD = "6f1c0d0e-0000-4000-8000-000000000001"
SHARED_EPD = "6f1c0d0e-0000-4000-8000-000000000002"
LIMITS = ROOT + "limits"
ACTIVITIES = ROOT + "company/activities"
#: An inventory of the shared project with nothing booked on it.
BARE = "6f1c0d0e-0000-4000-8000-000000000003"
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


#: The generated cases take the id of an entry for the one of its inventory.
ENTRIES = (
    "list_embodied:",
    "list_life_cycle_cost:",
    "list_operational_carbon:",
    "list_scope1:",
    "list_scope2:",
    "list_scope3:",
)
UUID = "[0-9a-f]{8}-[0-9a-f-]{27}"


def of_the_inventory(case: Case) -> Case:
    if case.expect != 200 or not case.name.startswith(ENTRIES):
        return case
    return replace(case, path=re.sub(f"inventories/{UUID}/", f"inventories/{INVENTORY}/", case.path))


async def seed(world: World) -> None:
    # Python sorts company reports by year alone, so two of one year come in no fixed order.
    for at, row in enumerate(ROWS["oe_carbon_company_report"]):
        row["reporting_year"] = 2000 + at
    for at, row in enumerate(ROWS["oe_carbon_inventory"][:3]):
        row["status"] = ("current", "baseline", "draft")[at]
        stored = {"total": "1.250000", "embodied_a1a5": "12.500000", "operational": "3"}
        row["totals"] = json.dumps(stored if at else stored | {"total": "0.750000"})
    ROWS["oe_carbon_target"][0] |= {"baseline_value": {"decimal": "3"}, "target_value": {"decimal": "1"}}
    await put(world, ROWS)
    await world.add(
        "oe_carbon_inventory",
        id=BARE,
        project_id=world.projects["shared"],
        name="Nothing booked",
        scope="cradle_to_gate",
        status="draft",
        created_at=datetime(2020, 1, 1, tzinfo=UTC),
    )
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
    for i, (source, tenant) in enumerate((("oekobaudat", None), ("custom", "ann"), ("custom", "ben"))):
        row = {"id": {None: SHARED_EPD, "ann": OWN_EPD}[tenant]} if tenant != "ben" else {}
        await world.add(
            "oe_carbon_epd_record",
            epd_id=f"EPD-{i}",
            source=source,
            tenant_id=None if tenant is None else world.people[tenant],
            material_class="concrete",
            product_name=f"Beton C{i} über",
            region="DE",
            declared_unit="m3",
            gwp_a1a3=Decimal("241.5"),
            gwp_a4=Decimal(0) if i else None,
            validity_until=date(2030, 1, 1) if i else None,
            created_at=start + timedelta(days=i),
            **row,
        )
    for i, (who, status) in enumerate((("ann", "confirmed"), ("ann", "suggested"), ("ben", "confirmed"))):
        await world.add(
            "oe_carbon_company_activity",
            reporting_year=2030,
            scope=1 + i % 2,
            category="office",
            description=f"Heating {i}",
            activity_amount=Decimal("100.5"),
            activity_unit="kWh",
            emission_factor=Decimal("0.201"),
            factor_source="",
            co2e_kg=Decimal("20.2005"),
            energy_kwh=Decimal("100.5"),
            renewable_share_pct=Decimal(0),
            data_quality="calculated",
            source_module="manual",
            status=status,
            confidence=None if i else Decimal("0.9"),
            project_id=None if i else world.projects["shared"],
            created_by=world.people[who],
            created_at=start + timedelta(days=i),
        )


def years(*wanted: int) -> object:
    return lambda body: (
        [row["reporting_year"] for row in body["items"] if row["reporting_year"] >= 2040] == list(wanted)
    )


EMPTY = [
    Case("no factors", ROOT + "material-factors", check=lambda body: body == []),
    Case("no company reports", COMPANY, check=lambda body: body["total"] == 0),
]

BASE = {
    # Everybody reads a shared declaration, so the role cases ask for one.
    "/api/v1/carbon/epd/{epd_id}": EPD + "/" + SHARED_EPD,
    "/api/v1/carbon/limits": LIMITS + "?country=DK&building_type=new_building_over_150m2&on_date=2026-01-01",
    "/api/v1/carbon/company/activities": ACTIVITIES + "?year=2030",
}


def own_and_shared(body: list) -> bool:
    custom = [row["id"] for row in body if row["source"] == "custom" and row["id"] == OWN_EPD]
    return custom == [OWN_EPD] and len(body) >= 2 and "Beton C2 über" not in [row["product_name"] for row in body]


COMPUTED = [
    Case("totals of an inventory", TOTALS, check=lambda body: len(body["basis"]) == 10 and body["total"] != "0"),
    Case(
        "totals of an empty inventory",
        ROOT + f"inventories/{BARE}/totals",
        check=lambda body: body["total"] == "0" and body["embodied_a1a5"] == "0",
    ),
    Case("totals, foreign", TOTALS, who="stranger", expect=404, by="python"),
    Case("progress of a target", PROGRESS, check=lambda body: body["progress_pct"] > 0),
    Case("progress on a day", PROGRESS + "?as_of_date=2026-05-01", check=lambda body: body["as_of_date"] is not None),
    Case("progress, foreign", PROGRESS, who="stranger", expect=404, by="python"),
    Case("dashboard", DASHBOARD, check=lambda body: body["inventory_count"] > 2 and body["total_kg"] != "0"),
    Case("declarations, own and shared", EPD, check=lambda body: own_and_shared(body)),
    Case("declarations of one class", EPD + "?material_class=concrete&region=DE&limit=1&offset=1"),
    Case("own declaration", EPD + "/" + OWN_EPD, check=lambda body: body["source"] == "custom"),
    Case("declaration of another tenant", EPD + "/" + OWN_EPD, who="ben", expect=404, by="python"),
    Case("a limit in force", BASE["/api/v1/carbon/limits"], check=lambda body: body["limit"] == "7.1"),
    Case("a limit of an earlier day", LIMITS + "?country=dk&building_type=new_building_over_150m2&on_date=2024-06-30"),
    Case("a limit today", LIMITS + "?country=FR&building_type=single_family_house"),
    Case("no limit", LIMITS + "?country=ZZ&building_type=x", check=lambda body: body["limit"] is None),
    Case("templates", ROOT + "company/templates", check=lambda body: "esrs_e1" in body),
    Case("own activities", ACTIVITIES + "?year=2030", check=lambda body: body["total"] == 2),
    Case("every activity", ACTIVITIES + "?year=2030", who="admin", check=lambda body: body["total"] == 3),
    Case("confirmed activities, a page", ACTIVITIES + "?year=2030&status=confirmed&limit=1&offset=1", who="admin"),
]

CASES = [
    *COMPUTED,
    *(of_the_inventory(case) for case in WRITTEN if not case.path.endswith(ODD)),
    *(Case(f"stage left to Python: {query}", f"{EMBODIED}?{query}", expect=400, by="python") for query in ODD),
    Case("stage in capitals", EMBODIED + "?stage=A4", by="python"),
    Case("one stage, a page", EMBODIED + "?stage=a4&limit=50&offset=10", check=lambda body: len(body) == 50),
    Case("largest page of entries", EMBODIED + "?limit=2000", check=lambda body: len(body) >= 600),
    Case("sustainability reports", REPORTS, check=lambda body: len(body) == 3 and body[2]["narrative"] == "Über alles"),
    Case("sustainability reports, foreign", ROOT + "reports?project_id={foreign}", who="stranger", expect=404),
    Case("own company reports", COMPANY, check=years(2041, 2040)),
    Case("every company report", COMPANY, who="admin", check=years(2042, 2041, 2040)),
]

LARGE = [TOTALS, DASHBOARD, EMBODIED + "?limit=2000", EMBODIED + "?stage=a4&limit=500&offset=100"]
