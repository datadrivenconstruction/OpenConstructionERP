"""The fleet: machines, telemetry, maintenance, inspections, rentals and logs."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_equipment_damage_report",
    "oe_equipment_telematics_device",
    "oe_equipment_parts_log",
    "oe_equipment_fuel_log",
    "oe_equipment_rental",
    "oe_equipment_inspection",
    "oe_equipment_work_order",
    "oe_equipment_maintenance_schedule",
    "oe_equipment_telemetry",
    "oe_equipment_equipment",
    "oe_equipment_rate_item",
    "oe_equipment_rate_catalogue",
    "oe_equipment_rate_profile",
    "oe_equipment_type",
]
ROOT = "/api/v1/equipment"
FLEET = ROOT + "/equipment/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "e9010000-0000-4000-8000-00000000000{}"
CRANE, BARE, BUSY, ODD, EDGE, ORDER, SCHEDULE = (ID.format(i) for i in range(7))
UNKNOWN = ID.format(9)

FUEL = f"{ROOT}/fuel-logs/?equipment_id="
SPENT = f"{ROOT}/fuel-logs/efficiency?equipment_id={{}}&period_start={{}}&period_end={{}}"
BASE = {
    ROOT + "/fuel-logs/": FUEL + BUSY,
    ROOT + "/fuel-logs/efficiency": SPENT.format(BUSY, "2026-01-01", "2026-12-31"),
    ROOT + "/parts-logs/": f"{ROOT}/parts-logs/?equipment_id={BUSY}",
}

_MACHINES = """
    INSERT INTO oe_equipment_equipment (id, created_at, updated_at, code, name, type_code, ownership, status,
                                        location_lat, hour_meter, odometer_km, depreciation_method, currency, cost_code,
                                        metadata)
    SELECT gen_random_uuid()::text, $1, $1, 'M-' || lpad(i::text, 5, '0'), 'machine ' || i,
           CASE WHEN i % 5 = 0 THEN 'crane' ELSE 'truck' END, CASE WHEN i % 2 = 0 THEN 'owned' ELSE 'rented' END,
           CASE WHEN i % 7 = 0 THEN 'maintenance' ELSE 'active' END, i / 100.0, i, 0, 'linear', 'EUR', '', '{}'
      FROM generate_series(1, $2::int) AS i"""
_READINGS = """
    INSERT INTO oe_equipment_telemetry (id, created_at, updated_at, equipment_id, recorded_at, hour_meter, lat, lng,
                                        fault_codes, source, raw_payload)
    SELECT gen_random_uuid()::text, $1, $1, $2, $1::timestamptz - i * interval '1 minute', i / 4.0, i / 1000.0,
           -i / 1000.0, '["E1"]', 'manual', '{"rpm": 1200}'
      FROM generate_series(1, $3::int) AS i"""
_FUEL = """
    INSERT INTO oe_equipment_fuel_log (id, created_at, updated_at, equipment_id, logged_at, fuel_liters, cost, currency)
    SELECT gen_random_uuid()::text, $1, $1, $2, to_char(date '2026-12-31' - i / 3, 'YYYY-MM-DD'), i / 8.0, i / 3.0,
           'EUR'
      FROM generate_series(1, $3::int) AS i"""


def day(ahead: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=ahead)).isoformat()


async def machine(world: World, code: str, **values: Any) -> str:
    row = {
        "code": code,
        "name": code,
        "type_code": "other",
        "ownership": "owned",
        "status": "active",
        "hour_meter": 0,
        "odometer_km": 0,
        "depreciation_method": "linear",
        "currency": "",
        "cost_code": "",
        "metadata": "{}",
        "created_at": START,
        "updated_at": START,
        **values,
    }
    return await world.add("oe_equipment_equipment", **row)


async def inspection(world: World, valid_until: str, **values: Any) -> str:
    row = {
        "equipment_id": CRANE,
        "inspection_type": "annual",
        "inspected_at": "2026-01-02",
        "valid_until": valid_until,
        "result": "pass",
        **values,
    }
    return await world.add("oe_equipment_inspection", **row)


async def add_odd(world: World) -> None:
    """Values only Python can answer. They are taken away again: the fleet has no projects to hide them in."""
    await machine(world, "ODD", id=ODD, status="odd", metadata='{"required_certificates": [5]}')
    # Already over in the west and not yet in the east, at any hour of the day.
    edge = (datetime.now(UTC) - timedelta(hours=12)).date().isoformat()
    await inspection(world, edge, id=EDGE)


async def remove_odd(world: World) -> None:
    await world.db.execute("DELETE FROM oe_equipment_inspection WHERE id = $1", EDGE)
    await world.db.execute("DELETE FROM oe_equipment_equipment WHERE id = $1", ODD)


RATES = f"{ROOT}/rate-catalogues/"
FAMILY, EARLY, LATE, OTHER, LINKED, UNLINKED_ITEM = (f"e90a0000-0000-4000-8000-00000000000{i}" for i in range(6))


DEVICES = f"{ROOT}/telematics/devices/"


async def devices(world: World) -> None:
    """Devices on machines out on hire in a shared and a foreign project, quiet and heard."""
    now = datetime.now(UTC)
    for equipment, project in ((BARE, "mine"), (BUSY, "foreign")):
        await world.fill(
            "oe_equipment_rental",
            equipment_id=equipment,
            project_id=world.projects[project],
            start_date=(now - timedelta(days=30)).date().isoformat(),
            end_date=None,
            status="active",
        )
    for minutes, equipment, values in (
        (1, CRANE, {"last_seen_at": START}),
        (2, BARE, {"last_seen_at": now - timedelta(days=3, minutes=30)}),
        (3, BARE, {"last_seen_at": now - timedelta(hours=2)}),
        (4, BARE, {"active": False}),
        (5, BUSY, {}),
    ):
        await world.add(
            "oe_equipment_telematics_device",
            equipment_id=equipment,
            label=f"Gerät {minutes}",
            token_hash=f"{minutes:064}",
            token_prefix=f"t{minutes}",
            created_at=START + timedelta(minutes=minutes),
            **{"active": True} | values,
        )


async def rates(world: World) -> None:
    """Two editions of one family and a catalogue of its own, with machines that are billed from them."""
    for key, family, valid, convention, days, currency in (
        (EARLY, FAMILY, "2025-01-01", "average_value", Decimal("21.5"), "EUR"),
        (LATE, FAMILY, "2026-01-01", "average_annual_investment", None, ""),
        (OTHER, OTHER, "2026-01-01", "something_else", Decimal("0"), "CHF"),
    ):
        await world.add(
            "oe_equipment_rate_catalogue",
            id=key,
            family_id=family,
            name=f"Geräte {valid}",
            valid_from=valid,
            interest_convention=convention,
            is_synthetic=key == LATE,
            currency=currency,
            working_days_per_month=days,
            tolerance_pct=Decimal("7.5") if key == EARLY else None,
            standby_factor=Decimal("0.5") if key == EARLY else None,
            created_at=START,
        )
    base = {
        "value": Decimal("100000"),
        "residual": Decimal("10000"),
        "life_years": Decimal("7"),
        "months_per_year": Decimal("9"),
        "interest": Decimal("0.065"),
        "repair": Decimal("0.8"),
    }
    for catalogue, code, values in (
        (EARLY, "K-1", {"hours_per_month": Decimal("170"), "operating_cost_per_hour": Decimal("3.5")}),
        (EARLY, "K-2", {"override_monthly_rate": Decimal("1234.5650"), "hours_per_month": Decimal("0")}),
        (EARLY, "K-3", {"life_years": Decimal("0")}),
        (EARLY, "K-4", {"months_per_year": Decimal("13")}),
        (LATE, "K-1", {"hours_per_month": Decimal("172.5"), "months_per_year": Decimal("12")}),
        (LATE, "K-2", {"value": Decimal("0"), "residual": Decimal("0"), "repair": Decimal("0")}),
        (OTHER, "K-1", {}),
    ):
        await world.add(
            "oe_equipment_rate_item",
            id=LINKED if (catalogue, code) == (EARLY, "K-1") else str(uuid.uuid4()),
            catalogue_id=catalogue,
            code=code,
            name=f"Kran {code}",
            **base | values,
        )
    await world.db.execute("UPDATE oe_equipment_equipment SET rate_item_id = $1 WHERE id = $2", LINKED, CRANE)
    for name, extra in (("Liste B", {"decimal_comma": True}), ("Liste A", {"layout_key": "bgl"})):
        await world.add(
            "oe_equipment_rate_profile",
            name=name,
            mapping=json.dumps({"value": "Neuwert", "code": "Nr."}),
            percent_fields=json.dumps(["interest"]),
            **{"layout_key": "own", "decimal_comma": False} | extra,
        )


async def seed(world: World) -> None:
    many = min(world.scale, 5000)
    await world.db.execute(_MACHINES, START, many)
    for code, values in (
        ("crane", {"name": "Kran \u2013 Türme", "category": "lifting"}),
        (
            "truck",
            {
                "name": "truck",
                "category": "",
                "default_service_interval_hours": Decimal("250.5"),
                "default_service_interval_km": Decimal("0"),
                "default_inspection_interval_days": 365,
                "description": "",
            },
        ),
    ):
        await world.add("oe_equipment_type", code=code, **values)
    await machine(
        world,
        "A-1",
        id=CRANE,
        name='Turmkran "Süd"\n',
        type_code="tower",
        manufacturer="a",
        model="b",
        serial="c",
        year=2019,
        ownership="leased",
        status="retired",
        location_lat=52.520006599999995,
        location_lng=-13.0,
        hour_meter=Decimal("1234.5678"),
        odometer_km=Decimal("99999999999999.9999"),
        last_telemetry_at=START + timedelta(microseconds=120),
        purchase_date="2019-04-01",
        purchase_value=Decimal("250000"),
        useful_life_years=12,
        residual_value=Decimal("0"),
        currency="EUR",
        notes="",
        cost_code="300.1",
        emission_class="V",
        holding_cost_per_month=Decimal("10.1"),
        market_hire_rate_per_day=Decimal("-0.0001"),
        metadata=json.dumps({"z": 0.5, "required_certificates": [" Crane A ", "CRANE A", "", "Lift"], "a": None}),
    )
    await machine(world, "A-2", id=BARE, status="retired")
    await machine(world, "A-3", id=BUSY, status="active")

    await world.db.execute(_READINGS, START, BUSY, many)
    await world.db.execute(_FUEL, START, BUSY, many)
    await world.add(
        "oe_equipment_telemetry",
        equipment_id=CRANE,
        recorded_at=START + timedelta(microseconds=5),
        fuel_level=Decimal("0"),
        hour_meter=Decimal("1.5"),
        odometer_km=Decimal("2"),
        lat=0.0,
        lng=0.1 + 0.2,
        engine_status="on",
        idle_hours=Decimal("3"),
        fuel_used_l=Decimal("4.25"),
        fault_codes='["P0", "ä"]',
        source="api",
        raw_payload='{"b": 1.25, "a": [true]}',
    )
    for at, values in enumerate(
        (
            {"id": SCHEDULE, "trigger_type": "hours", "trigger_threshold": 250, "next_due_meter": Decimal("1500.5")},
            {"trigger_type": "date", "trigger_threshold": 0, "next_due_date": "2027-01-01", "last_completed_at": ""},
            {"trigger_type": "km", "trigger_threshold": 1, "last_completed_meter": 7, "active": False},
        )
    ):
        row = {"equipment_id": CRANE, "description": f"service {at}", "active": True, **values}
        await world.add("oe_equipment_maintenance_schedule", **row)
    await world.add(
        "oe_equipment_maintenance_schedule",
        equipment_id=BUSY,
        trigger_type="hours",
        trigger_threshold=1,
        description="",
        active=True,
    )
    for at in range(60):
        row: dict[str, Any] = {
            "equipment_id": BUSY,
            "status": "completed" if at % 4 else "scheduled",
            "cost": Decimal(at) / 3,
            "currency": "EUR",
            "metadata": "{}",
            # Three at a time share their moment.
            "created_at": START - timedelta(minutes=at // 3),
        }
        await world.add("oe_equipment_work_order", **row)
    await world.add(
        "oe_equipment_work_order",
        id=ORDER,
        equipment_id=CRANE,
        schedule_id=SCHEDULE,
        scheduled_for="2026-05-01",
        completed_at="2026-05-02",
        status="in_progress",
        technician_id=world.people["ann"],
        work_summary="Öl",
        cost=Decimal("12.5"),
        currency="",
        metadata='{"b": 1, "a": 2.5}',
        created_at=START + timedelta(days=1),
    )
    for ahead in (-400, -5, 10, 10, 25, 40, 200, 360, 400):
        await inspection(world, day(ahead), inspected_at=f"2026-01-{abs(ahead) % 28 + 1:02}")
    await inspection(
        world,
        day(3),
        equipment_id=BARE,
        inspector_name="Ü",
        result="fail",
        notes="",
        certificate_url="https://example.org/c",
        approved_by=world.people["ben"],
    )
    for project in ("shared", "foreign"):
        for at in range(60):
            await world.add(
                "oe_equipment_rental",
                equipment_id=CRANE if at % 5 else BARE,
                project_id=world.projects[project],
                start_date=f"2026-{at // 5 + 1:02}-01",
                end_date=None if at % 3 else "2026-12-24",
                internal_rate_per_day=Decimal("100.5") * at,
                internal_rate_per_hour=0,
                currency="EUR",
                status="returned" if at % 4 else "active",
                billing_calculated_at=None if at % 2 else "2026-06-01",
                metadata='{"n": 1}',
            )
    for at, values in enumerate(
        (
            {"fuel_liters": 0, "cost": 0, "logged_at": "2026-02-01"},
            {
                "fuel_liters": Decimal("80.25"),
                "cost": Decimal("120.99"),
                "logged_at": "2026-03-01",
                "hour_meter_at_fill": Decimal("5"),
                "odometer_km_at_fill": 0,
                "supplier": "S",
                "fuel_type": "diesel",
            },
            {"fuel_liters": Decimal("-80.25"), "cost": 1, "logged_at": "2026-03-01"},
        )
    ):
        await world.add("oe_equipment_fuel_log", equipment_id=CRANE, currency="", created_at=START, **values)
        for machine_id in (CRANE, BUSY):
            await world.add(
                "oe_equipment_parts_log",
                equipment_id=machine_id,
                work_order_id=ORDER if at == 1 else None,
                part_number=f"P-{at}",
                description="",
                quantity=Decimal("1.5") * at,
                unit_cost=Decimal("0.0001"),
                currency="EUR",
                logged_at="2026-01-01" if at else None,
                created_at=START + timedelta(minutes=at // 2),
            )
        await world.add(
            "oe_equipment_damage_report",
            equipment_id=CRANE if at else BARE,
            reported_at="2026-04-01" if at else "2026-04-02",
            reported_by=world.people["ann"] if at else None,
            severity="major",
            description=f"damage {at}",
            photos='["p/1.jpg"]' if at else "[]",
            repair_cost_estimate=Decimal("99.99") if at else None,
            currency="",
            status="repaired" if at == 1 else "reported",
            work_order_id=ORDER if at == 1 else None,
        )
    for table in TABLES:
        await world.db.execute(f"ANALYZE {table}")
    await rates(world)
    await devices(world)


def codes(*wanted: str):  # noqa: ANN201
    return lambda body: [item["code"] for item in body["items"]] == list(wanted) and body["total"] == len(wanted)


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


EMPTY = [
    Case("no machines", FLEET, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 50}),
    Case("no types", ROOT + "/types/", check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 0}),
    Case("nothing runs out", ROOT + "/inspections/expiring", check=size(0)),
    Case("no fuel", FUEL + CRANE, check=lambda body: body["total"] == 0),
    Case(
        "no fuel used",
        SPENT.format(CRANE, "2026-01-01", "2026-12-31"),
        check=lambda body: body == {"liters": "0", "cost": "0"},
    ),
]
ORDERS = ROOT + "/maintenance-work-orders/"
SCHEDULES = ROOT + "/maintenance-schedules/"
INSPECTIONS = ROOT + "/inspections/"
EXPIRING = ROOT + "/inspections/expiring"
RENTALS = ROOT + "/rentals/?project_id="
PARTS = ROOT + "/parts-logs/?equipment_id="
DAMAGE = ROOT + "/damage-reports/"
CASES = [
    Case("types", ROOT + "/types/", check=codes("crane", "truck")),
    Case("types, German", ROOT + "/types/", headers={"Accept-Language": "de"}),
    Case("the fleet", FLEET, check=lambda body: body["items"][0]["code"] == "A-1" and len(body["items"]) == 50),
    Case("a page", FLEET + "?limit=3&offset=2", check=lambda body: len(body["items"]) == 3 and body["offset"] == 2),
    Case("the largest page", FLEET + "?limit=500"),
    Case("a page after the end", FLEET + "?offset=1000000", check=lambda body: body["items"] == []),
    Case("by status", FLEET + "?status=retired", check=codes("A-1", "A-2")),
    Case("by type", FLEET + "?type=tower", check=codes("A-1")),
    Case("by ownership", FLEET + "?ownership=leased", check=codes("A-1")),
    Case("all filters", FLEET + "?status=maintenance&type=crane&ownership=rented&limit=5"),
    Case("by an empty status", FLEET + "?status=", check=codes()),
    *(
        Case(f"fleet with {query}", f"{FLEET}?{query}", expect=422, by="python")
        for query in ("limit=0", "limit=501", "offset=-1", "limit=x")
    ),
    Case("a project the route does not know", FLEET + "?project_id={foreign}", by="python"),
    Case("one machine", FLEET + CRANE, check=lambda body: body["required_certificates"] == ["Crane A", "Lift"]),
    Case("a bare machine", FLEET + BARE, check=lambda body: body["hour_meter"] == "0.0000"),
    Case("unknown machine", FLEET + UNKNOWN, expect=404),
    Case("machine id that is none", FLEET + "nothing", expect=0, by="python"),
    Case("machine id in capitals", FLEET + CRANE.upper(), by="python"),
    Case("telemetry", f"{FLEET}{BUSY}/telemetry", check=size(500)),
    Case("a few readings", f"{FLEET}{BUSY}/telemetry?limit=3", check=size(3)),
    Case("a full reading", f"{FLEET}{CRANE}/telemetry", check=lambda body: body[0]["fuel_level"] == "0.0000"),
    Case("telemetry of an unknown machine", f"{FLEET}{UNKNOWN}/telemetry", check=size(0)),
    Case("telemetry since", f"{FLEET}{BUSY}/telemetry?since=2026-05-06T07:00:00Z", by="python"),
    Case("too many readings", f"{FLEET}{BUSY}/telemetry?limit=5001", expect=422, by="python"),
    Case("active schedules", SCHEDULES, check=size(3)),
    Case("schedules of a machine", f"{SCHEDULES}?equipment_id={CRANE}", check=size(3)),
    Case("schedules of an unknown machine", f"{SCHEDULES}?equipment_id={UNKNOWN}", check=size(0)),
    Case("schedules of nothing", SCHEDULES + "?equipment_id=x", expect=422, by="python"),
    Case("work orders", ORDERS, check=lambda body: body["total"] == 61 and len(body["items"]) == 50),
    Case("work orders, last page", ORDERS + "?limit=20&offset=50", check=lambda body: len(body["items"]) == 11),
    Case("work orders of a machine", f"{ORDERS}?equipment_id={CRANE}", check=lambda body: body["total"] == 1),
    Case("scheduled work orders", f"{ORDERS}?equipment_id={BUSY}&status=scheduled&limit=4"),
    Case("work orders of nothing", ORDERS + "?equipment_id=", expect=422, by="python"),
    Case("inspections of a year", INSPECTIONS, check=size(7)),
    Case("inspections of a machine", f"{INSPECTIONS}?equipment_id={CRANE}", check=size(9)),
    Case("inspections of an unknown machine", f"{INSPECTIONS}?equipment_id={UNKNOWN}", check=size(0)),
    Case("inspections of nothing", INSPECTIONS + "?equipment_id=x", expect=422, by="python"),
    Case("runs out soon", EXPIRING, check=size(4)),
    Case("runs out in two weeks", EXPIRING + "?days=14", check=size(3)),
    Case("runs out within a year", EXPIRING + "?days=365", check=size(7)),
    *(Case(f"runs out in {days} days", f"{EXPIRING}?days={days}", expect=422, by="python") for days in (0, 366, "x")),
    Case("rentals", RENTALS + "{shared}", check=size(50)),
    Case("rentals, last page", RENTALS + "{shared}&limit=500&offset=55", check=size(5)),
    Case("active rentals", RENTALS + "{shared}&status=active", check=size(15)),
    Case("rentals of a machine", RENTALS + "{shared}&status=returned&equipment_id=" + BARE),
    Case("rentals of a foreign project", RENTALS + "{foreign}", who="stranger", expect=404),
    Case("a bad page of a foreign project", RENTALS + "{foreign}&limit=0", who="stranger", expect=422, by="python"),
    Case("rentals of every project", ROOT + "/rentals/", by="python"),
    Case("fuel", FUEL + BUSY, check=lambda body: len(body["items"]) == 50),
    Case("fuel, a page", FUEL + BUSY + "&limit=7&offset=11", check=lambda body: len(body["items"]) == 7),
    Case("fuel of the crane", FUEL + CRANE, check=lambda body: body["total"] == 3),
    Case("fuel of no machine", ROOT + "/fuel-logs/", expect=422, by="python"),
    Case("fuel used", SPENT.format(BUSY, "2026-06-01", "2026-06-30")),
    Case(
        "nothing but zeros used",
        SPENT.format(CRANE, "2026-02-01", "2026-02-28"),
        check=lambda body: body == {"liters": "0", "cost": "0"},
    ),
    Case(
        "fuel that adds up to nothing",
        SPENT.format(CRANE, "2026-01-01", "2026-12-31"),
        check=lambda body: body == {"liters": "0.0000", "cost": "121.9900"},
    ),
    Case("fuel used on days that do not exist", SPENT.format(CRANE, "2026-02-30", "2026-99-99")),
    Case("fuel used from no day", SPENT.format(CRANE, "2026-2-1", "2026-12-31"), expect=422, by="python"),
    Case("parts", PARTS + CRANE, check=size(3)),
    Case("parts, a page", PARTS + BUSY + "&limit=1&offset=1", check=size(1)),
    Case("parts of an unknown machine", PARTS + UNKNOWN, check=size(0)),
    Case("parts of no machine", ROOT + "/parts-logs/", expect=422, by="python"),
    Case("damage", DAMAGE, check=lambda body: [row["description"] for row in body][0] == "damage 0"),
    Case("damage of a machine", f"{DAMAGE}?equipment_id={CRANE}", check=size(2)),
    Case("repaired damage", DAMAGE + "?status=repaired", check=size(1)),
    Case("damage, a page", DAMAGE + "?limit=1&offset=2", check=size(1)),
    Case("a certificate that is no text", FLEET + ODD, by="python", before=add_odd),
    Case("a fleet with such a certificate", FLEET + "?status=odd", by="python"),
    Case("an inspection that runs out today somewhere", EXPIRING, by="python"),
    Case("and within the year", INSPECTIONS, by="python"),
    Case("the odd rows are gone", EXPIRING, before=remove_odd, check=size(4)),
    Case("catalogues", RATES, check=lambda body: body["total"] == 3),
    Case("catalogues, a page", RATES + "?limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
    Case("catalogues, past the end", RATES + "?offset=50", check=lambda body: body["items"] == []),
    Case("catalogues, too many", RATES + "?limit=501", expect=422, by="python"),
    Case("catalogues, no sign-in", RATES, who=None, expect=401),
    Case("catalogues, a role without the permission", RATES, who="nobody", expect=403),
    Case("a catalogue", f"{RATES}{EARLY}/", check=lambda body: len(body["items"]) == 4 and body["superseded"]),
    Case("a later catalogue", f"{RATES}{LATE}/", check=lambda body: len(body["items"]) == 2),
    Case("a catalogue of an unknown convention", f"{RATES}{OTHER}/"),
    Case("a catalogue, unknown", f"{RATES}{UNKNOWN}/", expect=404, by="python"),
    Case("a catalogue, no sign-in", f"{RATES}{EARLY}/", who=None, expect=401),
    Case("profiles", RATES + "profiles/", check=lambda body: body["total"] == 2),
    Case("profiles, a page", RATES + "profiles/?limit=1&offset=1"),
    Case("profiles, a role without the permission", RATES + "profiles/", who="nobody", expect=403),
    Case("rental defaults", f"{RATES}rental-defaults/?equipment_id={CRANE}", check=lambda body: body["item_id"]),
    Case("rental defaults of a machine without a rate", f"{RATES}rental-defaults/?equipment_id={BARE}"),
    Case("rental defaults, unknown", f"{RATES}rental-defaults/?equipment_id={UNKNOWN}", expect=404, by="python"),
    Case("rental defaults, no machine", RATES + "rental-defaults/", expect=422, by="python"),
    Case("rental defaults, no sign-in", f"{RATES}rental-defaults/?equipment_id={CRANE}", who=None, expect=401),
    Case("devices", DEVICES, check=lambda body: body["total"] == 5),
    Case("devices of a machine", f"{DEVICES}?equipment_id={BARE}", check=lambda body: body["total"] == 3),
    Case("devices of a project", DEVICES + "?project_id={mine}", check=lambda body: body["total"] == 3),
    Case("devices, a page", DEVICES + "?limit=2&offset=1", check=lambda body: len(body["items"]) == 2),
    Case("devices, too many", DEVICES + "?limit=101", expect=422, by="python"),
    Case("devices of a foreign project", DEVICES + "?project_id={foreign}", expect=404),
    Case("devices, an outsider", DEVICES + "?project_id={mine}", who="stranger", expect=404),
    Case("devices, no sign-in", DEVICES, who=None, expect=401),
    Case("devices, a role without the permission", DEVICES, who="nobody", expect=403),
]
