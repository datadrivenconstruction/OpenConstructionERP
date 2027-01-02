"""Carbon: the generated rows and cases, long lists, the stage filter, the reports, and the writes."""

import json
import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.carbon import CASES as WRITTEN
from generated.carbon import ROWS
from kit import (
    UNKNOWN,
    Case,
    Reader,
    World,
    as_sent,
    put,
)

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
    "oe_equipment_fuel_log",
    "oe_equipment_rental",
    "oe_equipment_equipment",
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
COMPARING = "6f1c0d0e-0000-4000-8000-000000000004"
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


#: Rust refuses an inventory that is not there with Python's words.
REFUSED = ("get_inventory: a row of a foreign project", "get_inventory: an unknown id") + tuple(
    f"{name} an unknown id" for name in ENTRIES
)


def of_the_inventory(case: Case) -> Case:
    if case.name in REFUSED:
        return replace(case, by="rust")
    if case.expect != 200 or not case.name.startswith(ENTRIES):
        return case
    return replace(case, path=re.sub(f"inventories/{UUID}/", f"inventories/{INVENTORY}/", case.path))


#: The record of each project: one id for every table, each under the name its route has in the path.
RECORD = {
    project: f"ca4b0000-0000-4000-8000-00000000000{number}"
    for number, project in enumerate(("own", "shared", "company", "foreign", "archived"), 1)
}
NAMES = ("inventory_id", "target_id", "report_id", "entry_id")
#: An inventory and a line with ids no other table has, for the routes that copy their record to another project.
BOOKABLE = {project: id[:-3] + "1" + id[-2:] for project, id in RECORD.items()}
LINES = {project: id[:-3] + "2" + id[-2:] for project, id in RECORD.items()}
APART = {"bookable_id": BOOKABLE, "line_id": LINES}
FROZEN = "ca4b0000-0000-4000-8000-000000000010"
FACTOR = "ca4b0000-0000-4000-8000-000000000020"
MANAGERS_EPD = "ca4b0000-0000-4000-8000-000000000030"
BENS_EPD = "ca4b0000-0000-4000-8000-000000000031"
MANAGERS_ACTIVITY = "ca4b0000-0000-4000-8000-000000000040"
ANNS_ACTIVITY = "ca4b0000-0000-4000-8000-000000000041"


async def records(world: World) -> None:
    day = date(2026, 1, 1)
    early = datetime(2019, 1, 1, tzinfo=UTC)
    for project, id in RECORD.items():
        of = {"project_id": world.projects[project], "created_at": early, "updated_at": early}
        await world.add(
            "oe_carbon_inventory",
            id=id,
            name="To write",
            scope="cradle_to_gate",
            status="draft",
            totals="{}",
            metadata='{"keep": "x", "b": 1}',
            **of,
        )
        await world.add(
            "oe_carbon_target",
            id=id,
            name="To write",
            target_type="absolute",
            baseline_value=Decimal(10),
            target_value=Decimal(5),
            baseline_year=2020,
            target_year=2030,
            scope_set='["scope1"]',
            status="active",
            metadata='{"keep": "x", "b": 1}',
            **of,
        )
        await world.add(
            "oe_carbon_report",
            id=id,
            period_start=day,
            period_end=day,
            framework="gri",
            totals="{}",
            metadata='{"keep": "x", "b": 1}',
            **of,
        )
        entry = {"id": id, "inventory_id": id, "metadata": "{}"}
        await world.fill("oe_carbon_embodied_entry", stage="a1a3", source="manual", unit="kg", **entry)
        await world.fill("oe_carbon_scope1_entry", fuel_type="diesel", source="manual", **entry)
        await world.fill("oe_carbon_scope2_entry", energy_type="grid_electricity", **entry)
        await world.fill("oe_carbon_scope3_entry", category="waste", **entry)
        await world.fill("oe_carbon_operational_entry", stage="b6", status="draft", **entry)
        await world.fill("oe_carbon_lcc_entry", currency="EUR", status="draft", **entry)
    await world.add(
        "oe_carbon_inventory",
        id=FROZEN,
        project_id=world.projects["shared"],
        name="Frozen",
        scope="cradle_to_gate",
        status="archived",
        totals="{}",
        metadata="{}",
        created_at=early + timedelta(days=1),
    )
    await world.add(
        "oe_carbon_material_factor",
        id=FACTOR,
        unit_for_factor="kg",
        region="AT",
        confidence="low",
        manual_override_factor=Decimal("1.5"),
        metadata='{"keep": "x", "b": 1}',
        created_at=early,
    )
    for id, who in ((MANAGERS_EPD, "manager"), (BENS_EPD, "ben")):
        await world.add(
            "oe_carbon_epd_record",
            id=id,
            epd_id=f"OWN-{who}",
            source="custom",
            tenant_id=world.people[who],
            material_class="timber",
            product_name="Holz",
            region="AT",
            declared_unit="m3",
            gwp_a1a3=Decimal(1),
            metadata='{"keep": "x", "b": 1}',
            created_at=early,
        )
    for id, who in ((MANAGERS_ACTIVITY, "manager"), (ANNS_ACTIVITY, "ann")):
        await world.fill(
            "oe_carbon_company_activity",
            id=id,
            reporting_year=2031,
            scope=1,
            category="office",
            activity_unit="kWh",
            data_quality="calculated",
            source_module="manual",
            status="confirmed",
            created_by=world.people[who],
        )


#: What the names stood for before the cases of this module, which other modules use too.
_BEFORE: dict[str, str | None] = {}


async def arrive(world: World) -> None:
    for project, id in RECORD.items():
        own = {name: ids[project] for name, ids in APART.items()}
        for name, value in (dict.fromkeys(NAMES, id) | own).items():
            key = f"{name}_{project}"
            _BEFORE[key] = world.objects.get(key)
            world.objects[key] = value


async def leave(world: World) -> None:
    for key, id in _BEFORE.items():
        if id is None:
            world.objects.pop(key, None)
        else:
            world.objects[key] = id


async def comparisons(world: World) -> None:
    """A kind of material of its own: products of everybody, of ann and of ben, and entries that use one."""
    start = datetime(2018, 1, 1, tzinfo=UTC)
    await world.add(
        "oe_carbon_inventory", id=COMPARING, project_id=world.projects["shared"], name="To compare",
        scope="cradle_to_gate", status="draft", created_at=start.replace(day=2),
    )  # fmt: skip
    products = (
        ("used", "ice", None, "0.300000"),
        ("lighter", "ice", None, "0.170000"),
        ("heavier", "ec3", None, "0.700001"),
        ("nothing", "ice", None, "0"),
        ("twin", "ice", None, "0.170000"),
        ("ann", "custom", "ann", "-0.250000"),
        ("ben", "custom", "ben", "0.100000"),
        ("nobody", "custom", None, "0.200000"),
    )
    for at, (name, source, who, weight) in enumerate(products):
        made = await world.add(
            "oe_carbon_epd_record", epd_id=f"CMP-{name}", source=source, tenant_id=who and world.people[who],
            material_class="comparison", product_name=name, region="", declared_unit="kg",
            gwp_a1a3=Decimal(weight), created_at=start + timedelta(days=at),
        )  # fmt: skip
        if name == "used":
            used = made
    factors = {
        name: await world.add(
            "oe_carbon_material_factor", epd_id=epd, unit_for_factor="kg", region="", confidence="low",
            created_at=start + timedelta(seconds=at),
        )
        for at, (name, epd) in enumerate((("declared", used), ("undeclared", None)))
    }  # fmt: skip
    for name, factor, value, carbon in (
        ("even", "declared", "0.300000", "4500"),
        ("uneven", "declared", "0.300700", "1000.123457"),
        ("weightless", "declared", "0.300000", "0"),
        ("unfactored", "declared", "0", "12.5"),
        ("undeclared", "undeclared", "0.3", "3"),
        ("bare", None, "0.3", "3"),
    ):
        world.objects[f"compare_{name}"] = await world.add(
            "oe_carbon_embodied_entry", inventory_id=COMPARING, factor_id=factor and factors[factor], stage="c2",
            description=name, source="manual", unit="kg", quantity=Decimal(1), factor_value_used=Decimal(value),
            carbon_kg=Decimal(carbon), created_at=start,
        )  # fmt: skip


WHOLE = "6f1c0d0e-0000-4000-8000-000000000006"
WHOLE_LIFE = ROOT + f"inventories/{WHOLE}/whole-life"
BALANCE = ROOT + "company/energy-balance"


