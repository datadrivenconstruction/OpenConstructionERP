"""Carbon: the generated rows and cases, long lists, the stage filter, the reports, and the writes."""

import json
import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.carbon import CASES as WRITTEN
from generated.carbon import ROWS
from kit import UNKNOWN, Case, Reader, World, put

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


#: The record of each project: one id for every table, each under the name its route has in the path.
RECORD = {
    project: f"ca4b0000-0000-4000-8000-00000000000{number}"
    for number, project in enumerate(("own", "shared", "company", "foreign", "archived"), 1)
}
NAMES = ("inventory_id", "target_id", "report_id", "entry_id")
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
        created_at=early,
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
        for name in NAMES:
            key = f"{name}_{project}"
            _BEFORE[key] = world.objects.get(key)
            world.objects[key] = id


async def leave(world: World) -> None:
    for key, id in _BEFORE.items():
        if id is None:
            world.objects.pop(key, None)
        else:
            world.objects[key] = id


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
    ("operational-carbon", "oe_carbon_operational_entry"),
    ("life-cycle-cost", "oe_carbon_lcc_entry"),
)
ONE_ACTIVITY = ACTIVITIES + "/{activity_id}"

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
}
RECORDS = {
    **{f"{method} {path}": True for path in (ONE_INVENTORY, ONE_TARGET, ONE_REPORT) for method in ("PATCH", "DELETE")},
    **{f"DELETE {ROOT}{root}/{{entry_id}}": True for root, _ in ENTRY_ROOTS},
}
BASE |= {
    f"PATCH {ONE_FACTOR}": f"{FACTORS}/{FACTOR}",
    f"DELETE {ONE_FACTOR}": f"{FACTORS}/{FACTOR}",
    f"DELETE {ONE_ACTIVITY}": f"{ACTIVITIES}/{MANAGERS_ACTIVITY}",
}
READERS = {f"DELETE {ONE_ACTIVITY}": Reader(("manager",), refused=404, by="rust")}
GERMAN = {"Accept-Language": "de"}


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
    return [
        patch(f"{table}: every field", one, full, table, **how),
        patch(f"{table}: the same twice", one, full, table, again=200, leaves={f"UPDATE {table}": 2}, **how),
        patch(f"{table}: the same at once", one, full, table, together=3, **how),
        patch(f"{table}: nulls", one, cleared, table, **how),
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
        leaves={f"DELETE {table}": 1 for _, table in ENTRY_ROOTS} | {"DELETE oe_carbon_inventory": 1},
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

CASES = [
    *COMPUTED,
    *WRITES,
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