async def lived(world: World) -> None:
    """One inventory with every kind of line and a model to cover, and readings of two sites in a year of their own."""
    start = datetime(2017, 1, 1, tzinfo=UTC)
    of = {"created_at": start, "updated_at": start}
    await world.add(
        "oe_carbon_inventory", id=WHOLE, project_id=world.projects["company"], name="Whole life",
        scope="cradle_to_grave", status="draft", totals="{}", metadata="{}", **of,
    )  # fmt: skip
    model = await world.fill("oe_bim_model", project_id=world.projects["company"])
    elements = [await world.fill("oe_bim_element", model_id=model, stable_id=f"el-{i}") for i in range(3)]
    for element, stage, carbon in ((elements[0], "a1a3", "100.5"), (elements[0], "b4", "7"), (None, "d", "-3")):
        await world.fill(
            "oe_carbon_embodied_entry", inventory_id=WHOLE, element_id=element, stage=stage,
            carbon_kg=Decimal(carbon), source="manual", unit="kg", metadata="{}",
        )  # fmt: skip
    await world.fill(
        "oe_carbon_operational_entry", inventory_id=WHOLE, element_id=elements[1], carbon_kg=Decimal("2500.25"),
        study_period_years=50, metadata="{}",
    )  # fmt: skip
    for at, (currency, period) in enumerate((("EUR", 30), ("CHF", 70))):
        await world.fill(
            "oe_carbon_lcc_entry", inventory_id=WHOLE, element_id=elements[at], currency=currency,
            capex=Decimal("1000.5"), opex_pv=Decimal(200), replacement_pv=Decimal(0), eol_pv=Decimal("10.25"),
 whole_life_cost=Decimal("1209.25"), study_period_years=period,
            metadata="{}", created_at=start + timedelta(days=at),
        )  # fmt: skip
    readings = (
        ("ann", "confirmed", "shared", "diesel", "2031-02", "10", "L"),
        ("ann", "confirmed", "shared", "electricity", "2031-01", "100.5", "kWh"),
        ("ann", "confirmed", "shared", "electricity", "2031-02", "0", "kWh"),
        ("ann", "confirmed", "own", "natural_gas", "", "5", "kWh"),
        ("ann", "confirmed", None, "electricity", "2031-01", "7.25", "kWh"),
        ("ann", "confirmed", None, "", "2031-01", "9", "kWh"),
        ("ann", "suggested", "shared", "diesel", "2031-03", "11", "L"),
        ("ben", "confirmed", "shared", "heating_oil", "2031-01", "12", "L"),
    )
    for at, (who, status, project, carrier, period, amount, unit) in enumerate(readings):
        await world.fill(
            "oe_carbon_company_activity", reporting_year=2031, status=status, carrier=carrier, period=period,
            activity_amount=Decimal(amount), activity_unit=unit, energy_kwh=Decimal(amount) * 2,
            co2e_kg=Decimal(amount) / 4, project_id=project and world.projects[project],
            created_by=world.people[who], created_at=datetime(2031, 1, 1, tzinfo=UTC) + timedelta(days=at),
        )  # fmt: skip


async def fills(world: World) -> None:
    """A machine rented to the shared project and one to a foreign one, and what both were filled with."""
    for project, code in (("shared", "C-1"), ("foreign", "C-2")):
        machine = await world.fill("oe_equipment_equipment", code=code)
        for _ in range(2):
            await world.fill("oe_equipment_rental", equipment_id=machine, project_id=world.projects[project])
        burnt = (
            ("diesel", "10.5", "2029-01-05"),
            ("Petrol", "4", "2029-02-01T08:00:00"),
            ("coal", "1.25", "2029-03-31T23:00:00"),
            ("diesel", "0", "2029-02-02"),
            ("lpg", "7", "2029-04-01"),
        )
        for fuel, litres, at in burnt:
            await world.fill(
                "oe_equipment_fuel_log", equipment_id=machine, fuel_type=fuel, fuel_liters=Decimal(litres), logged_at=at
            )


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
    await records(world)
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
    await comparisons(world)
    await analysed(world)
    await lived(world)
    await fills(world)
    await booking(world)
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
    "/api/v1/carbon/inventories/{inventory_id}/whole-life": OF + "whole-life",
    "/api/v1/carbon/company/energy-balance": ROOT + "company/energy-balance?year=2031",
    "/api/v1/carbon/grid-factor": ROOT + "grid-factor?country_code=DE&year=2023",
    "/api/v1/carbon/company/branch-report": ROOT + "company/branch-report?year=2031",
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
    Case("totals, foreign", TOTALS, who="stranger", expect=404),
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

# The writes.

ONE_EPD = ROOT + "epd/{epd_id}"
FACTORS = ROOT + "material-factors"
ONE_FACTOR = FACTORS + "/{factor_id}"
INVENTORIES = ROOT + "inventories"
ONE_INVENTORY = INVENTORIES + "/{inventory_id}"
TARGETS = ROOT + "targets"
ONE_TARGET = TARGETS + "/{target_id}"
ALL_REPORTS = ROOT + "reports"
ONE_REPORT = ALL_REPORTS + "/{report_id}"
ENTRY_ROOTS = (
    ("embodied", "oe_carbon_embodied_entry"),
    ("scope1", "oe_carbon_scope1_entry"),
    ("scope2", "oe_carbon_scope2_entry"),
    ("scope3", "oe_carbon_scope3_entry"),
    ("operational-carbon", "oe_carbon_operational_entry"),
    ("life-cycle-cost", "oe_carbon_lcc_entry"),
)
ONE_ACTIVITY = ACTIVITIES + "/{activity_id}"

_PERIOD = {"inventory_id": "{inventory_id}", "period_start": "2026-01-01", "period_end": "2026-03-31"}
_NEW_EPD = {"epd_id": "NEW-1", "material_class": "steel", "product_name": "Stahl"}
_NEW_TARGET = {"project_id": "{project_id}"}
_NEW_REPORT = {"project_id": "{project_id}", "period_start": "2026-01-01", "period_end": "2026-12-31"}

BODY = {
    f"POST {EPD}": _NEW_EPD,
    f"PATCH {ONE_EPD}": {"product_name": "neu"},
    f"POST {FACTORS}": {},
    f"PATCH {ONE_FACTOR}": {"region": "CH"},
    f"POST {INVENTORIES}": {"project_id": "{project_id}"},
    f"PATCH {ONE_INVENTORY}": {"name": "neu"},
    f"POST {TARGETS}": _NEW_TARGET,
    f"PATCH {ONE_TARGET}": {"name": "neu"},
    f"POST {ALL_REPORTS}": _NEW_REPORT,
    f"PATCH {ONE_REPORT}": {"narrative": "neu"},
    f"POST {ONE_INVENTORY}/embodied": {"inventory_id": "{bookable_id}"},
    f"POST {ONE_INVENTORY}/embodied/bulk": {"entries": []},
    f"PATCH {ROOT}embodied/{{entry_id}}": {"description": "neu"},
    f"POST {ROOT}scope1": _PERIOD,
    f"POST {ROOT}scope2": _PERIOD,
    f"POST {ROOT}scope3": _PERIOD,
    f"PATCH {ROOT}scope1/{{entry_id}}": {"data_quality": "measured"},
    f"PATCH {ROOT}scope2/{{entry_id}}": {"data_quality": "measured"},
    f"PATCH {ROOT}scope3/{{entry_id}}": {"data_quality": "measured"},
    f"POST {ACTIVITIES}": {"reporting_year": 2030, "scope": 1, "activity_amount": "1", "emission_factor": "2"},
    f"POST {ONE_ACTIVITY}/confirm": {"period": "2032-02"},
    f"POST {ONE_INVENTORY}/assign-boq-position": {
        "boq_position_id": "ca4b0000-0000-4000-8000-000000000001",
        "material_factor_id": "ca4b0000-0000-4000-8000-000000000071",
        "quantity": "2",
        "quantity_unit": "kg",
    },
}
CONFIRMED = ("operational-carbon", "life-cycle-cost")
RECORDS = {
    **{f"{method} {path}": True for path in (ONE_INVENTORY, ONE_TARGET, ONE_REPORT) for method in ("PATCH", "DELETE")},
    **{f"DELETE {ROOT}{root}/{{entry_id}}": True for root, _ in ENTRY_ROOTS},
    **{f"PATCH {ROOT}{root}/{{entry_id}}": True for root in ("embodied", "scope1", "scope2", "scope3")},
    **{f"POST {ROOT}{root}": True for root in ("scope1", "scope2", "scope3")},
    **{f"POST {ROOT}{root}/{{entry_id}}/confirm": True for root in CONFIRMED},
    f"POST {ONE_INVENTORY}/embodied": "bookable_id",
    f"POST {ONE_INVENTORY}/embodied/bulk": "bookable_id",
    f"POST {ONE_INVENTORY}/assign-boq-position": "bookable_id",
    f"PATCH {ROOT}embodied/{{entry_id}}": "line_id",
}
BASE |= {
    f"PATCH {ONE_FACTOR}": f"{FACTORS}/{FACTOR}",
    f"DELETE {ONE_FACTOR}": f"{FACTORS}/{FACTOR}",
    f"DELETE {ONE_ACTIVITY}": f"{ACTIVITIES}/{MANAGERS_ACTIVITY}",
}
READERS = {
    f"DELETE {ONE_ACTIVITY}": Reader(("manager",), refused=404, by="rust"),
    f"POST {ONE_ACTIVITY}/confirm": Reader(("manager",), refused=404),
}
GERMAN = {"Accept-Language": "de"}
BASE |= {f"POST {ONE_ACTIVITY}/confirm": f"{ACTIVITIES}/ca4b0000-0000-4000-8000-000000000073/confirm"}


def post(name: str, path: str, body: dict[str, Any], table: str, expect: int = 201, **how: Any) -> Case:
    leaves = {f"INSERT {table}": 1} if expect == 201 else {}
    return Case(name, path, method="POST", body=body, expect=expect, **{"leaves": leaves, **how})


def patch(name: str, path: str, body: dict[str, Any], table: str, expect: int = 200, **how: Any) -> Case:
    leaves = {f"UPDATE {table}": 1} if expect == 200 else {}
    return Case(name, path, method="PATCH", body=body, expect=expect, **{"leaves": leaves, **how})


def delete(name: str, path: str, table: str, expect: int = 204, **how: Any) -> Case:
    leaves = {f"DELETE {table}": 1} if expect == 204 else {}
    how.setdefault("who", "manager")
    return Case(name, path, method="DELETE", expect=expect, **{"leaves": leaves, **how})


def removed(root: str, id: str, table: str, **how: Any) -> list[Case]:
    one = f"{root}/{id}"
    return [
        delete(f"{table}: deleted", one, table, **how),
        delete(f"{table}: deleted twice", one, table, again=404, **how),
        delete(f"{table}: deleted at once", one, table, together=3, statuses=(204, 404), **how),
        delete(f"{table}: unknown", f"{root}/{UNKNOWN}", table, 404),
        delete(f"{table}: unknown, German", f"{root}/{UNKNOWN}", table, 404, headers=GERMAN),
        delete(f"{table}: not an id", f"{root}/nothing", table, 0, by="python"),
    ]


def altered(
    root: str,
    id: str,
    table: str,
    full: dict[str, Any],
    cleared: dict[str, Any],
    bad: dict[str, Any],
    holed: dict[str, Any],
    **how: Any,
) -> list[Case]:
    """What every change is asked. `full` names every field, `holed` sends a null no column takes."""
    one = f"{root}/{id}"
    # A key that is new would stand in another place for the one who comes second.
    known = {**full, "metadata": {"b": "neu"}} if "metadata" in full else full
    return [
        patch(f"{table}: every field", one, full, table, **how),
        patch(f"{table}: the same twice", one, full, table, again=200, leaves={f"UPDATE {table}": 2}, **how),
        patch(f"{table}: the same at once", one, known, table, together=3, **how),
        patch(f"{table}: nulls", one, cleared, table, **({} if cleared else {"leaves": {}}), **how),
        patch(f"{table}: nothing sent", one, {}, table, leaves={}, **how),
        patch(f"{table}: a field nobody knows", one, {"nothing": 1}, table, leaves={}, **how),
        patch(f"{table}: a bad value", one, bad, table, 422, by="python", **how),
        patch(f"{table}: a null no column takes", one, holed, table, 0, by="python", leaves=None, **how),
        patch(f"{table}: unknown", f"{root}/{UNKNOWN}", full, table, 404, **how),
        patch(f"{table}: unknown, German", f"{root}/{UNKNOWN}", full, table, 404, headers=GERMAN, **how),
    ]


_EPD = {
    "supplier_catalog_item_id": "ca4b0000-0000-4000-8000-000000000050",
    "epd_format": " ILCD ",
    "source": "custom",
    "material_class": " timber ",
    "product_name": "Brettschichtholz Ü",
    "manufacturer": "Müller",
    "region": "AT",
    "declared_unit": "m3",
    "gwp_a1a3": "-712.1234567",
    "gwp_a4": 12.5,
    "gwp_a5": "0.000001",
    "gwp_b_total": 0,
    "gwp_c_total": "3",
    "gwp_d_credits": "-1.50",
    "validity_until": "2031-02-28",
    "document_url": "https://example.org/epd.pdf",
    "metadata": {"b": "neu", "c": [1, 2.5]},
}
_FACTOR = {
    "factor_set": " Satz ",
    "factor_set_year": 2025,
    "cost_item_id": "ca4b0000-0000-4000-8000-000000000051",
    "epd_id": SHARED_EPD,
    "manual_override_factor": "2.1234567",
    "unit_for_factor": "m3",
    "region": "CH",
    "last_reviewed_at": "2026-06-30",
    "confidence": "high",
    "notes": " geprüft ",
    "metadata": {"b": "neu", "c": [1, 2.5]},
}
_INVENTORY = {
    "name": " Bestand Süd ",
    "scope": "cradle_to_grave",
    "as_of_date": "2026-05-04",
    "status": "current",
    "notes": " Stand Mai ",
    "metadata": {"b": "neu", "c": [1, 2.5]},
}
_TARGET = {
    "name": " Ziel 2035 ",
    "target_type": "intensity_per_m2",
    "baseline_value": "812.5",
    "target_value": 400.1234567,
    "baseline_year": 2021,
    "target_year": 2035,
    "scope_set": [" scope1 ", "scope2"],
    "status": "met",
    "notes": " Beschluss ",
    "metadata": {"b": "neu", "c": [1, 2.5]},
}
_REPORT = {
    "inventory_id": INVENTORY,
    "period_start": "2026-01-01",
    "period_end": "2025-12-31",
    "framework": "issb",
    "totals": {"total": "12.50", "n": 3},
    "narrative": " Über das Jahr ",
    "metadata": {"b": "neu", "c": [1, 2.5]},
}


def without(body: dict[str, Any], *names: str) -> dict[str, Any]:
    return {name: value for name, value in body.items() if name not in names}


def own(body: dict[str, Any]) -> dict[str, Any]:
    return {"project_id": "{shared}", **without(body, "status")}


WRITES = [
    # Declarations.
    post("epd: every field", EPD, {"epd_id": " NEW-2 ", **_EPD}, "oe_carbon_epd_record", who="manager"),
    post("epd: defaults", EPD, _NEW_EPD, "oe_carbon_epd_record", who="manager"),
    post("epd: not one's own", EPD, {**_NEW_EPD, "source": "ice"}, "oe_carbon_epd_record", who="manager"),
    post("epd: twice", EPD, _NEW_EPD, "oe_carbon_epd_record", who="manager", again=409),
    post("epd: at once", EPD, _NEW_EPD, "oe_carbon_epd_record", who="manager", together=3, statuses=(201, 409)),
    post(
        "epd: id of another tenant",
        EPD,
        {**_NEW_EPD, "epd_id": "OWN-ben"},
        "oe_carbon_epd_record",
        409,
        who="manager",
        by="python",
    ),
    post(
        "epd: a bad source", EPD, {**_NEW_EPD, "source": "x"}, "oe_carbon_epd_record", 422, who="manager", by="python"
    ),
    *altered(
        EPD,
        MANAGERS_EPD,
        "oe_carbon_epd_record",
        _EPD,
        {"epd_format": None, "manufacturer": None, "gwp_a4": None, "validity_until": None},
        {"gwp_a1a3": "much"},
        {"product_name": None},
        who="manager",
    ),
    patch("epd: a shared one", f"{EPD}/{SHARED_EPD}", {"region": "PL"}, "oe_carbon_epd_record", who="manager"),
    patch(
        "epd: a shared one hidden",
        f"{EPD}/{SHARED_EPD}",
        {"source": "custom"},
        "oe_carbon_epd_record",
        404,
        who="manager",
        by="python",
        leaves=None,
    ),
    patch("epd: of another tenant", f"{EPD}/{BENS_EPD}", {"region": "PL"}, "oe_carbon_epd_record", 404, who="manager"),
    *removed(EPD, MANAGERS_EPD, "oe_carbon_epd_record"),
    delete("epd: another tenant deletes", f"{EPD}/{BENS_EPD}", "oe_carbon_epd_record", 404),
    # Material factors.
    post("factor: every field", FACTORS, _FACTOR, "oe_carbon_material_factor"),
    post("factor: defaults", FACTORS, {}, "oe_carbon_material_factor"),
    post(
        "factor: twice",
        FACTORS,
        _FACTOR,
        "oe_carbon_material_factor",
        again=201,
        leaves={"INSERT oe_carbon_material_factor": 2},
    ),
    post(
        "factor: at once",
        FACTORS,
        {},
        "oe_carbon_material_factor",
        together=3,
        leaves={"INSERT oe_carbon_material_factor": 3},
    ),
    post(
        "factor: no such declaration",
        FACTORS,
        {"epd_id": UNKNOWN},
        "oe_carbon_material_factor",
        0,
        by="python",
        leaves={},
    ),
    post("factor: a bad year", FACTORS, {"factor_set_year": 1889}, "oe_carbon_material_factor", 422, by="python"),
    *altered(
        FACTORS,
        FACTOR,
        "oe_carbon_material_factor",
        _FACTOR,
        {"factor_set": None, "manual_override_factor": None, "last_reviewed_at": None, "notes": None},
        {"confidence": "sure"},
        {"region": None},
    ),
    *removed(FACTORS, FACTOR, "oe_carbon_material_factor"),
    # Inventories.
    post("inventory: every field", INVENTORIES, {"project_id": "{shared}", **_INVENTORY}, "oe_carbon_inventory"),
    post("inventory: defaults", INVENTORIES, {"project_id": "{shared}"}, "oe_carbon_inventory"),
    post(
        "inventory: twice",
        INVENTORIES,
        {"project_id": "{shared}"},
        "oe_carbon_inventory",
        again=201,
        leaves={"INSERT oe_carbon_inventory": 2},
    ),
    post(
        "inventory: at once",
        INVENTORIES,
        {"project_id": "{shared}"},
        "oe_carbon_inventory",
        together=3,
        leaves={"INSERT oe_carbon_inventory": 3},
    ),
    post(
        "inventory: a bad scope",
        INVENTORIES,
        {"project_id": "{shared}", "scope": "x"},
        "oe_carbon_inventory",
        422,
        by="python",
    ),
    *altered(
        INVENTORIES,
        RECORD["shared"],
        "oe_carbon_inventory",
        _INVENTORY,
        {"as_of_date": None, "notes": None},
        {"status": "gone"},
        {"name": None},
    ),
    patch("inventory: archived", f"{INVENTORIES}/{FROZEN}", {"name": "x"}, "oe_carbon_inventory", 409),
    patch(
        "inventory: archived, German",
        f"{INVENTORIES}/{FROZEN}",
        {"status": "draft"},
        "oe_carbon_inventory",
        409,
        headers=GERMAN,
    ),
    patch(
        "inventory: of someone else",
        f"{INVENTORIES}/{RECORD['shared']}",
        {"name": "x"},
        "oe_carbon_inventory",
        404,
        who="stranger",
    ),
    delete("inventory: archived, deleted", f"{INVENTORIES}/{FROZEN}", "oe_carbon_inventory", 409),
    delete(
        "inventory: archived, deleted, German", f"{INVENTORIES}/{FROZEN}", "oe_carbon_inventory", 409, headers=GERMAN
    ),
    delete(
        "inventory: deleted with its entries",
        f"{INVENTORIES}/{RECORD['shared']}",
        "oe_carbon_inventory",
        leaves={f"DELETE {table}": 1 for _, table in ENTRY_ROOTS}
        | {"DELETE oe_carbon_embodied_entry": 2, "DELETE oe_carbon_inventory": 1},
    ),
    delete(
        "inventory: deleted twice", f"{INVENTORIES}/{RECORD['shared']}", "oe_carbon_inventory", again=404, leaves=None
    ),
    delete(
        "inventory: deleted at once",
        f"{INVENTORIES}/{RECORD['shared']}",
        "oe_carbon_inventory",
        together=3,
        statuses=(204, 404),
        leaves=None,
    ),
    delete("inventory: unknown", f"{INVENTORIES}/{UNKNOWN}", "oe_carbon_inventory", 404),
    delete(
        "inventory: of someone else, deleted",
        f"{INVENTORIES}/{RECORD['shared']}",
        "oe_carbon_inventory",
        404,
        who="stranger",
    ),
    # Targets.
    post("target: every field", TARGETS, {"project_id": "{shared}", **_TARGET}, "oe_carbon_target", who="manager"),
    post("target: defaults", TARGETS, {"project_id": "{shared}"}, "oe_carbon_target", who="manager"),
    post(
        "target: twice",
        TARGETS,
        own(_TARGET),
        "oe_carbon_target",
        who="manager",
        again=201,
        leaves={"INSERT oe_carbon_target": 2},
    ),
    post(
        "target: at once",
        TARGETS,
        own(_TARGET),
        "oe_carbon_target",
        who="manager",
        together=3,
        leaves={"INSERT oe_carbon_target": 3},
    ),
    post(
        "target: a bad year",
        TARGETS,
        {"project_id": "{shared}", "target_year": 3000},
        "oe_carbon_target",
        422,
        who="manager",
        by="python",
    ),
    *altered(
        TARGETS,
        RECORD["shared"],
        "oe_carbon_target",
        _TARGET,
        {"notes": None},
        {"baseline_value": "much"},
        {"scope_set": None},
        who="manager",
    ),
    patch(
        "target: of someone else",
        f"{TARGETS}/{RECORD['shared']}",
        {"name": "x"},
        "oe_carbon_target",
        404,
        who="stranger",
    ),
    *removed(TARGETS, RECORD["shared"], "oe_carbon_target"),
    delete(
        "target: of someone else, deleted", f"{TARGETS}/{RECORD['shared']}", "oe_carbon_target", 404, who="stranger"
    ),
    # Reports.
    post("report: every field", ALL_REPORTS, {"project_id": "{shared}", **_REPORT}, "oe_carbon_report"),
    post("report: defaults", ALL_REPORTS, {**_NEW_REPORT, "project_id": "{shared}"}, "oe_carbon_report"),
    post(
        "report: twice",
        ALL_REPORTS,
        {"project_id": "{shared}", **_REPORT},
        "oe_carbon_report",
        again=201,
        leaves={"INSERT oe_carbon_report": 2},
    ),
    post(
        "report: at once",
        ALL_REPORTS,
        {"project_id": "{shared}", **_REPORT},
        "oe_carbon_report",
        together=3,
        leaves={"INSERT oe_carbon_report": 3},
    ),
    post(
        "report: no such inventory",
        ALL_REPORTS,
        {**_NEW_REPORT, "project_id": "{shared}", "inventory_id": UNKNOWN},
        "oe_carbon_report",
        0,
        by="python",
        leaves={},
    ),
    post(
        "report: a bad day",
        ALL_REPORTS,
        {**_NEW_REPORT, "project_id": "{shared}", "period_end": "2026-02-30"},
        "oe_carbon_report",
        422,
        by="python",
    ),
    *altered(
        ALL_REPORTS,
        RECORD["shared"],
        "oe_carbon_report",
        _REPORT,
        {"inventory_id": None, "narrative": None},
        {"framework": "x"},
        {"period_start": None},
    ),
    patch(
        "report: of someone else",
        f"{ALL_REPORTS}/{RECORD['shared']}",
        {"narrative": "x"},
        "oe_carbon_report",
        404,
        who="stranger",
    ),
    *removed(ALL_REPORTS, RECORD["shared"], "oe_carbon_report"),
    delete(
        "report: of someone else, deleted", f"{ALL_REPORTS}/{RECORD['shared']}", "oe_carbon_report", 404, who="stranger"
    ),
    # The entries of an inventory.
    *(case for root, table in ENTRY_ROOTS for case in removed(ROOT + root, RECORD["shared"], table)),
    *(
        delete(f"{table}: of someone else", f"{ROOT}{root}/{RECORD['shared']}", table, 404, who="stranger")
        for root, table in ENTRY_ROOTS
    ),
    # The company's activities.
    *removed(ACTIVITIES, MANAGERS_ACTIVITY, "oe_carbon_company_activity"),
    delete("activity: of someone else", f"{ACTIVITIES}/{ANNS_ACTIVITY}", "oe_carbon_company_activity", 404),
    delete("activity: an administrator", f"{ACTIVITIES}/{ANNS_ACTIVITY}", "oe_carbon_company_activity", who="admin"),
]

# Booking and changing the entries of an inventory.

_SCOPE = {"inventory_id": RECORD["shared"], "period_start": "2026-01-01", "period_end": "2026-03-31"}
_META = {"b": "neu", "c": [1, 2.5]}
_ENTRY = {
    "inventory_id": RECORD["shared"],
    "data_quality": "measured",
    "element_ref": " boq:1 ",
    "element_id": "ca4b0000-0000-4000-8000-000000000060",
    "description": "Wand Ü",
    "quantity": "2.50",
    "unit": "m3",
    "factor_value_used": "4",
    "carbon_kg": "7.1234567",
    "stage": "a4",
    "source": "boq_derived",
    "match_confidence": "high",
    "metadata": _META,
}
_BOOKED = f"{INVENTORIES}/{RECORD['shared']}/embodied"


def booked(name: str, path: str, body: dict[str, Any], table: str, full: dict[str, Any]) -> list[Case]:
    """What the booking of an entry is asked. `full` names every field."""
    return [
        post(f"{name}: every field", path, full, table),
        post(f"{name}: defaults", path, body, table),
        post(f"{name}: twice", path, body, table, again=201, leaves={f"INSERT {table}": 2}),
        post(f"{name}: at once", path, body, table, together=3, leaves={f"INSERT {table}": 3}),
        post(
            f"{name}: no such inventory",
            path.replace(RECORD["shared"], UNKNOWN),
            {**body, "inventory_id": UNKNOWN},
            table,
            404,
        ),
        post(f"{name}: from outside", path, body, table, 404, who="stranger"),
        post(f"{name}: without the right", path, body, table, 403, who="nobody"),
        post(f"{name}: a bad quality", path, {**body, "data_quality": "x"}, table, 422, by="python"),
    ]


_FUEL = {
    **_SCOPE,
    "data_quality": "estimated",
    "fuel_type": "lpg",
    "litres_or_m3": "12.50",
    "emission_factor_kg_co2e_per_unit": "1.5130",
    "source": "fuel_log",
    "source_ref": "ca4b0000-0000-4000-8000-000000000061",
    "notes": " Tank 1 ",
    "metadata": _META,
}
_POWER = {
    **_SCOPE,
    "energy_type": "cooling",
    "kwh": "1000.0",
    "emission_factor_kg_co2e_per_kwh": "0.380",
    "market_or_location": "market",
    "supplier_name": "Stadtwerke",
    "notes": "n",
    "metadata": _META,
}
_OTHER = {
    **_SCOPE,
    "category": "waste",
    "description": "Schutt",
    "activity_data": "3.5",
    "activity_unit": "t",
    "emission_factor": "-0.25",
    "total_co2e_kg": "9",
    "metadata": _META,
}
_ACTIVITY = {
    "reporting_year": 2030,
    "scope": 3,
    "scope3_category": 6,
    "category": "travel",
    "description": "Fahrt Ü",
    "activity_amount": "120.50",
    "activity_unit": "km",
    "emission_factor": "0.171",
    "factor_source": "DEFRA",
    "energy_kwh": "1",
    "renewable_share_pct": "12.5",
    "market_based_co2e_kg": "3",
    "data_quality": "estimated",
    "project_id": "{shared}",
    "period": "2030-02",
}
_PLAIN = {"reporting_year": 2030, "scope": 1, "activity_amount": "1", "emission_factor": "2"}
_ACTIVE = "oe_carbon_company_activity"
_EMBODIED = "oe_carbon_embodied_entry"


def entry_path(root: str, project: str = "shared") -> str:
    return f"{ROOT}{root}/{RECORD[project]}"


ENTRY_WRITES = [
    *booked("embodied", _BOOKED, {"inventory_id": RECORD["shared"]}, _EMBODIED, _ENTRY),
    post(
        "embodied: the carbon worked out",
        _BOOKED,
        {"inventory_id": RECORD["shared"], "quantity": "2.5", "factor_value_used": "4.00", "carbon_kg": "0.00"},
        _EMBODIED,
    ),
    post("embodied: the path wins", _BOOKED, {"inventory_id": UNKNOWN}, _EMBODIED),
    post(
        "embodied: many at once",
        _BOOKED + "/bulk",
        {"entries": [_ENTRY, {"inventory_id": UNKNOWN, "quantity": 2, "factor_value_used": 3}]},
        _EMBODIED,
        leaves={f"INSERT {_EMBODIED}": 2},
    ),
    post("embodied: a list of none", _BOOKED + "/bulk", {}, _EMBODIED, leaves={}),
    post(
        "embodied: many, one bad",
        _BOOKED + "/bulk",
        {"entries": [_ENTRY, {"inventory_id": UNKNOWN, "stage": "x"}]},
        _EMBODIED,
        422,
        by="python",
    ),
    post("embodied: many, from outside", _BOOKED + "/bulk", {"entries": [_ENTRY]}, _EMBODIED, 404, who="stranger"),
    *booked("scope1", ROOT + "scope1", _SCOPE, "oe_carbon_scope1_entry", _FUEL),
    *booked("scope2", ROOT + "scope2", _SCOPE, "oe_carbon_scope2_entry", _POWER),
    *booked("scope3", ROOT + "scope3", _SCOPE, "oe_carbon_scope3_entry", _OTHER),
    post(
        "scope1: a negative amount",
        ROOT + "scope1",
        {**_SCOPE, "litres_or_m3": "-1"},
        "oe_carbon_scope1_entry",
        400,
        by="python",
    ),
    post(
        "scope2: a negative factor",
        ROOT + "scope2",
        {**_SCOPE, "emission_factor_kg_co2e_per_kwh": -1},
        "oe_carbon_scope2_entry",
        400,
        by="python",
    ),
    post(
        "scope3: a negative product",
        ROOT + "scope3",
        {**_SCOPE, "activity_data": "-2.0", "emission_factor": "3.5"},
        "oe_carbon_scope3_entry",
    ),
    *altered(
        ROOT + "embodied",
        RECORD["shared"],
        _EMBODIED,
        {key: value for key, value in _ENTRY.items() if key != "inventory_id"},
        {"element_ref": None, "element_id": None, "factor_id": None, "match_confidence": None},
        {"stage": "x"},
        {"quantity": None},
    ),
    *altered(
        ROOT + "scope1",
        RECORD["shared"],
        "oe_carbon_scope1_entry",
        {key: value for key, value in _FUEL.items() if key != "inventory_id"} | {"total_co2e_kg": "5"},
        {"source_ref": None, "notes": None},
        {"fuel_type": "x"},
        {"total_co2e_kg": None},
    ),
    *altered(
        ROOT + "scope2",
        RECORD["shared"],
        "oe_carbon_scope2_entry",
        {key: value for key, value in _POWER.items() if key != "inventory_id"} | {"total_co2e_kg": "5"},
        {"supplier_name": None, "notes": None},
        {"energy_type": "x"},
        {"kwh": None},
    ),
    *altered(
        ROOT + "scope3",
        RECORD["shared"],
        "oe_carbon_scope3_entry",
        {key: value for key, value in _OTHER.items() if key != "inventory_id"},
        {},
        {"category": "x"},
        {"activity_data": None},
    ),
    *(
        patch(f"{root}: of someone else", entry_path(root), {}, f"oe_carbon_{root}_entry", 404, who="stranger")
        for root in ("embodied", "scope1", "scope2", "scope3")
    ),
    *(
        case
        for root, table in (
            ("operational-carbon", "oe_carbon_operational_entry"),
            ("life-cycle-cost", "oe_carbon_lcc_entry"),
        )
        for case in (
            post(f"{root}: confirmed", entry_path(root) + "/confirm", {}, table, 200, leaves={f"UPDATE {table}": 1}),
            post(
                f"{root}: confirmed twice",
                entry_path(root) + "/confirm",
                {},
                table,
                200,
                again=200,
                leaves={f"UPDATE {table}": 2},
            ),
            post(f"{root}: confirm unknown", f"{ROOT}{root}/{UNKNOWN}/confirm", {}, table, 404),
            post(f"{root}: confirm of someone else", entry_path(root) + "/confirm", {}, table, 404, who="stranger"),
        )
    ),
    post("activity: every field", ACTIVITIES, _ACTIVITY, _ACTIVE),
    post("activity: defaults", ACTIVITIES, _PLAIN, _ACTIVE),
    post("activity: twice", ACTIVITIES, _PLAIN, _ACTIVE, again=201, leaves={f"INSERT {_ACTIVE}": 2}),
    post("activity: at once", ACTIVITIES, _PLAIN, _ACTIVE, together=3, leaves={f"INSERT {_ACTIVE}": 3}),
    post("activity: a site from outside", ACTIVITIES, {**_PLAIN, "project_id": "{foreign}"}, _ACTIVE, 404),
    post("activity: a carrier", ACTIVITIES, {**_PLAIN, "carrier": "diesel"}, _ACTIVE, by="python"),
    post("activity: a negative amount", ACTIVITIES, {**_PLAIN, "activity_amount": -1}, _ACTIVE, 422, by="python"),
    post("activity: a bad month", ACTIVITIES, {**_PLAIN, "period": "2030-13"}, _ACTIVE, 422, by="python"),
    post("activity: without the right", ACTIVITIES, _PLAIN, _ACTIVE, 403, who="nobody"),
]
ALTERNATIVES = ROOT + f"inventories/{COMPARING}/alternatives?entry_id="


def savings(count: int) -> object:
    return lambda body: (
        len(body["options"]) == count
        and [row["savings_pct"] for row in body["options"]]
        == sorted((row["savings_pct"] for row in body["options"]), reverse=True)
    )


COMPARED = [
    Case("products to choose from", ALTERNATIVES + "{compare_even}", check=savings(5)),
    Case("products of an uneven amount", ALTERNATIVES + "{compare_uneven}", check=savings(5)),
    Case("products for another user", ALTERNATIVES + "{compare_even}", who="ben", check=savings(5)),
    Case("products for an entry without weight", ALTERNATIVES + "{compare_weightless}", by="python"),
    Case("products for an entry without a factor", ALTERNATIVES + "{compare_unfactored}", check=savings(5)),
    Case("no product declared", ALTERNATIVES + "{compare_undeclared}", check=savings(0)),
    Case("no material", ALTERNATIVES + "{compare_bare}", check=savings(0)),
    Case("an entry of another inventory", ALTERNATIVES + RECORD["shared"], expect=404),
    Case("an unknown entry", ALTERNATIVES + UNKNOWN, expect=404),
    Case("no entry named", ALTERNATIVES.partition("?")[0], expect=422, by="python"),
    Case("an entry that is no id", ALTERNATIVES + "x", expect=422, by="python"),
    Case(
        "products of a foreign inventory",
        ROOT + f"inventories/{RECORD['foreign']}/alternatives?entry_id={RECORD['foreign']}",
        who="stranger",
        expect=404,
    ),
]

# The analysis of an inventory and the lines of the transport and construction stages.

PROJECTS = ROOT + "projects/"
ANALYSED = "ca4b0000-0000-4000-8000-000000000060"
HOTSPOTS = ROOT + f"inventories/{ANALYSED}/hotspots"
BUDGET = PROJECTS + "{own}/budget"
WIDGET = PROJECTS + "{own}/widget"
SWAP = ROOT + "embodied/{entry_id}/swap"


async def spent(world: World) -> None:
    """The budget of the lead's project is used up, until the case is over."""
    await world.db.execute(
        "UPDATE oe_carbon_target SET target_value = 1 WHERE project_id = $1 AND target_type = 'budget'",
        world.projects["own"],
    )


async def analysed(world: World) -> None:
    """A bill with codes and a budget in the project of the lead, and a budget of one the company has spent."""
    start = datetime(2029, 6, 1, tzinfo=UTC)  # later than every other inventory there
    of = {"created_at": start, "updated_at": start}
    bill = await world.add(
        "oe_boq_boq", project_id=world.projects["own"], name="Costed", description="", status="draft", metadata="{}"
    )
    positions = []
    for i, codes in enumerate(({"din276": "331.1", "masterformat": "03 30"}, {"din276": "340"}, {"din276": "33"})):
        positions.append(
            await world.add(
                "oe_boq_position",
                boq_id=bill,
                ordinal=f"{i:02}",
                description=f"Wall {i}",
                unit="m2",
                quantity="2",
                unit_rate="1",
                total="2",
                source="manual",
                validation_status="pending",
                sort_order=i,
                classification=json.dumps(codes),
                metadata="{}",
            )  # fmt: skip
        )
    await world.add(
        "oe_carbon_inventory", id=ANALYSED, project_id=world.projects["own"], name="Analysed",
        scope="cradle_to_gate", status="draft", totals="{}", metadata="{}", **of,
    )  # fmt: skip
    lines = (
        (positions[0], "600", "a1a3"),
        (positions[1], "300.5", "a4"),
        (positions[2], "50", "c2"),
        (None, "1000.25", "a5"),
        ("nothing", "0", "a1a3"),
    )
    for position, carbon, stage in lines:
        await world.fill(
            "oe_carbon_embodied_entry", inventory_id=ANALYSED, carbon_kg=Decimal(carbon), stage=stage,
            source="manual", unit="kg", metadata=json.dumps({"boq_position_id": position} if position else {}),
        )  # fmt: skip
    for project, value in (("own", "5000"), ("company", "100000")):
        await world.fill(
            "oe_carbon_target", project_id=world.projects[project], name="Budget", target_type="budget",
            target_value=Decimal(value), status="active", metadata="{}", **of,
        )  # fmt: skip
    await world.fill(
        "oe_carbon_embodied_entry", inventory_id=RECORD["company"], carbon_kg=Decimal("12.5"), stage="a1a3",
        source="manual", unit="kg", metadata="{}",
    )  # fmt: skip


def _swap(entry: str, factor: str, extra: str = "") -> str:
    return ROOT + f"embodied/{{compare_{entry}}}/swap?alternative_factor_id={factor}{extra}"


ANALYSIS = [
    Case("budget", BUDGET, who="lead", check=lambda body: body["actual_kg"].startswith("1950.75")),
    Case("budget of a project without one", PROJECTS + "{shared}/budget", check=lambda body: body["used_pct"] == 0),
    Case("budget, spent", BUDGET, who="lead", by="python", before=spent, borrowed=True),
    Case("budget, foreign", BUDGET, who="stranger", expect=404),
    Case("widget", WIDGET, who="lead", check=lambda body: body["top_hotspot"]["group"] == "331"),
    Case("widget of the shared project", PROJECTS + "{shared}/widget"),
    Case("widget, spent", WIDGET, who="lead", by="python", before=spent, borrowed=True),
    Case("widget, foreign", WIDGET, who="stranger", expect=404),
    Case("hotspots", HOTSPOTS, who="lead", check=lambda body: body["total"] == 4 and len(body["items"]) == 4),
    Case("hotspots by masterformat", HOTSPOTS + "?system=masterformat&limit=1", who="lead"),
    Case("hotspots by nrm, a later page", HOTSPOTS + "?system=nrm&offset=1", who="lead"),
    Case("hotspots of nothing", ROOT + f"inventories/{BARE}/hotspots", check=lambda body: body["items"] == []),
    Case("hotspots, a bad system", HOTSPOTS + "?system=x", who="lead", expect=422, by="python"),
    Case("hotspots, foreign", HOTSPOTS, who="stranger", expect=404),
    Case(
        "swap",
        _swap("even", FACTOR, "&current_unit_rate=12.50&alternative_unit_rate=14"),
        check=lambda body: body["entry_id"] and body["co2_delta_kg"] != "0",
    ),
    Case("swap of an uneven amount", _swap("uneven", FACTOR)),
    Case("swap of a line without carbon", _swap("weightless", FACTOR), by="python"),
    Case("swap of a line without a factor value", _swap("unfactored", FACTOR)),
    Case("swap, an unknown factor", _swap("even", UNKNOWN), expect=404),
    Case("swap, a negative rate", _swap("even", FACTOR, "&current_unit_rate=-1"), expect=422, by="python"),
    Case("swap without a factor", ROOT + "embodied/{compare_even}/swap", expect=422, by="python"),
    Case("swap, foreign", _swap("even", FACTOR), who="stranger", expect=404),
]

_FINALIZE = ONE_INVENTORY + "/finalize"
_A4 = ONE_INVENTORY + "/a4-transport"
_WASTE = ONE_INVENTORY + "/a5-waste"
_TRANSPORT = {"mass_kg": "12500", "distance_km": 80.5}
_SPOIL = {"material_carbon_kg": "420.75", "material_mass_kg": 1200, "waste_rate_pct": "5"}
_LINE = "oe_carbon_embodied_entry"
_MINE = ROOT + f"inventories/{RECORD['shared']}"


#: The change, its line in the activity log and the delivery to the webhook.
_TOLD = {
    "UPDATE oe_carbon_inventory": 1,
    "INSERT oe_activity_log": 1,
    "INSERT oe_integrations_delivery": 1,
    "UPDATE oe_integrations_delivery": 1,
}


def _finalize(name: str, path: str, expect: int = 200, **how: Any) -> Case:
    leaves = {"UPDATE oe_carbon_inventory": 1} if expect == 200 else {}
    how.setdefault("who", "manager")
    return Case(name, path, method="POST", expect=expect, **{"leaves": leaves, **how})


STAGES = [
    _finalize(
        "finalize",
        f"{INVENTORIES}/{INVENTORY}/finalize",
        leaves=_TOLD,
        check=lambda body: body["totals"]["total"] != "0",
    ),
    _finalize("finalize as current", f"{_MINE}/finalize?status_value=current", leaves=_TOLD),
    _finalize("finalize, a bad status", f"{_MINE}/finalize?status_value=draft", 422, by="python"),
    _finalize("finalize, archived", f"{INVENTORIES}/{FROZEN}/finalize", 409),
    _finalize("finalize, unknown", f"{INVENTORIES}/{UNKNOWN}/finalize", 404),
    _finalize("finalize, foreign", f"{_MINE}/finalize", 404, who="stranger"),
    post("transport: defaults", f"{_MINE}/a4-transport", _TRANSPORT, _LINE, who="manager"),
    post(
        "transport: every field",
        f"{_MINE}/a4-transport",
        {
            "mass_kg": 999.5,
            "distance_km": "0.5",
            "mode": "rail",
            "factor_per_tkm": "0.0300",
            "supplier": "Werk Süd",
            "description": "Bahn",
            "data_quality": "measured",
        },
        _LINE,
        who="manager",
    ),
    post("transport: nothing moved", f"{_MINE}/a4-transport", {"mass_kg": 0, "distance_km": 0}, _LINE, who="manager"),
    *(
        post(f"transport: {name}", f"{_MINE}/a4-transport", _TRANSPORT | bad, _LINE, 422, who="manager", by="python")
        for name, bad in (("a negative mass", {"mass_kg": -1}), ("a bad mode", {"mode": "sledge"}))
    ),
    post("transport: unknown", f"{INVENTORIES}/{UNKNOWN}/a4-transport", _TRANSPORT, _LINE, 404, who="manager"),
    post("transport: foreign", f"{_MINE}/a4-transport", _TRANSPORT, _LINE, 404, who="stranger"),
    post("waste: defaults", f"{_MINE}/a5-waste", _SPOIL, _LINE, who="manager"),
    post(
        "waste: every field",
        f"{_MINE}/a5-waste",
        _SPOIL | {"waste_rate_pct": 12.5, "treatment": "recycling", "description": "Reste", "data_quality": "measured"},
        _LINE,
        who="manager",
    ),
    post(
        "waste: too much", f"{_MINE}/a5-waste", _SPOIL | {"waste_rate_pct": 101}, _LINE, 422, who="manager", by="python"
    ),
    post("waste: unknown", f"{INVENTORIES}/{UNKNOWN}/a5-waste", _SPOIL, _LINE, 404, who="manager"),
    post("waste: foreign", f"{_MINE}/a5-waste", _SPOIL, _LINE, 404, who="stranger"),
]
BODY |= {f"POST {_A4}": _TRANSPORT, f"POST {_WASTE}": _SPOIL}

_SITE = ONE_INVENTORY + "/a5-site-energy"
_EQUIPMENT = ONE_INVENTORY + "/a5-equipment-fuel"
_FLEET = ACTIVITIES + "/fleet-fuel"
_ON_SITE_BODY = {"fuel_litres": {"diesel": "120.5", "coal": 3}, "electricity_kwh": "900", "grid_factor": "0.38"}
_QUARTER = {"period_start": "2029-01-01", "period_end": "2029-03-31"}
_COMPANY_ROW = "oe_carbon_company_activity"
_ON_SITE = [
    post("site energy", f"{_MINE}/a5-site-energy", _ON_SITE_BODY, _LINE, who="manager"),
    post("site energy: nothing burnt", f"{_MINE}/a5-site-energy", {"grid_factor": 0}, _LINE, who="manager"),
    post(
        "site energy: less than nothing",
        f"{_MINE}/a5-site-energy",
        _ON_SITE_BODY | {"fuel_litres": {"diesel": -1}},
        _LINE,
        400,
        who="manager",
        by="python",
    ),
    post("site energy: unknown", f"{INVENTORIES}/{UNKNOWN}/a5-site-energy", _ON_SITE_BODY, _LINE, 404, who="manager"),
    post("site energy: foreign", f"{_MINE}/a5-site-energy", _ON_SITE_BODY, _LINE, 404, who="stranger"),
    post(
        "equipment fuel",
        f"{_MINE}/a5-equipment-fuel",
        _QUARTER,
        _LINE,
        200,
        who="manager",
        leaves={f"INSERT {_LINE}": 1, f"UPDATE {_LINE}": 1},
        check=lambda body: body["created"] and body["entry"]["carbon_kg"] != "0",
    ),
    post(
        "equipment fuel: none in the period",
        f"{_MINE}/a5-equipment-fuel",
        {"period_start": "2001-01-01", "period_end": "2001-12-31"},
        _LINE,
        200,
        who="manager",
        check=lambda body: body == {"created": False, "entry": None},
    ),
    post(
        "equipment fuel: no date",
        f"{_MINE}/a5-equipment-fuel",
        _QUARTER | {"period_end": "2029-02-30"},
        _LINE,
        422,
        who="manager",
        by="python",
    ),
    post("equipment fuel: unknown", f"{INVENTORIES}/{UNKNOWN}/a5-equipment-fuel", _QUARTER, _LINE, 404, who="manager"),
    post("equipment fuel: foreign", f"{_MINE}/a5-equipment-fuel", _QUARTER, _LINE, 404, who="stranger"),
    Case(
        "fleet fuel",
        _FLEET + "?year=2029",
        method="POST",
        who="manager",
        expect=201,
        leaves={f"INSERT {_COMPANY_ROW}": 3},
        check=lambda body: [row["description"] for row in body] == ["Fleet diesel", "Fleet petrol", "Fleet lpg"],
    ),
    Case("fleet fuel of a year without", _FLEET + "?year=1999", method="POST", who="manager", expect=201, leaves={}),
    Case("fleet fuel, no year", _FLEET, method="POST", who="manager", expect=422, by="python", leaves={}),
]
BODY |= {f"POST {_SITE}": _ON_SITE_BODY, f"POST {_EQUIPMENT}": _QUARTER}
RECORDS |= {
    **{f"POST {path}": True for path in (_FINALIZE, _A4, _WASTE, _SITE, _EQUIPMENT)},
    f"GET {ONE_INVENTORY}/whole-life": True,
    f"GET {ONE_INVENTORY}/hotspots": True,
    f"GET {SWAP}": True,
}
# Open points, grid factors, branches, confirming a reading and booking a position.

BOOKING = "ca4b0000-0000-4000-8000-000000000070"
BOOKING_FACTOR = "ca4b0000-0000-4000-8000-000000000071"
CHECKED = "ca4b0000-0000-4000-8000-000000000072"
SUGGESTED = "ca4b0000-0000-4000-8000-000000000073"
INVOICED = {
    name: f"ca4b0000-0000-4000-8000-00000000008{at}"
    for at, name in enumerate(("power", "megawatt", "gas", "oil", "unknown", "unfit"))
}


async def booking(world: World) -> None:
    """Suggested readings of the manager, an inventory to book on and one with a line of every open point."""
    start = datetime(2016, 1, 1, tzinfo=UTC)
    of = {"created_at": start, "updated_at": start}
    for project, id in BOOKABLE.items():
        early = datetime(2018, 1, 1, tzinfo=UTC)
        await world.add(
            "oe_carbon_inventory", id=id, project_id=world.projects[project], name="Bookable",
            scope="cradle_to_gate", status="draft", totals="{}", metadata="{}", created_at=early, updated_at=early,
        )  # fmt: skip
        await world.fill(
            "oe_carbon_embodied_entry", id=LINES[project], inventory_id=RECORD[project], stage="a1a3",
            source="manual", unit="kg", metadata="{}", **of,
        )  # fmt: skip
    for id, project, made in (
        (BOOKING, "shared", datetime(2030, 1, 1, tzinfo=UTC)),
        (CHECKED, "archived", datetime(2029, 7, 1, tzinfo=UTC)),
    ):
        await world.add(
            "oe_carbon_inventory", id=id, project_id=world.projects[project], name="Book here",
            scope="cradle_to_gate", status="draft", totals="{}", metadata="{}", created_at=made, updated_at=made,
        )  # fmt: skip
    await world.add(
        "oe_carbon_material_factor", id=BOOKING_FACTOR, unit_for_factor="kg", region="", confidence="low",
        manual_override_factor=Decimal("0.125000"), metadata="{}", **of,
    )  # fmt: skip
    epd = await world.add(
        "oe_carbon_epd_record", epd_id="CHK-1", source="ice", material_class="checked", product_name="Expired",
        region="", declared_unit="kg", gwp_a1a3=Decimal("0.5"), validity_until=date(2020, 1, 1), metadata="{}", **of,
    )  # fmt: skip
    factors = {}
    # Lists are in the order of creation alone, so each has a moment of its own.
    for at, (name, linked, year) in enumerate((("old", None, 2001), ("expired", epd, None)), 1):
        factors[name] = await world.add(
            "oe_carbon_material_factor", epd_id=linked, unit_for_factor="kg", factor_set_year=year, region="",
            confidence="low", metadata="{}", created_at=start + timedelta(minutes=at), updated_at=start,
        )  # fmt: skip
    for factor, unit, value in (
        (None, "kg", "0"),
        (None, "kg", "2"),
        ("old", "t", "1"),
        ("old", "m2", "1"),
        ("expired", "kg", "1"),
    ):
        await world.fill(
            "oe_carbon_embodied_entry", inventory_id=CHECKED, factor_id=factor and factors[factor], stage="a1a3",
            source="manual", unit=unit, quantity=Decimal(3), factor_value_used=Decimal(value), metadata="{}",
        )  # fmt: skip
    readings = (
        (SUGGESTED, "electricity", "100.5", "kWh", "0"),
        (INVOICED["power"], "electricity", "1234.5", "kWh", "0.401"),
        (INVOICED["megawatt"], "district_heat", "2.5", "MWh", "0"),
        (INVOICED["gas"], "natural_gas", "100", "m3", "0"),
        (INVOICED["oil"], "heating_oil", "40", "L", "2.5"),
        (INVOICED["unknown"], "coal", "1", "kg", "0"),
        (INVOICED["unfit"], "diesel", "1", "kWh", "0"),
    )
    for id, carrier, amount, unit, factor in readings:
        await world.fill(
            "oe_carbon_company_activity", id=id, reporting_year=2032, scope=1, category=carrier, carrier=carrier,
            activity_amount=Decimal(amount), activity_unit=unit, emission_factor=Decimal(factor), period="2032-01",
            factor_source="invoice" if factor != "0" else "", status="suggested", data_quality="calculated",
            source_module="invoice", created_by=world.people["manager"],
        )  # fmt: skip


async def branched(world: World) -> None:
    """The company project becomes a construction project of the shared one, until the case is over."""
    await world.db.execute(
        "UPDATE oe_projects_project SET parent_project_id = $1 WHERE id = $2",
        world.projects["shared"],
        world.projects["company"],
    )


GRID = ROOT + "grid-factor"
CHECKS = PROJECTS + "{archived}/checks"
BRANCHES = ROOT + "company/branch-report"
_CONFIRM = ONE_ACTIVITY + "/confirm"
_ASSIGN = ONE_INVENTORY + "/assign-boq-position"
_BOOK_HERE = f"{INVENTORIES}/{BOOKING}/assign-boq-position"
_POSITION = {
    "boq_position_id": UNKNOWN,
    "material_factor_id": BOOKING_FACTOR,
    "quantity": "250.5",
    "quantity_unit": "kg",
}


def confirmed(name: str, id: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "manager")
    leaves = {f"UPDATE {_COMPANY_ROW}": 1} if expect == 200 else {}
    path = f"{ACTIVITIES}/{id}/confirm"
    return Case(f"confirm: {name}", path, method="POST", body=body, expect=expect, leaves=leaves, **how)


def assigned(name: str, body: dict[str, Any], path: str = _BOOK_HERE, expect: int = 200, **how: Any) -> Case:
    leaves = {f"INSERT {_EMBODIED}": 1} if expect == 200 else {}
    return post(f"assign: {name}", path, body, _EMBODIED, expect, **{"who": "manager", "leaves": leaves, **how})


def refused(name: str, body: dict[str, Any], expect: int = 400, **how: Any) -> Case:
    return assigned(name, body, expect=expect, by="python", **how)


OPEN_POINTS = [
    Case("grid factor", GRID + "?country_code=DE&year=2022", check=lambda body: body["fallback"] is False),
    Case(
        "grid factor of an earlier year", GRID + "?country_code=de&year=2030", check=lambda body: body["year"] == 2023
    ),
    Case("grid factor of a later year", GRID + "?country_code=US&year=2000", check=lambda body: body["year"] == 2022),
    Case("grid factor of no country", GRID + "?country_code=XX&year=2023", expect=404, by="python"),
    Case("grid factor, no year", GRID + "?country_code=DE", expect=422, by="python"),
    Case("grid factor, a short country", GRID + "?country_code=D&year=2023", expect=422, by="python"),
    Case(
        "open points",
        CHECKS,
        who="admin",
        # Both lines of the old factor are outdated.
        check=lambda body: (
            [len(body[key]) for key in ("no_factor", "outdated_factor_set", "expired_epd", "unit_mismatch")]
            == [1, 2, 1, 1]
        ),
    ),
    Case("open points of the company", PROJECTS + "{company}/checks", who="lead"),
    Case("open points, foreign", PROJECTS + "{foreign}/checks", who="stranger", expect=404),
    Case("open points of no project", PROJECTS + UNKNOWN + "/checks", expect=404),
    Case("branches", BRANCHES + "?year=2031", before=branched, borrowed=True, check=lambda body: body["branches"]),
    Case("branches for everybody", BRANCHES + "?year=2031", who="admin", before=branched, borrowed=True),
    Case("branches of nothing", BRANCHES + "?year=1999", check=lambda body: body["total"]["co2e_kg"] == "0"),
    Case("branches, no year", BRANCHES, expect=422, by="python"),
    confirmed("as read", INVOICED["power"], {}, check=lambda body: body["status"] == "confirmed"),
    confirmed("megawatt hours", INVOICED["megawatt"], {}, check=lambda body: body["activity_unit"] == "kWh"),
    confirmed("gas by volume", INVOICED["gas"], {"period": "2033-05", "project_id": "{shared}"}),
    confirmed("a factor of the invoice", INVOICED["oil"], {"amount": "41.5", "unit": "L", "period": ""}),
    confirmed("a factor of the person", INVOICED["power"], {"emission_factor": "0.05", "factor_source": "Vertrag"}),
    confirmed("a factor without a source", INVOICED["power"], {"emission_factor": 0.25}),
    confirmed("another carrier", INVOICED["power"], {"carrier": "district_heat"}),
    confirmed("an administrator", INVOICED["power"], {}, who="admin"),
    confirmed("of someone else", INVOICED["power"], {}, 404, who="ann", by="python"),
    confirmed("unknown", UNKNOWN, {}, 404, by="python"),
    confirmed("already confirmed", MANAGERS_ACTIVITY, {}, 400, by="python"),
    confirmed("unknown carrier", INVOICED["unknown"], {}, 400, by="python"),
    confirmed("unit that does not fit", INVOICED["unfit"], {}, 400, by="python"),
    confirmed("a bad period", INVOICED["power"], {"period": "2033-13"}, 422, by="python"),
    confirmed("a foreign project", INVOICED["power"], {"project_id": "{foreign}"}, 404),
    assigned("kilograms", _POSITION, check=lambda body: body["stage"] == "a1a3"),
    assigned("tonnes of a stage", {**_POSITION, "quantity": 2, "quantity_unit": "Tonne", "stage": "A4"}),
    assigned("volume", {**_POSITION, "quantity_unit": "m3", "density_kg_per_m3": 2400.5}),
    refused("no density", {**_POSITION, "quantity_unit": "m3"}),
    refused("units apart", {**_POSITION, "quantity_unit": "m2"}),
    refused("below zero", {**_POSITION, "quantity": -1}),
    refused("unknown stage", {**_POSITION, "stage": "z9"}),
    refused("no unit", {**_POSITION, "quantity_unit": ""}),
    refused("no quantity", {"boq_position_id": UNKNOWN, "material_factor_id": BOOKING_FACTOR}),
    refused("no factor named", {"boq_position_id": UNKNOWN, "quantity": 1, "quantity_unit": "kg"}),
    refused("unknown factor", {**_POSITION, "material_factor_id": UNKNOWN}, 404),
    assigned("unknown inventory", _POSITION, f"{INVENTORIES}/{UNKNOWN}/assign-boq-position", 404),
    assigned("a foreign inventory", _POSITION, who="stranger", expect=404),
]


#: These copy their record to another project, and the ids of the other records are in several tables.
BASE |= {
    f"POST {ONE_INVENTORY}/embodied": f"{INVENTORIES}/{{bookable_id_shared}}/embodied",
    f"POST {ONE_INVENTORY}/embodied/bulk": f"{INVENTORIES}/{{bookable_id_shared}}/embodied/bulk",
    f"POST {ONE_INVENTORY}/assign-boq-position": f"{INVENTORIES}/{{bookable_id_shared}}/assign-boq-position",
    f"PATCH {ROOT}embodied/{{entry_id}}": ROOT + "embodied/{line_id_shared}",
}
#: Readers of the project of the lead.
TIMED_AS = {f"/api/v1/carbon/{path}": "lead" for path in ("inventories/{inventory_id}/hotspots",)}

QUERY = {f"GET {SWAP}": f"?alternative_factor_id={FACTOR}", f"POST {_FLEET}": "?year=2029"}


LIFE = [
    Case(
        "whole life",
        WHOLE_LIFE,
        who="lead",
        check=lambda body: body["study_period_years"] == 70 and body["cost"]["currency"] == "CHF",
    ),
    Case("whole life, priced", WHOLE_LIFE + "?carbon_price_per_tonne=85.50", who="lead"),
    Case("whole life, a price of nothing", WHOLE_LIFE + "?carbon_price_per_tonne=0", who="lead"),
    Case(
        "whole life of nothing",
        ROOT + f"inventories/{BARE}/whole-life",
        check=lambda body: body["cost"]["currency"] == "EUR",
    ),
    Case(
        "whole life, a price below zero", WHOLE_LIFE + "?carbon_price_per_tonne=-1", who="lead", expect=422, by="python"
    ),
    Case("whole life, no price", WHOLE_LIFE + "?carbon_price_per_tonne=x", who="lead", expect=422, by="python"),
    Case("whole life, foreign", WHOLE_LIFE, who="stranger", expect=404),
    Case("energy balance", BALANCE + "?year=2031", check=lambda body: len(body["sites"]) == 3),
    Case(
        "energy balance of everybody",
        BALANCE + "?year=2031",
        who="admin",
        check=lambda body: "heating_oil" in body["by_carrier"],
    ),
    Case("energy balance of nothing", BALANCE + "?year=1999", check=lambda body: body["sites"] == []),
    Case("energy balance, no year", BALANCE, expect=422, by="python"),
    Case("energy balance, a bad year", BALANCE + "?year=1900", expect=422, by="python"),
]


CASES = [
    *COMPUTED,
    *ANALYSIS,
    *LIFE,
    *STAGES,
    *_ON_SITE,
    *OPEN_POINTS,
    *COMPARED,
    *WRITES,
    *ENTRY_WRITES,
    *(of_the_inventory(case) for case in WRITTEN if not case.path.endswith(ODD)),
    *(Case(f"stage left to Python: {query}", f"{EMBODIED}?{query}", expect=400, by="python") for query in ODD),
    Case("stage in capitals", EMBODIED + "?stage=A4", by="python"),
    Case("one stage, a page", EMBODIED + "?stage=a4&limit=50&offset=10", check=lambda body: len(body) == 50),
    Case("largest page of entries", EMBODIED + "?limit=2000", check=lambda body: len(body) >= 600),
    Case("sustainability reports", REPORTS, check=lambda body: len(body) == 4 and body[2]["narrative"] == "Über alles"),
    Case("sustainability reports, foreign", ROOT + "reports?project_id={foreign}", who="stranger", expect=404),
    Case("own company reports", COMPANY, check=years(2041, 2040)),
    Case("every company report", COMPANY, who="admin", check=years(2042, 2041, 2040)),
]

LARGE = [TOTALS, DASHBOARD, EMBODIED + "?limit=2000", EMBODIED + "?stage=a4&limit=500&offset=100"]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "epd: every field", "metadata"),
    as_sent(CASES, "embodied: every field", "metadata"),
]
