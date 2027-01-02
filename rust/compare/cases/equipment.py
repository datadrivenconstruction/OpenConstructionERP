"""The fleet: machines, telemetry, maintenance, inspections, rentals and logs."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_equipment_damage_report",
    "oe_equipment_utilisation_day",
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
    "oe_equipment_rate_item",
    "oe_equipment_rate_catalogue",
    "oe_equipment_rate_profile",
]
ROOT = "/api/v1/equipment"
FLEET = ROOT + "/equipment/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "e9010000-0000-4000-8000-00000000000{}"
CRANE, BARE, BUSY, ODD, EDGE, ORDER, SCHEDULE = (ID.format(i) for i in range(7))
UNKNOWN = ID.format(9)
MORE = "e9010000-0000-4000-8000-0000000001{:02}"
DOOMED, SPARE_TYPE, CRANE_TYPE, TABLE_ID, ITEM = (MORE.format(i) for i in range(5))
BY_DATE, BY_KM, DATE_ORDER, KM_ORDER, PLAIN_ORDER, DONE_ORDER, DROPPED_ORDER = (
    MORE.format(i) for i in range(5, 12)
)
DOOMED_ORDER, DOOMED_SCHEDULE, DOOMED_INSPECTION, DOOMED_FUEL, DOOMED_DAMAGE = (
    MORE.format(i) for i in range(12, 17)
)
OLD_TABLE, NEW_TABLE, OLD_ITEM, NEW_ITEM, MANUAL_ITEM = (
    MORE.format(i) for i in range(17, 22)
)

FUEL = f"{ROOT}/fuel-logs/?equipment_id="
SPENT = (
    f"{ROOT}/fuel-logs/efficiency?equipment_id={{}}&period_start={{}}&period_end={{}}"
)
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
    await machine(
        world, "ODD", id=ODD, status="odd", metadata='{"required_certificates": [5]}'
    )
    # Already over in the west and not yet in the east, at any hour of the day.
    edge = (datetime.now(UTC) - timedelta(hours=12)).date().isoformat()
    await inspection(world, edge, id=EDGE)


async def remove_odd(world: World) -> None:
    await world.db.execute("DELETE FROM oe_equipment_inspection WHERE id = $1", EDGE)
    await world.db.execute("DELETE FROM oe_equipment_equipment WHERE id = $1", ODD)


RATES = f"{ROOT}/rate-catalogues/"
FAMILY, EARLY, LATE, OTHER, LINKED, UNLINKED_ITEM = (
    f"e90a0000-0000-4000-8000-00000000000{i}" for i in range(6)
)


DEVICES = f"{ROOT}/telematics/devices/"


async def devices(world: World) -> None:
    """Devices quiet and heard on the one machine with a single rental, and idle ones elsewhere."""
    now = datetime.now(UTC)
    await world.fill(
        "oe_equipment_rental",
        equipment_id=BUSY,
        project_id=world.projects["mine"],
        start_date=(now - timedelta(days=30)).date().isoformat(),
        end_date=None,
        status="active",
    )
    for minutes, equipment, values in (
        (1, CRANE, {"last_seen_at": START, "active": False}),
        (2, BUSY, {"last_seen_at": now - timedelta(days=3, minutes=30)}),
        (3, BUSY, {"last_seen_at": now - timedelta(hours=2)}),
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
        (
            EARLY,
            "K-1",
            {
                "hours_per_month": Decimal("170"),
                "operating_cost_per_hour": Decimal("3.5"),
            },
        ),
        (
            EARLY,
            "K-2",
            {
                "override_monthly_rate": Decimal("1234.5650"),
                "hours_per_month": Decimal("0"),
            },
        ),
        (EARLY, "K-3", {"life_years": Decimal("0")}),
        (EARLY, "K-4", {"months_per_year": Decimal("13")}),
        (
            LATE,
            "K-1",
            {"hours_per_month": Decimal("172.5"), "months_per_year": Decimal("12")},
        ),
        (
            LATE,
            "K-2",
            {"value": Decimal("0"), "residual": Decimal("0"), "repair": Decimal("0")},
        ),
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
    await world.db.execute(
        "UPDATE oe_equipment_equipment SET rate_item_id = $1 WHERE id = $2",
        LINKED,
        CRANE,
    )
    for name, extra in (
        ("Liste B", {"decimal_comma": True}),
        ("Liste A", {"layout_key": "bgl"}),
    ):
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
        await world.add(
            "oe_equipment_type",
            code=code,
            **({"id": CRANE_TYPE} if code == "crane" else {}),
            **values,
        )
    await world.add(
        "oe_equipment_type", id=SPARE_TYPE, code="spare", name="Spare", category="other"
    )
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
        metadata=json.dumps(
            {
                "z": 0.5,
                "required_certificates": [" Crane A ", "CRANE A", "", "Lift"],
                "a": None,
            }
        ),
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
            {
                "id": SCHEDULE,
                "trigger_type": "hours",
                "trigger_threshold": 250,
                "next_due_meter": Decimal("1500.5"),
            },
            {
                "trigger_type": "date",
                "trigger_threshold": 0,
                "next_due_date": "2027-01-01",
                "last_completed_at": "",
            },
            {
                "trigger_type": "km",
                "trigger_threshold": 1,
                "last_completed_meter": 7,
                "active": False,
            },
        )
    ):
        row = {
            "equipment_id": CRANE,
            "description": f"service {at}",
            "active": True,
            **values,
        }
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
        await inspection(
            world, day(ahead), inspected_at=f"2026-01-{abs(ahead) % 28 + 1:02}"
        )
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
        await world.add(
            "oe_equipment_fuel_log",
            equipment_id=CRANE,
            currency="",
            created_at=START,
            **values,
        )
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
    await to_write(world)
    for table in TABLES:
        await world.db.execute(f"ANALYZE {table}")
    await rates(world)
    await devices(world)


async def to_write(world: World) -> None:
    """What only the writes need. The read cases count none of it but the work orders and the spare type."""
    await world.add(
        "oe_equipment_rate_catalogue",
        id=TABLE_ID,
        family_id=TABLE_ID,
        name="Demo fleet rates (USD)",
        source_label="",
        licence_note="",
        currency="USD",
        valid_from="2026-01-01",
        interest_convention="average_value",
        is_synthetic=True,
        working_days_per_month=Decimal("20"),
        standby_factor=Decimal("0.5"),
    )
    await world.add(
        "oe_equipment_rate_item",
        id=ITEM,
        catalogue_id=TABLE_ID,
        code="X-1",
        name="Item",
        category="",
        size_key="",
        value=Decimal("1000"),
        residual=Decimal("0"),
        life_years=Decimal("5"),
        months_per_year=Decimal("10"),
        interest=Decimal("0.05"),
        repair=Decimal("0.5"),
    )
    await world.add(
        "oe_equipment_rate_profile",
        name="mine layout",
        layout_key="own",
        mapping='{"code": "Nr", "value": "Price"}',
        decimal_comma=False,
        percent_fields='["interest", "repair"]',
    )
    await world.add(
        "oe_equipment_rate_profile",
        name="plain",
        layout_key="",
        mapping="{}",
        decimal_comma=False,
        percent_fields="[]",
    )

    # A table with a newer version, whose machines are in use.
    for id, valid_from, convention in (
        (OLD_TABLE, "2025-01-01", "average_value"),
        (NEW_TABLE, "2026-01-01", "average_annual_investment"),
    ):
        await world.add(
            "oe_equipment_rate_catalogue",
            id=id,
            family_id=OLD_TABLE,
            name="Fleet",
            source_label="",
            licence_note="",
            currency="EUR",
            valid_from=valid_from,
            interest_convention=convention,
            is_synthetic=False,
            standby_factor=Decimal("0.5"),
        )
    for id, catalogue_id, code, extra in (
        (OLD_ITEM, OLD_TABLE, "E", {}),
        (
            NEW_ITEM,
            NEW_TABLE,
            "E",
            {
                "operating_cost_per_hour": Decimal("12.5"),
                "hours_per_month": Decimal("170"),
            },
        ),
        (
            MANUAL_ITEM,
            NEW_TABLE,
            "M",
            {"override_monthly_rate": Decimal("1000"), "hours_per_month": Decimal("3")},
        ),
    ):
        await world.add(
            "oe_equipment_rate_item",
            id=id,
            catalogue_id=catalogue_id,
            code=code,
            name=code,
            category="",
            size_key="",
            value=Decimal("180000"),
            residual=Decimal("18000"),
            life_years=Decimal("6"),
            months_per_year=Decimal("10"),
            interest=Decimal("0.06"),
            repair=Decimal("0.6"),
            **extra,
        )
    await world.db.execute(
        "UPDATE oe_equipment_equipment SET rate_item_id = $1 WHERE id = $2",
        MANUAL_ITEM,
        BARE,
    )

    # A machine with one row of everything that goes with it.
    await machine(world, "Z-DEL", id=DOOMED, status="active", rate_item_id=NEW_ITEM)
    await world.add(
        "oe_equipment_telemetry",
        equipment_id=DOOMED,
        recorded_at=datetime(2010, 1, 1, tzinfo=UTC),
        fault_codes="[]",
        source="manual",
        raw_payload="{}",
    )
    await world.add(
        "oe_equipment_maintenance_schedule",
        id=DOOMED_SCHEDULE,
        equipment_id=DOOMED,
        trigger_type="hours",
        trigger_threshold=1,
        description="",
        active=False,
    )
    await inspection(world, day(-400), id=DOOMED_INSPECTION, equipment_id=DOOMED)
    await world.add(
        "oe_equipment_rental",
        equipment_id=DOOMED,
        project_id=world.projects["foreign"],
        start_date="2020-01-01",
        internal_rate_per_day=1,
        internal_rate_per_hour=0,
        currency="",
        status="returned",
        metadata="{}",
    )
    await world.add(
        "oe_equipment_fuel_log",
        id=DOOMED_FUEL,
        equipment_id=DOOMED,
        logged_at="2020-01-01",
        fuel_liters=1,
        cost=1,
        currency="",
    )
    await world.add(
        "oe_equipment_parts_log",
        equipment_id=DOOMED,
        part_number="P",
        description="",
        quantity=1,
        unit_cost=1,
        currency="",
    )
    await world.add(
        "oe_equipment_damage_report",
        id=DOOMED_DAMAGE,
        equipment_id=DOOMED,
        reported_at="2020-01-01",
        severity="minor",
        description="scratch",
        photos="[]",
        currency="",
        status="reported",
    )

    for id, trigger, threshold in ((BY_DATE, "date", 30), (BY_KM, "km", 500)):
        await world.add(
            "oe_equipment_maintenance_schedule",
            id=id,
            equipment_id=BARE,
            trigger_type=trigger,
            trigger_threshold=threshold,
            description="",
            active=False,
        )
    for id, machine_id, schedule, status in (
        (DATE_ORDER, BARE, BY_DATE, "scheduled"),
        (KM_ORDER, BARE, BY_KM, "in_progress"),
        (PLAIN_ORDER, BARE, None, "scheduled"),
        (DONE_ORDER, BARE, None, "completed"),
        (DROPPED_ORDER, BARE, None, "cancelled"),
        (DOOMED_ORDER, DOOMED, None, "scheduled"),
    ):
        await world.add(
            "oe_equipment_work_order",
            id=id,
            equipment_id=machine_id,
            schedule_id=schedule,
            status=status,
            cost=0,
            currency="",
            metadata="{}",
            created_at=START - timedelta(days=30),
        )

    # One rental in every project a case asks about: two of the many, three of their own.
    for project in ("shared", "foreign"):
        world.objects[f"rental_id_{project}"] = await world.db.fetchval(
            "SELECT id FROM oe_equipment_rental WHERE project_id = $1 AND equipment_id <> $2 "
            "ORDER BY start_date, id LIMIT 1",
            world.projects[project],
            DOOMED,
        )
    for project, machine_id in (("own", CRANE), ("company", BARE), ("archived", BARE)):
        world.objects[f"rental_id_{project}"] = await world.add(
            "oe_equipment_rental",
            equipment_id=machine_id,
            project_id=world.projects[project],
            start_date="2026-01-01",
            internal_rate_per_day=10,
            internal_rate_per_hour=0,
            currency="EUR",
            status="active",
            metadata='{"n": 2}',
        )


def codes(*wanted: str):  # noqa: ANN201
    return lambda body: (
        [item["code"] for item in body["items"]] == list(wanted)
        and body["total"] == len(wanted)
    )


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


EMPTY = [
    Case(
        "no machines",
        FLEET,
        check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 50},
    ),
    Case(
        "no types",
        ROOT + "/types/",
        check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 0},
    ),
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
    Case("types", ROOT + "/types/", check=codes("crane", "spare", "truck")),
    Case("types, German", ROOT + "/types/", headers={"Accept-Language": "de"}),
    Case(
        "the fleet",
        FLEET,
        check=lambda body: (
            body["items"][0]["code"] == "A-1" and len(body["items"]) == 50
        ),
    ),
    Case(
        "a page",
        FLEET + "?limit=3&offset=2",
        check=lambda body: len(body["items"]) == 3 and body["offset"] == 2,
    ),
    Case("the largest page", FLEET + "?limit=500"),
    Case(
        "a page after the end",
        FLEET + "?offset=1000000",
        check=lambda body: body["items"] == [],
    ),
    Case("by status", FLEET + "?status=retired", check=codes("A-1", "A-2")),
    Case("by type", FLEET + "?type=tower", check=codes("A-1")),
    Case("by ownership", FLEET + "?ownership=leased", check=codes("A-1")),
    Case(
        "all filters", FLEET + "?status=maintenance&type=crane&ownership=rented&limit=5"
    ),
    Case("by an empty status", FLEET + "?status=", check=codes()),
    *(
        Case(f"fleet with {query}", f"{FLEET}?{query}", expect=422, by="python")
        for query in ("limit=0", "limit=501", "offset=-1", "limit=x")
    ),
    Case(
        "a project the route does not know",
        FLEET + "?project_id={foreign}",
        by="python",
    ),
    Case(
        "one machine",
        FLEET + CRANE,
        check=lambda body: body["required_certificates"] == ["Crane A", "Lift"],
    ),
    Case(
        "a bare machine",
        FLEET + BARE,
        check=lambda body: body["hour_meter"] == "0.0000",
    ),
    Case("unknown machine", FLEET + UNKNOWN, expect=404),
    Case("machine id that is none", FLEET + "nothing", expect=0, by="python"),
    Case("machine id in capitals", FLEET + CRANE.upper(), by="python"),
    Case("telemetry", f"{FLEET}{BUSY}/telemetry", check=size(500)),
    Case("a few readings", f"{FLEET}{BUSY}/telemetry?limit=3", check=size(3)),
    Case(
        "a full reading",
        f"{FLEET}{CRANE}/telemetry",
        check=lambda body: body[0]["fuel_level"] == "0.0000",
    ),
    Case(
        "telemetry of an unknown machine", f"{FLEET}{UNKNOWN}/telemetry", check=size(0)
    ),
    Case(
        "telemetry since",
        f"{FLEET}{BUSY}/telemetry?since=2026-05-06T07:00:00Z",
        by="python",
    ),
    Case(
        "too many readings",
        f"{FLEET}{BUSY}/telemetry?limit=5001",
        expect=422,
        by="python",
    ),
    Case("active schedules", SCHEDULES, check=size(3)),
    Case("schedules of a machine", f"{SCHEDULES}?equipment_id={CRANE}", check=size(3)),
    Case(
        "schedules of an unknown machine",
        f"{SCHEDULES}?equipment_id={UNKNOWN}",
        check=size(0),
    ),
    Case(
        "schedules of nothing", SCHEDULES + "?equipment_id=x", expect=422, by="python"
    ),
    Case(
        "work orders",
        ORDERS,
        check=lambda body: body["total"] == 67 and len(body["items"]) == 50,
    ),
    Case(
        "work orders, last page",
        ORDERS + "?limit=20&offset=50",
        check=lambda body: len(body["items"]) == 17,
    ),
    Case(
        "work orders of a machine",
        f"{ORDERS}?equipment_id={CRANE}",
        check=lambda body: body["total"] == 1,
    ),
    Case(
        "scheduled work orders",
        f"{ORDERS}?equipment_id={BUSY}&status=scheduled&limit=4",
    ),
    Case("work orders of nothing", ORDERS + "?equipment_id=", expect=422, by="python"),
    Case("inspections of a year", INSPECTIONS, check=size(7)),
    Case(
        "inspections of a machine", f"{INSPECTIONS}?equipment_id={CRANE}", check=size(9)
    ),
    Case(
        "inspections of an unknown machine",
        f"{INSPECTIONS}?equipment_id={UNKNOWN}",
        check=size(0),
    ),
    Case(
        "inspections of nothing",
        INSPECTIONS + "?equipment_id=x",
        expect=422,
        by="python",
    ),
    Case("runs out soon", EXPIRING, check=size(4)),
    Case("runs out in two weeks", EXPIRING + "?days=14", check=size(3)),
    Case("runs out within a year", EXPIRING + "?days=365", check=size(7)),
    *(
        Case(
            f"runs out in {days} days",
            f"{EXPIRING}?days={days}",
            expect=422,
            by="python",
        )
        for days in (0, 366, "x")
    ),
    Case("rentals", RENTALS + "{shared}", check=size(50)),
    Case("rentals, last page", RENTALS + "{shared}&limit=500&offset=55", check=size(5)),
    Case("active rentals", RENTALS + "{shared}&status=active", check=size(15)),
    Case(
        "rentals of a machine",
        RENTALS + "{shared}&status=returned&equipment_id=" + BARE,
    ),
    Case(
        "rentals of a foreign project",
        RENTALS + "{foreign}",
        who="stranger",
        expect=404,
    ),
    Case(
        "a bad page of a foreign project",
        RENTALS + "{foreign}&limit=0",
        who="stranger",
        expect=422,
        by="python",
    ),
    Case("rentals of every project", ROOT + "/rentals/", by="python"),
    Case("fuel", FUEL + BUSY, check=lambda body: len(body["items"]) == 50),
    Case(
        "fuel, a page",
        FUEL + BUSY + "&limit=7&offset=11",
        check=lambda body: len(body["items"]) == 7,
    ),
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
    Case(
        "fuel used on days that do not exist",
        SPENT.format(CRANE, "2026-02-30", "2026-99-99"),
    ),
    Case(
        "fuel used from no day",
        SPENT.format(CRANE, "2026-2-1", "2026-12-31"),
        expect=422,
        by="python",
    ),
    Case("parts", PARTS + CRANE, check=size(3)),
    Case("parts, a page", PARTS + BUSY + "&limit=1&offset=1", check=size(1)),
    Case("parts of an unknown machine", PARTS + UNKNOWN, check=size(0)),
    Case("parts of no machine", ROOT + "/parts-logs/", expect=422, by="python"),
    Case(
        "damage",
        DAMAGE,
        check=lambda body: [row["description"] for row in body][0] == "damage 0",
    ),
    Case("damage of a machine", f"{DAMAGE}?equipment_id={CRANE}", check=size(2)),
    Case("repaired damage", DAMAGE + "?status=repaired", check=size(1)),
    Case("damage, a page", DAMAGE + "?limit=1&offset=2", check=size(1)),
    Case("a certificate that is no text", FLEET + ODD, by="python", before=add_odd),
    Case("a fleet with such a certificate", FLEET + "?status=odd", by="python"),
    Case("an inspection that runs out today somewhere", EXPIRING, by="python"),
    Case("and within the year", INSPECTIONS, by="python"),
    Case("the odd rows are gone", EXPIRING, before=remove_odd, check=size(4)),
    Case("catalogues", RATES, check=lambda body: body["total"] == 6),
    Case(
        "catalogues, a page",
        RATES + "?limit=1&offset=1",
        check=lambda body: len(body["items"]) == 1,
    ),
    Case(
        "catalogues, past the end",
        RATES + "?offset=50",
        check=lambda body: body["items"] == [],
    ),
    Case("catalogues, too many", RATES + "?limit=501", expect=422, by="python"),
    Case("catalogues, no sign-in", RATES, who=None, expect=401),
    Case("catalogues, a role without the permission", RATES, who="nobody", expect=403),
    Case(
        "a catalogue",
        f"{RATES}{EARLY}/",
        check=lambda body: len(body["items"]) == 4 and body["superseded"],
    ),
    Case(
        "a later catalogue",
        f"{RATES}{LATE}/",
        check=lambda body: len(body["items"]) == 2,
    ),
    Case("a catalogue of an unknown convention", f"{RATES}{OTHER}/"),
    Case("a catalogue, unknown", f"{RATES}{UNKNOWN}/", expect=404, by="python"),
    Case("a catalogue, no sign-in", f"{RATES}{EARLY}/", who=None, expect=401),
    Case("profiles", RATES + "profiles/", check=lambda body: body["total"] == 4),
    Case("profiles, a page", RATES + "profiles/?limit=1&offset=1"),
    Case(
        "profiles, a role without the permission",
        RATES + "profiles/",
        who="nobody",
        expect=403,
    ),
    Case(
        "rental defaults",
        f"{RATES}rental-defaults/?equipment_id={CRANE}",
        check=lambda body: body["item_id"],
    ),
    Case(
        "rental defaults of a machine without a rate",
        f"{RATES}rental-defaults/?equipment_id={BARE}",
    ),
    Case(
        "rental defaults, unknown",
        f"{RATES}rental-defaults/?equipment_id={UNKNOWN}",
        expect=404,
        by="python",
    ),
    Case(
        "rental defaults, no machine",
        RATES + "rental-defaults/",
        expect=422,
        by="python",
    ),
    Case(
        "rental defaults, no sign-in",
        f"{RATES}rental-defaults/?equipment_id={CRANE}",
        who=None,
        expect=401,
    ),
    Case("devices", DEVICES, check=lambda body: body["total"] == 5),
    Case(
        "devices of a machine",
        f"{DEVICES}?equipment_id={BUSY}",
        check=lambda body: body["total"] == 3,
    ),
    Case(
        "devices of a project",
        DEVICES + "?project_id={mine}",
        check=lambda body: body["total"] == 3,
    ),
    Case(
        "devices, a page",
        DEVICES + "?limit=2&offset=1",
        check=lambda body: len(body["items"]) == 2,
    ),
    Case("devices, too many", DEVICES + "?limit=101", expect=422, by="python"),
    Case("devices of a foreign project", DEVICES + "?project_id={foreign}", expect=404),
    Case(
        "devices, an outsider",
        DEVICES + "?project_id={mine}",
        who="stranger",
        expect=404,
    ),
    Case("devices, no sign-in", DEVICES, who=None, expect=401),
    Case("devices, a role without the permission", DEVICES, who="nobody", expect=403),
]

TYPES, MACHINES = ROOT + "/types/", FLEET
TYPE, MACHINE = TYPES + "{type_id}", MACHINES + "{equipment_id}"
RENTAL = ROOT + "/rentals/{rental_id}"
COMPLETE = ORDERS + "{work_order_id}/complete"
PRUNE = ROOT + "/telematics/maintenance/prune/"
CATALOGUES = ROOT + "/rate-catalogues/"
PROFILES, PROFILE, DEMO = (
    CATALOGUES + "profiles/",
    CATALOGUES + "profiles/{name}",
    CATALOGUES + "demo/",
)

BASE |= {
    "POST " + COMPLETE: f"{ORDERS}{ORDER}/complete?completed_at=2026-06-01",
    "POST " + PRUNE: PRUNE + "?keep_days=3650",
    "DELETE " + PROFILE: PROFILES + "plain",
}
RECORDS = {RENTAL: True}
BODY = {
    "POST " + TYPES: {"code": "dozer", "name": "Dozer"},
    "POST " + MACHINES: {"code": "N-1", "name": "New machine"},
    "PATCH " + MACHINE: {"name": " Renamed "},
    "PATCH " + RENTAL: {"end_date": "2026-12-31", "status": "returned"},
    "POST " + INSPECTIONS: {
        "equipment_id": CRANE,
        "inspection_type": "weekly",
        "inspected_at": "2020-01-01",
        "valid_until": "2020-01-08",
    },
    "POST " + ORDERS: {"equipment_id": CRANE},
    "POST " + SCHEDULES: {
        "equipment_id": CRANE,
        "trigger_type": "hours",
        "trigger_threshold": "250",
    },
    "POST " + PROFILES: {"name": "new layout"},
    "POST " + CATALOGUES: {"name": "Table", "valid_from": "2026-07-01"},
}


def post(name: str, path: str, body: Any = None, expect: int = 201, **how: Any) -> Case:
    return Case(
        name, path, method="POST", expect=expect, body=body, **{"who": "manager", **how}
    )


def patch(name: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return Case(
        name,
        path,
        method="PATCH",
        expect=expect,
        body=body,
        **{"who": "manager", **how},
    )


def delete(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    return Case(name, path, method="DELETE", expect=expect, **{"who": "manager", **how})


def one(kind: str, table: str) -> dict[str, int]:
    return {f"{kind} oe_equipment_{table}": 1}


def is_(**wanted: Any):  # noqa: ANN201
    return lambda body: all(body[name] == value for name, value in wanted.items())


def inspected(**values: Any) -> dict[str, Any]:
    return {**BODY["POST " + INSPECTIONS], **values}


def scheduled(trigger: str, **values: Any) -> dict[str, Any]:
    return {"equipment_id": CRANE, "trigger_type": trigger, **values}


def table(**values: Any) -> dict[str, Any]:
    return {**BODY["POST " + CATALOGUES], **values}


GONE = {
    f"DELETE oe_equipment_{name}": 1
    for name in (
        "equipment",
        "telemetry",
        "maintenance_schedule",
        "work_order",
        "inspection",
        "rental",
        "fuel_log",
        "parts_log",
        "damage_report",
    )
}
FULL = {
    "code": " N-2 ",
    "name": "Bagger \u00d6",
    "type_code": "crane",
    "manufacturer": "",
    "model": " m ",
    "serial": None,
    "year": 2020,
    "ownership": "rented",
    "status": "reserved",
    "location_lat": 50,
    "location_lng": -0.25,
    "hour_meter": "12.34567",
    "odometer_km": 7,
    "purchase_date": "2020-02-30",
    "purchase_value": 1000.5,
    "depreciation_method": "double_declining",
    "useful_life_years": 8,
    "residual_value": "0",
    "currency": "EUR",
    "notes": " n ",
    "cost_code": "1",
    "emission_class": "V",
    "holding_cost_per_month": "3",
    "market_hire_rate_per_day": 0,
    "required_certificates": [" Crane ", "CRANE", "", "x" * 130],
    "rate_item_id": ITEM,
    "nobody": "asks",
}
COMPLETED = "?completed_at=2026-06-01"
OLD_READING = one("DELETE", "telemetry")

WRITES = [
    # Types of machines.
    post("a new type", TYPES, BODY["POST " + TYPES], leaves=one("INSERT", "type")),
    post(
        "a type with all of it",
        TYPES,
        {
            "code": " d2 ",
            "name": "D",
            "category": "",
            "default_service_interval_hours": "250.55555",
            "default_service_interval_km": 0,
            "default_inspection_interval_days": 30,
            "description": " text ",
        },
        check=is_(code="d2", default_service_interval_hours="250.5556"),
        leaves=one("INSERT", "type"),
    ),
    post("a type that is there", TYPES, {"code": "crane", "name": "x"}, 409, leaves={}),
    post("a type twice", TYPES, {"code": "twice", "name": "x"}, again=409),
    post(
        "a type at once",
        TYPES,
        {"code": "once", "name": "x"},
        together=4,
        statuses=(201, 409),
    ),
    post("a type without a name", TYPES, {"code": "c"}, 422, by="python"),
    delete("delete an unused type", TYPES + SPARE_TYPE, leaves=one("DELETE", "type")),
    delete("delete a type in use", TYPES + CRANE_TYPE, 409, leaves={}),
    delete("delete an unknown type", TYPES + UNKNOWN, 404, leaves={}),
    delete("delete a type twice", TYPES + SPARE_TYPE, again=404),
    delete(
        "delete a type at once", TYPES + SPARE_TYPE, together=4, statuses=(204, 404)
    ),
    # Machines.
    post(
        "a new machine",
        MACHINES,
        BODY["POST " + MACHINES],
        leaves=one("INSERT", "equipment"),
    ),
    post(
        "a machine with all of it",
        MACHINES,
        FULL,
        check=is_(code="N-2", hour_meter="12.3457"),
    ),
    post(
        "a machine that is there",
        MACHINES,
        {"code": "A-1", "name": "x"},
        409,
        leaves={},
    ),
    post("a machine twice", MACHINES, {"code": "N-3", "name": "x"}, again=409),
    post(
        "a machine at once",
        MACHINES,
        {"code": "N-4", "name": "x"},
        together=4,
        statuses=(201, 409),
    ),
    post(
        "a machine of year 1",
        MACHINES,
        {"code": "c", "name": "x", "year": 1},
        422,
        by="python",
    ),
    patch(
        "rename a machine",
        MACHINES + CRANE,
        BODY["PATCH " + MACHINE],
        leaves=one("UPDATE", "equipment"),
    ),
    patch(
        "change all of a machine",
        MACHINES + BARE,
        {name: value for name, value in FULL.items() if name != "code"},
        check=is_(hour_meter="12.3457", location_lat=50.0),
        leaves=one("UPDATE", "equipment"),
    ),
    patch(
        "the same name again",
        MACHINES + BARE,
        {"name": "A-2"},
        leaves=one("UPDATE", "equipment"),
    ),
    patch("change nothing", MACHINES + CRANE, {}, leaves={}),
    patch(
        "take the certificates away", MACHINES + CRANE, {"required_certificates": None}
    ),
    patch(
        "other certificates", MACHINES + CRANE, {"required_certificates": ["B", "b"]}
    ),
    patch(
        "empty what may be empty",
        MACHINES + CRANE,
        {
            "year": None,
            "notes": None,
            "purchase_value": None,
            "location_lat": None,
            "rate_item_id": None,
        },
    ),
    patch(
        "change an unknown machine", MACHINES + UNKNOWN, {"name": "x"}, 404, leaves={}
    ),
    patch("change a machine at once", MACHINES + CRANE, {"name": "y"}, together=3),
    delete("delete a machine with all of its rows", MACHINES + DOOMED, leaves=GONE),
    delete("delete an unknown machine", MACHINES + UNKNOWN, 404, leaves={}),
    delete("delete a machine twice", MACHINES + DOOMED, again=404),
    delete(
        "delete a machine at once", MACHINES + DOOMED, together=4, statuses=(204, 404)
    ),
    # Rentals.
    patch(
        "change a rental",
        ROOT + "/rentals/{rental_id_shared}",
        BODY["PATCH " + RENTAL],
        who="ann",
    ),
    patch(
        "other rates",
        ROOT + "/rentals/{rental_id_shared}",
        {
            "internal_rate_per_day": "1.00005",
            "internal_rate_per_hour": 2,
            "currency": " CHF ",
            "end_date": None,
        },
        check=is_(internal_rate_per_day="1.0001"),
        leaves=one("UPDATE", "rental"),
    ),
    patch(
        "change nothing of a rental",
        ROOT + "/rentals/{rental_id_shared}",
        {},
        leaves={},
    ),
    patch(
        "change an unknown rental",
        ROOT + "/rentals/" + UNKNOWN,
        {"currency": "x"},
        404,
        leaves={},
    ),
    patch(
        "change a rental at once",
        ROOT + "/rentals/{rental_id_shared}",
        {"currency": "x"},
        together=3,
    ),
    delete(
        "delete a rental",
        ROOT + "/rentals/{rental_id_shared}",
        leaves=one("DELETE", "rental"),
    ),
    delete("delete an unknown rental", ROOT + "/rentals/" + UNKNOWN, 404, leaves={}),
    delete("delete a rental twice", ROOT + "/rentals/{rental_id_shared}", again=404),
    delete(
        "delete a rental at once",
        ROOT + "/rentals/{rental_id_shared}",
        together=4,
        statuses=(204, 404),
    ),
    # Inspections and work orders.
    post(
        "a new inspection",
        INSPECTIONS,
        BODY["POST " + INSPECTIONS],
        leaves=one("INSERT", "inspection"),
    ),
    post(
        "an inspection with all of it",
        INSPECTIONS,
        inspected(
            inspector_name=" I ", result="conditional", notes="n", certificate_url="u"
        ),
    ),
    post(
        "inspect an unknown machine",
        INSPECTIONS,
        inspected(equipment_id=UNKNOWN),
        404,
        leaves={},
    ),
    post(
        "inspect on no day",
        INSPECTIONS,
        inspected(valid_until="soon"),
        422,
        by="python",
    ),
    post("inspections at once", INSPECTIONS, BODY["POST " + INSPECTIONS], together=3),
    post(
        "a new work order",
        ORDERS,
        BODY["POST " + ORDERS],
        leaves=one("INSERT", "work_order"),
    ),
    post(
        "a work order with all of it",
        ORDERS,
        {
            "equipment_id": CRANE,
            "schedule_id": SCHEDULE,
            "scheduled_for": "2026-07-01",
            "status": "in_progress",
            "technician_id": "t",
            "work_summary": "s",
            "cost": "2.00005",
            "currency": "EUR",
        },
        check=is_(cost="2.0001"),
    ),
    post(
        "order for an unknown machine",
        ORDERS,
        {"equipment_id": UNKNOWN},
        404,
        leaves={},
    ),
    post("work orders at once", ORDERS, BODY["POST " + ORDERS], together=3),
    post(
        "complete by the hour",
        f"{ORDERS}{ORDER}/complete{COMPLETED}",
        None,
        200,
        check=is_(status="completed"),
    ),
    post(
        "complete by the date", f"{ORDERS}{DATE_ORDER}/complete{COMPLETED}", None, 200
    ),
    post("complete by distance", f"{ORDERS}{KM_ORDER}/complete{COMPLETED}", None, 200),
    post(
        "complete without a schedule",
        f"{ORDERS}{PLAIN_ORDER}/complete{COMPLETED}",
        None,
        200,
        leaves=one("UPDATE", "work_order"),
    ),
    post("complete today", f"{ORDERS}{PLAIN_ORDER}/complete", None, 200, by="python"),
    post(
        "complete what is done",
        f"{ORDERS}{DONE_ORDER}/complete{COMPLETED}",
        None,
        409,
        leaves={},
    ),
    post(
        "complete what was dropped",
        f"{ORDERS}{DROPPED_ORDER}/complete{COMPLETED}",
        None,
        409,
        leaves={},
    ),
    post(
        "complete an unknown order",
        f"{ORDERS}{UNKNOWN}/complete{COMPLETED}",
        None,
        404,
        leaves={},
    ),
    post(
        "complete twice", f"{ORDERS}{ORDER}/complete{COMPLETED}", None, 200, again=409
    ),
    post(
        "complete at once",
        f"{ORDERS}{ORDER}/complete{COMPLETED}",
        None,
        200,
        together=4,
        statuses=(200, 409),
    ),
    # Schedules.
    post(
        "due by the hour",
        SCHEDULES,
        BODY["POST " + SCHEDULES],
        check=is_(next_due_meter="1484.5678"),
        leaves=one("INSERT", "maintenance_schedule"),
    ),
    post(
        "due by distance",
        SCHEDULES,
        scheduled("km", trigger_threshold=0, last_completed_meter="5"),
    ),
    post(
        "due by the date",
        SCHEDULES,
        scheduled(
            "date",
            trigger_threshold="30.9",
            last_completed_at="2026-12-20",
            description=" d ",
            active=False,
        ),
        check=is_(next_due_date="2027-01-19"),
    ),
    post(
        "due from today", SCHEDULES, scheduled("date", trigger_threshold=1), by="python"
    ),
    post(
        "due when it is told",
        SCHEDULES,
        scheduled("hours", next_due_meter="9", next_due_date="2026-01-01"),
    ),
    post(
        "schedule an unknown machine",
        SCHEDULES,
        scheduled("km", equipment_id=UNKNOWN),
        404,
        leaves={},
    ),
    post("schedules at once", SCHEDULES, BODY["POST " + SCHEDULES], together=3),
    # Old readings.
    post(
        "prune old readings",
        PRUNE + "?keep_days=3650",
        expect=200,
        leaves=OLD_READING,
        check=is_(removed=1),
    ),
    post(
        "prune of a project",
        PRUNE + "?project_id={foreign}&keep_days=3650",
        expect=200,
        who="admin",
        leaves=OLD_READING,
    ),
    post(
        "prune of my project",
        PRUNE + "?project_id={own}",
        expect=200,
        who="lead",
        leaves=OLD_READING,
    ),
    post(
        "prune of another project",
        PRUNE + "?project_id={shared}&keep_days=3650",
        expect=200,
        leaves={},
    ),
    post(
        "prune a project that is not mine",
        PRUNE + "?project_id={foreign}",
        expect=404,
        who="stranger",
        leaves={},
    ),
    post(
        "prune an unknown project",
        PRUNE + "?project_id={unknown}",
        expect=404,
        leaves={},
    ),
    post("prune too short", PRUNE + "?keep_days=6", expect=422, by="python"),
    post("prune twice", PRUNE + "?keep_days=3650", expect=200, again=200),
    post(
        "prune at once",
        PRUNE + "?keep_days=3650",
        expect=200,
        together=3,
        statuses=(200,),
    ),
    # Saved layouts.
    post(
        "a new layout",
        PROFILES,
        BODY["POST " + PROFILES],
        leaves=one("INSERT", "rate_profile"),
    ),
    post(
        "change a layout",
        PROFILES,
        {
            "name": " mine layout ",
            "layout_key": "x",
            "mapping": {"b": "2", "a": "1"},
            "decimal_comma": True,
            "percent_fields": [],
        },
        leaves=one("UPDATE", "rate_profile"),
    ),
    post(
        "save a layout as it is",
        PROFILES,
        {"name": "mine layout", "mapping": {"value": "Price", "code": "Nr"}},
        leaves={},
    ),
    post(
        "save a layout twice",
        PROFILES,
        {"name": "again", "mapping": {"a": "b"}},
        again=201,
    ),
    post(
        "change a layout at once",
        PROFILES,
        {"name": "mine layout", "layout_key": "y"},
        together=3,
    ),
    post("a layout without a name", PROFILES, {}, 422, by="python"),
    delete("delete a layout", PROFILES + "plain", leaves=one("DELETE", "rate_profile")),
    delete(
        "delete a layout with a space",
        PROFILES + "mine%20layout",
        leaves=one("DELETE", "rate_profile"),
    ),
    delete("delete an unknown layout", PROFILES + "nothing", leaves={}),
    delete("delete a layout twice", PROFILES + "plain", again=204),
    delete("delete a layout at once", PROFILES + "plain", together=3, statuses=(204,)),
    # Rate tables.
    post(
        "a new table",
        CATALOGUES,
        BODY["POST " + CATALOGUES],
        leaves=one("INSERT", "rate_catalogue"),
    ),
    post(
        "a table with all of it",
        CATALOGUES,
        table(
            source_label=" s ",
            licence_note="l",
            currency="EUR",
            interest_convention="average_annual_investment",
            working_days_per_month="20.555",
            standby_factor=0.5,
            breakdown_factor=0,
            tolerance_pct="10",
            is_synthetic=True,
        ),
        check=is_(working_days_per_month="20.555", standby_factor="0.5"),
    ),
    post(
        "a table of too many days",
        CATALOGUES,
        table(working_days_per_month=32),
        422,
        by="python",
    ),
    post("tables at once", CATALOGUES, BODY["POST " + CATALOGUES], together=3),
    post(
        "the demo table",
        DEMO,
        leaves={
            "INSERT oe_equipment_rate_catalogue": 1,
            "INSERT oe_equipment_rate_item": 5,
        },
        check=is_(machines=5, currency="EUR"),
    ),
    post(
        "the demo table that is there",
        DEMO + "?currency=usd",
        leaves={},
        check=is_(machines=1),
    ),
    post("the demo table twice", DEMO + "?currency=EUR", again=201),
    post("the demo table that is there, at once", DEMO + "?currency=USD", together=3),
    post("a demo of another currency", DEMO + "?currency=GBP", expect=422, leaves={}),
]
TYPE_PATH = TYPES + "{type_id}"
SCHEDULE_PATH, ORDER_PATH = SCHEDULES + "{schedule_id}", ORDERS + "{work_order_id}"
INSPECTION_PATH, FUEL_PATH = (
    INSPECTIONS + "{inspection_id}",
    ROOT + "/fuel-logs/{log_id}",
)
DAMAGE_PATH = DAMAGE + "{report_id}"
TABLE_PATH, ITEM_PATH = CATALOGUES + "{catalogue_id}/", CATALOGUES + "items/{item_id}"
CHARGE = CATALOGUES + "charge-preview/"
BODY |= {
    "PATCH " + TYPE_PATH: {"name": " Cranes "},
    "PATCH " + SCHEDULE_PATH: {"description": "d"},
    "PATCH " + ORDER_PATH: {"work_summary": "s"},
    "PATCH " + INSPECTION_PATH: {"result": "fail"},
    "PATCH " + FUEL_PATH: {"supplier": "s"},
    "PATCH " + DAMAGE_PATH: {"severity": "critical"},
    "PATCH " + TABLE_PATH: {"name": "Renamed"},
    "POST " + CHARGE: {
        "equipment_id": DOOMED,
        "operational_hours": 135,
        "standby_hours": "10",
    },
}


def preview(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return post(name, CHARGE, body, expect, **{"leaves": {}, **how})


def rows(path: str, table_name: str, known: str, changed: Any, more: Any) -> list[Case]:
    """What every change of one row is asked."""
    return [
        patch(
            f"change {table_name}",
            path + known,
            changed,
            leaves=one("UPDATE", table_name),
        ),
        patch(
            f"change all of {table_name}",
            path + known,
            more,
            leaves=one("UPDATE", table_name),
        ),
        patch(f"change nothing of {table_name}", path + known, {}, leaves={}),
        patch(f"change unknown {table_name}", path + UNKNOWN, changed, 404, leaves={}),
        patch(f"change {table_name} at once", path + known, changed, together=3),
    ]


def removals(path: str, table_name: str, known: str, unknown: int = 204) -> list[Case]:
    return [
        delete(f"delete {table_name}", path + known, leaves=one("DELETE", table_name)),
        delete(f"delete unknown {table_name}", path + UNKNOWN, unknown, leaves={}),
        delete(f"delete {table_name} twice", path + known, again=unknown),
        delete(
            f"delete {table_name} at once",
            path + known,
            together=3,
            statuses=(204, unknown),
        ),
    ]


FUEL_LOGS = ROOT + "/fuel-logs/"
MORE_WRITES = [
    *rows(
        TYPES,
        "type",
        CRANE_TYPE,
        BODY["PATCH " + TYPE_PATH],
        {
            "category": "c",
            "default_service_interval_hours": "1.00005",
            "default_service_interval_km": None,
            "default_inspection_interval_days": 5,
            "description": None,
        },
    ),
    *rows(
        SCHEDULES,
        "maintenance_schedule",
        SCHEDULE,
        BODY["PATCH " + SCHEDULE_PATH],
        {
            "trigger_type": "date",
            "trigger_threshold": "1.00005",
            "last_completed_at": "2026-02-30",
            "last_completed_meter": None,
            "next_due_meter": 2,
            "next_due_date": None,
            "active": False,
        },
    ),
    *rows(
        ORDERS,
        "work_order",
        ORDER,
        BODY["PATCH " + ORDER_PATH],
        {
            "scheduled_for": None,
            "completed_at": "2026-06-02",
            "status": "cancelled",
            "technician_id": " t ",
            "cost": "7",
            "currency": "CHF",
        },
    ),
    *rows(
        INSPECTIONS,
        "inspection",
        DOOMED_INSPECTION,
        BODY["PATCH " + INSPECTION_PATH],
        {
            "inspection_type": "monthly",
            "inspected_at": "2001-01-01",
            "valid_until": "2001-02-01",
            "inspector_name": "I",
            "notes": None,
            "certificate_url": "u",
            "approved_by": "boss",
        },
    ),
    *rows(
        FUEL_LOGS,
        "fuel_log",
        DOOMED_FUEL,
        BODY["PATCH " + FUEL_PATH],
        {
            "logged_at": "2001-01-01",
            "fuel_liters": "2.00005",
            "hour_meter_at_fill": 3,
            "odometer_km_at_fill": None,
            "cost": 0,
            "currency": "EUR",
            "fuel_type": "diesel",
        },
    ),
    *rows(
        DAMAGE,
        "damage_report",
        DOOMED_DAMAGE,
        BODY["PATCH " + DAMAGE_PATH],
        {
            "description": " dent ",
            "photos": ["a.jpg", "\u00e4"],
            "repair_cost_estimate": "9.5",
            "currency": "EUR",
            "status": "repaired",
        },
    ),
    *removals(SCHEDULES, "maintenance_schedule", DOOMED_SCHEDULE),
    delete(
        "delete a schedule that has an order",
        SCHEDULES + BY_DATE,
        leaves={
            "DELETE oe_equipment_maintenance_schedule": 1,
            "UPDATE oe_equipment_work_order": 1,
        },
    ),
    *removals(ORDERS, "work_order", DOOMED_ORDER),
    *removals(INSPECTIONS, "inspection", DOOMED_INSPECTION),
    *removals(FUEL_LOGS, "fuel_log", DOOMED_FUEL),
    *removals(DAMAGE, "damage_report", DOOMED_DAMAGE, 404),
    # Rate tables and their machines.
    patch(
        "rename a table",
        CATALOGUES + TABLE_ID + "/",
        BODY["PATCH " + TABLE_PATH],
        leaves=one("UPDATE", "rate_catalogue"),
    ),
    patch(
        "change all of a table",
        CATALOGUES + TABLE_ID + "/",
        {
            "source_label": "s",
            "licence_note": "l",
            "currency": "EUR",
            "interest_convention": "average_annual_investment",
            "working_days_per_month": "20.555",
            "standby_factor": None,
            "breakdown_factor": 1,
            "tolerance_pct": "5",
        },
        check=is_(working_days_per_month="20.56", standby_factor=None),
        leaves=one("UPDATE", "rate_catalogue"),
    ),
    patch(
        "the same numbers written shorter",
        CATALOGUES + TABLE_ID + "/",
        {
            "working_days_per_month": "20",
            "standby_factor": 0.5,
            "name": "Demo fleet rates (USD)",
        },
        check=is_(working_days_per_month="20.00", standby_factor="0.5000"),
        leaves={},
    ),
    patch("change nothing of a table", CATALOGUES + TABLE_ID + "/", {}, leaves={}),
    patch(
        "change an old version",
        CATALOGUES + OLD_TABLE + "/",
        {"name": "x"},
        409,
        leaves={},
    ),
    patch(
        "change an unknown table",
        CATALOGUES + UNKNOWN + "/",
        {"name": "x"},
        404,
        leaves={},
    ),
    patch(
        "change a table at once", CATALOGUES + TABLE_ID + "/", {"name": "y"}, together=3
    ),
    delete(
        "delete a table",
        CATALOGUES + TABLE_ID + "/",
        leaves={
            "DELETE oe_equipment_rate_item": 1,
            "DELETE oe_equipment_rate_catalogue": 1,
        },
    ),
    delete("delete a table in use", CATALOGUES + NEW_TABLE + "/", 409, leaves={}),
    delete("delete an unknown table", CATALOGUES + UNKNOWN + "/", 404, leaves={}),
    delete("delete a table twice", CATALOGUES + TABLE_ID + "/", again=404),
    delete(
        "delete a table at once",
        CATALOGUES + TABLE_ID + "/",
        together=3,
        statuses=(204, 404),
    ),
    delete(
        "delete a machine of a table",
        CATALOGUES + "items/" + ITEM,
        leaves=one("DELETE", "rate_item"),
    ),
    delete(
        "delete a machine of a table that is used",
        CATALOGUES + "items/" + NEW_ITEM,
        leaves={"DELETE oe_equipment_rate_item": 1, "UPDATE oe_equipment_equipment": 1},
    ),
    delete(
        "delete from an old version", CATALOGUES + "items/" + OLD_ITEM, 409, leaves={}
    ),
    delete("delete an unknown item", CATALOGUES + "items/" + UNKNOWN, 404, leaves={}),
    delete("delete an item twice", CATALOGUES + "items/" + ITEM, again=404),
    delete(
        "delete an item at once",
        CATALOGUES + "items/" + ITEM,
        together=3,
        statuses=(204, 404),
    ),
    preview(
        "a month of charges",
        BODY["POST " + CHARGE],
        check=is_(
            hourly_rate="30.44",
            operational="4109.40",
            standby="152.20",
            total="5949.10",
            standby_billed=True,
        ),
    ),
    preview(
        "a month by a manual rate",
        {
            "equipment_id": BARE,
            "operational_hours": 1,
            "standby_hours": 2,
            "breakdown_hours": 3,
        },
        check=is_(
            hourly_rate="333.33", total="666.66", breakdown="0", operating_cost="0"
        ),
    ),
    preview("charges without hours", {"equipment_id": DOOMED}, check=is_(total="0.00")),
    preview(
        "charges without a rate",
        {"equipment_id": BUSY, "operational_hours": 5},
        check=is_(hourly_rate=None),
    ),
    preview("charges of an unknown machine", {"equipment_id": UNKNOWN}, 404),
    preview(
        "negative hours",
        {"equipment_id": CRANE, "operational_hours": -1},
        422,
        by="python",
    ),
    preview("charges at once", BODY["POST " + CHARGE], together=3),
]
WRITES += MORE_WRITES
CASES += WRITES

DUE = SCHEDULES + "due-within"
DUE_ORDERS = DUE + "/work-orders"

# What an event of the fleet leaves behind: the log and the delivery to the webhook.
TOLD = {
    "INSERT oe_activity_log": 1,
    "INSERT oe_integrations_delivery": 1,
    "UPDATE oe_integrations_delivery": 1,
}


async def booked(world: World) -> None:
    """Plant hours on sheets of a project that no cost case asks for."""
    sheet = await world.fill(
        "oe_field_time_timesheet", project_id=world.projects["foreign"]
    )
    for machine_id, hours in ((BUSY, "12.3456"), (BUSY, "7"), (BARE, "3.5")):
        await world.fill(
            "oe_field_time_line",
            timesheet_id=sheet,
            equipment_id=machine_id,
            hours=Decimal(hours),
        )


COST = FLEET + "{}/cost-summary"
PART_LOGS = ROOT + "/parts-logs/"
REVOKE = ROOT + "/telematics/devices/{}/revoke"
HAND_DEVICE = MORE.format(40)
FILL = {"equipment_id": BUSY, "logged_at": "2026-06-01"}
FULL_FILL = FILL | {
    "fuel_liters": "120.5",
    "hour_meter_at_fill": "1500.25",
    "odometer_km_at_fill": 900,
    "cost": "210.4",
    "currency": "EUR",
    "supplier": " Tank & Go ",
    "fuel_type": "diesel",
}
PART = {"equipment_id": BUSY, "part_number": "F-1"}
BROKEN = {"equipment_id": BUSY, "reported_at": "2026-06-02"}
WORSE = BROKEN | {
    "severity": "critical",
    "description": " Ausleger verbogen " + "x" * 500,
    "photos": [" a.jpg "],
    "repair_cost_estimate": "1234.5",
    "currency": "EUR",
    "reported_by": "Ł. Öz",
}
DAMAGED = {
    "INSERT oe_equipment_damage_report": 1,
    "UPDATE oe_equipment_damage_report": 1,
    "INSERT oe_equipment_work_order": 1,
}


async def hand_device(world: World) -> None:
    await world.add(
        "oe_equipment_telematics_device",
        id=HAND_DEVICE,
        equipment_id=CRANE,
        label="spare",
        token_hash="w11h" * 16,
        token_prefix="oet_w11h",
    )


BASE |= {
    "GET " + DUE: DUE,
    "GET " + ROOT + "/equipment/{equipment_id}/cost-summary": COST.format(BUSY),
    "POST " + DUE_ORDERS: DUE_ORDERS,
    "POST " + ROOT + "/telematics/devices/{device_id}/revoke": REVOKE.format(
        HAND_DEVICE
    ),
}
BODY |= {
    "POST " + ROOT + "/fuel-logs/": FILL,
    "POST " + PART_LOGS: PART,
    "POST " + DAMAGE: BROKEN,
}
CASES += [
    Case("services due", DUE),
    Case("services due far ahead", DUE + "?hours=100000"),
    Case("services due of one machine", f"{DUE}?equipment_id={BUSY}&hours=2000"),
    Case(
        "services due of no machine",
        f"{DUE}?equipment_id={UNKNOWN}",
        check=lambda body: body["total"] == 0,
    ),
    Case("services due, less than nothing", DUE + "?hours=-1", expect=422, by="python"),
    Case("services due without the permission", DUE, who="nobody", expect=403),
    post("orders for what is due", DUE_ORDERS + "?hours=100000", expect=200),
    post(
        "no orders where nothing is",
        f"{DUE_ORDERS}?equipment_id={UNKNOWN}",
        expect=200,
        leaves={},
    ),
    post(
        "orders, less than nothing",
        DUE_ORDERS + "?hours=-1",
        expect=422,
        by="python",
        leaves={},
    ),
    post("orders by a viewer", DUE_ORDERS, expect=403, who="viewer", leaves={}),
    Case("cost of a machine", COST.format(BUSY)),
    Case("cost of an idle machine", COST.format(BARE)),
    Case("cost of a machine in one project", COST.format(BUSY) + "?project_id={mine}"),
    Case("cost with booked hours", COST.format(BUSY), before=booked, borrowed=True),
    Case(
        "cost in a project, hours booked elsewhere",
        COST.format(BUSY) + "?project_id={mine}",
        before=booked,
        borrowed=True,
    ),
    Case(
        "cost of an idle machine with booked hours",
        COST.format(BARE),
        before=booked,
        borrowed=True,
    ),
    Case("cost of no machine", COST.format(UNKNOWN), expect=404),
    Case(
        "cost in a foreign project",
        COST.format(BUSY) + "?project_id={foreign}",
        expect=404,
    ),
    post("a fill", FUEL_LOGS, FILL, leaves=one("INSERT", "fuel_log") | TOLD),
    post("a fill with every field", FUEL_LOGS, FULL_FILL),
    post(
        "a fill of no machine",
        FUEL_LOGS,
        FILL | {"equipment_id": UNKNOWN},
        404,
        leaves={},
    ),
    post(
        "a fill without a day",
        FUEL_LOGS,
        {"equipment_id": BUSY},
        422,
        by="python",
        leaves={},
    ),
    post("a fill by a viewer", FUEL_LOGS, FILL, 403, who="viewer", leaves={}),
    post("a part", PART_LOGS, PART, leaves=one("INSERT", "parts_log") | TOLD),
    post(
        "parts with a price",
        PART_LOGS,
        PART
        | {
            "quantity": "3.5",
            "unit_cost": "12.3456",
            "currency": "EUR",
            "logged_at": "2026-06-03",
        },
    ),
    post(
        "a part of no machine",
        PART_LOGS,
        PART | {"equipment_id": UNKNOWN},
        404,
        leaves={},
    ),
    post(
        "a part without a number",
        PART_LOGS,
        {"equipment_id": BUSY},
        422,
        by="python",
        leaves={},
    ),
    post("a part by a viewer", PART_LOGS, PART, 403, who="viewer", leaves={}),
    post("a damage", DAMAGE, BROKEN, leaves=DAMAGED),
    post("a bad damage", DAMAGE, WORSE, leaves=DAMAGED),
    post(
        "a damage of no machine",
        DAMAGE,
        BROKEN | {"equipment_id": UNKNOWN},
        404,
        leaves={},
    ),
    post(
        "a damage of no kind",
        DAMAGE,
        BROKEN | {"severity": "small"},
        422,
        by="python",
        leaves={},
    ),
    post("a damage by a viewer", DAMAGE, BROKEN, who="viewer"),
    post(
        "a device revoked",
        REVOKE.format(HAND_DEVICE),
        expect=204,
        before=hand_device,
        borrowed=True,
        leaves=one("UPDATE", "telematics_device"),
    ),
    post("an unknown device revoked", REVOKE.format(UNKNOWN), expect=404, leaves={}),
    post(
        "a device revoked by a viewer",
        REVOKE.format(UNKNOWN),
        expect=403,
        who="viewer",
        leaves={},
    ),
]

PREVIEW, REPORT, ITEMS = (
    CATALOGUES + "preview/",
    CATALOGUES + "{}/validation/",
    CATALOGUES + "{}/items/",
)
MACHINE_ROW = {
    "value": "180000",
    "residual": "18000",
    "life_years": "7",
    "months_per_year": 9,
    "interest": 0.065,
    "repair": "0.8",
    "hours_per_month": "170",
}
PART_ROW = {**MACHINE_ROW, "code": " N-1 ", "name": "Neue Maschine"}
BASE |= {
    "GET " + REPORT.format("{catalogue_id}"): REPORT.format(EARLY),
    "POST " + ITEMS.format("{catalogue_id}"): ITEMS.format(TABLE_ID),
}
BODY |= {
    "POST " + PREVIEW: MACHINE_ROW,
    "POST " + ITEMS.format("{catalogue_id}"): PART_ROW,
    "PATCH " + ITEM_PATH: {"name": "Renamed"},
}


def sampled(name: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    return post(f"a preview, {name}", PREVIEW, body, expect, leaves={}, **how)


def new_item(
    name: str,
    body: dict[str, Any],
    expect: int = 201,
    table_id: str = TABLE_ID,
    **how: Any,
) -> Case:
    leaves = one("INSERT", "rate_item") if expect == 201 else {}
    return post(
        f"a new machine, {name}",
        ITEMS.format(table_id),
        body,
        expect,
        leaves=leaves,
        **how,
    )


def changed(
    name: str, body: dict[str, Any], expect: int = 200, item: str = ITEM, **how: Any
) -> Case:
    how = {"leaves": one("UPDATE", "rate_item") if expect == 200 else {}, **how}
    return patch(f"a machine, {name}", f"{CATALOGUES}items/{item}", body, expect, **how)


CASES += [
    sampled("whole", MACHINE_ROW),
    sampled("nothing yet", {}),
    sampled("half filled", {"value": "1000", "life_years": 0}),
    sampled(
        "every rule failed",
        {
            "value": 1,
            "residual": 2,
            "life_years": -1,
            "months_per_year": 13,
            "interest": 0.5,
            "repair": 4,
            "hours_per_month": 0,
        },
    ),
    sampled("warnings only", MACHINE_ROW | {"interest": "-0.1", "repair": "3.5"}),
    sampled(
        "set by hand",
        {
            "override_monthly_rate": "1234.567",
            "hours_per_month": 170,
            "working_days_per_month": "21.5",
        },
    ),
    sampled(
        "average investment",
        MACHINE_ROW | {"interest_convention": "average_annual_investment"},
    ),
    sampled("another convention", {"interest_convention": "other"}, 422, by="python"),
    sampled("in German", {"life_years": 0}, headers={"Accept-Language": "de"}),
    Case("a report", REPORT.format(EARLY), who="manager"),
    Case("a report of a sound table", REPORT.format(TABLE_ID), who="manager"),
    Case("a report of no table", REPORT.format(UNKNOWN), who="manager", expect=404),
    Case(
        "a report without the permission",
        REPORT.format(EARLY),
        who="nobody",
        expect=403,
    ),
    new_item(
        "whole",
        PART_ROW | {"override_monthly_rate": "99.123456", "operating_cost_per_hour": 3},
    ),
    new_item(
        "without hours",
        {**PART_ROW, "hours_per_month": None, "category": " C ", "size_key": "9 t"},
    ),
    new_item("a code that is taken", PART_ROW | {"code": "X-1"}, 409, by="python"),
    new_item("a rule failed", PART_ROW | {"life_years": 0}, 422, by="python"),
    new_item("no value", {"code": "N", "name": "N"}, 422, by="python"),
    new_item("into no table", PART_ROW, 404, UNKNOWN),
    new_item("into an old edition", PART_ROW, 409, OLD_TABLE),
    changed("renamed", {"name": " Renamed "}),
    changed(
        "numbers",
        {
            "value": "2000.123456",
            "residual": 5,
            "hours_per_month": "100",
            "interest": "0.4",
        },
    ),
    changed("the same again", {"name": "Item", "value": "1000.00"}, leaves={}),
    changed("a month set by hand", {"override_monthly_rate": "12.5"}),
    changed("the hours emptied", {"hours_per_month": None}, item=NEW_ITEM),
    changed("a rule failed", {"months_per_year": 0}, 422, by="python"),
    changed("no such machine", {"name": "X"}, 404, item=UNKNOWN),
    changed("of an old edition", {"name": "X"}, 409, item=OLD_ITEM),
    changed("by a viewer", {"name": "X"}, 403, who="viewer"),
]

BOARD, FLEET = MACHINE + "/dashboard", ROOT + "/dashboard/fleet"
BOARD_OF = f"{ROOT}/equipment/{{}}/dashboard"
BASE |= {"GET " + BOARD: BOARD_OF.format(BUSY)}
CASES += [
    Case("a dashboard", BOARD_OF.format(BUSY), who="manager"),
    Case(
        "a dashboard of a machine with one rental",
        BOARD_OF.format(CRANE),
        who="manager",
    ),
    Case("a dashboard of an idle machine", BOARD_OF.format(BARE), who="manager"),
    Case(
        "a dashboard of no machine", BOARD_OF.format(UNKNOWN), who="manager", expect=404
    ),
    Case(
        "a dashboard without the permission",
        BOARD_OF.format(BUSY),
        who="nobody",
        expect=403,
    ),
    Case("the fleet", FLEET, who="manager"),
    Case("the fleet without the permission", FLEET, who="nobody", expect=403),
]

USED = ROOT + "/telematics/utilisation/"
WEEK = USED + "?date_from=2026-05-01&date_to=2026-05-07"


async def used(world: World) -> None:
    """Days of two machines, one with nothing burnt and one in another project."""
    for machine_id, day, project, extra in (
        (
            BUSY,
            1,
            "mine",
            {
                "fuel_l": Decimal("12.5"),
                "co2_kg": Decimal("33.05"),
                "hire_cost": Decimal("120"),
            },
        ),
        (BUSY, 2, "foreign", {"counter_reset": True}),
        (CRANE, 2, "mine", {}),
        (CRANE, 9, "mine", {}),
    ):
        await world.add(
            "oe_equipment_utilisation_day",
            equipment_id=machine_id,
            project_id=world.projects[project],
            day=date(2026, 5, day),
            worked_hours=Decimal("6.25"),
            idle_hours=Decimal("1.5"),
            off_hours=Decimal("16.25"),
            **{"cost_code": "", "currency": "", "counter_reset": False} | extra,
        )


CASES += [
    Case("use of the machines", WEEK, before=used, borrowed=True),
    Case("use in one project", WEEK + "&project_id={mine}", before=used, borrowed=True),
    Case("use with no days", USED + "?date_from=2020-01-01&date_to=2020-01-02"),
    Case("use in a foreign project", WEEK + "&project_id={foreign}", expect=404),
    Case("use of a day that is none", USED + "?date_from=x", expect=422, by="python"),
    Case("use without the permission", WEEK, who="nobody", expect=403),
]

HEALTH = ROOT + "/equipment/{}/health-analytics"
FORECAST = ROOT + "/equipment/{}/failure-forecast"
OPTIMIZE = ROOT + "/dashboard/fleet/optimization"
BASE |= {
    "GET " + ROOT + "/equipment/{equipment_id}/health-analytics": HEALTH.format(BUSY),
    "GET " + ROOT + "/equipment/{equipment_id}/failure-forecast": FORECAST.format(BUSY),
}


def worked(newest: datetime, steps: list[tuple[int, str | None, str | None]]):
    """Readings of the bare machine: days before the newest one, hour meter, fuel level."""

    async def before(world: World) -> None:
        for ago, hours, fuel in steps:
            await world.add(
                "oe_equipment_telemetry",
                equipment_id=BARE,
                recorded_at=newest - timedelta(days=ago, hours=ago % 3),
                hour_meter=None if hours is None else Decimal(hours),
                fuel_level=None if fuel is None else Decimal(fuel),
                fault_codes="[]",
                source="manual",
                raw_payload="{}",
            )

    return before


# A spike of hours, a meter that goes backwards and one odd fuel reading.
ROUGH = [
    (12, "100", "60"),
    (11, "108", "61"),
    (10, "116.5", "59"),
    (9, "124", "60.5"),
    (8, "148", "4"),
    (7, "140", "61"),
    (6, "149", "60"),
]
CLIMBING = [
    (8, "10", None),
    (6, "14", None),
    (4, "22", None),
    (2, "36", None),
    (0, "58", None),
]
STEADY = [(ago, str(200 - 8 * ago), "50") for ago in (10, 8, 6, 4, 2, 0)]
NOW = datetime.now(UTC).replace(microsecond=0)


async def serviced(world: World) -> None:
    await worked(NOW, STEADY)(world)
    await world.add(
        "oe_equipment_maintenance_schedule",
        equipment_id=BARE,
        trigger_type="hours",
        trigger_threshold=Decimal("250"),
        description="",
        next_due_meter=Decimal("455.5"),
        active=True,
    )


CASES += [
    Case("health of the seeded machine", HEALTH.format(BUSY)),
    Case("health with no readings", HEALTH.format(BARE)),
    Case(
        "health of rough readings",
        HEALTH.format(BARE),
        before=worked(START, ROUGH),
        borrowed=True,
    ),
    Case(
        "health with usage climbing",
        HEALTH.format(BARE),
        before=worked(NOW, CLIMBING),
        borrowed=True,
    ),
    Case(
        "health of a steady machine",
        HEALTH.format(BARE),
        before=worked(NOW, STEADY),
        borrowed=True,
    ),
    Case(
        "health of readings going stale",
        HEALTH.format(BARE),
        before=worked(NOW - timedelta(days=30), STEADY),
        borrowed=True,
    ),
    Case("health of no machine", HEALTH.format(UNKNOWN), expect=404),
    Case(
        "health without the permission", HEALTH.format(BUSY), who="nobody", expect=403
    ),
    Case("forecast of the seeded machine", FORECAST.format(BUSY)),
    Case("forecast with no readings", FORECAST.format(BARE)),
    Case(
        "forecast to the next service",
        FORECAST.format(BARE),
        before=serviced,
        borrowed=True,
    ),
    Case(
        "forecast from health",
        FORECAST.format(BARE),
        before=worked(NOW, CLIMBING),
        borrowed=True,
    ),
    Case("forecast of no machine", FORECAST.format(UNKNOWN), expect=404),
    Case(
        "forecast without the permission",
        FORECAST.format(BUSY),
        who="nobody",
        expect=403,
    ),
    Case("what the fleet could save", OPTIMIZE),
    Case(
        "savings over a short window",
        OPTIMIZE + "?target_utilization=55.5&window_days=7",
    ),
    Case("savings with a target of nothing", OPTIMIZE + "?target_utilization=0"),
    Case(
        "savings above the target",
        OPTIMIZE + "?target_utilization=101",
        expect=422,
        by="python",
    ),
    Case("savings over no days", OPTIMIZE + "?window_days=0", expect=422, by="python"),
    Case("savings without the permission", OPTIMIZE, who="nobody", expect=403),
]

HIRE = ROOT + "/rentals/"
BACK = HIRE + "{}/return"
# The row and the events the hire sends off.
HIRED = {"INSERT oe_equipment_rental": 1} | TOLD


def hire(**changes: Any) -> dict[str, Any]:
    return {
        "equipment_id": BUSY,
        "project_id": "{shared}",
        "start_date": day(1),
        "internal_rate_per_day": "125.5",
        "internal_rate_per_hour": 20,
        "currency": "EUR",
        "override_reason": "short notice",
    } | changes


async def back_to_front(world: World) -> None:
    """The bare machine on a hire that began long ago, billed by telematics or not."""
    for number, metadata in (
        (30, "{}"),
        (31, '{"billing_mode": "telematics"}'),
        (32, "{}"),
    ):
        await world.add(
            "oe_equipment_rental",
            id=MORE.format(number),
            equipment_id=BARE,
            project_id=world.projects["shared"],
            start_date="2026-03-01",
            internal_rate_per_day=Decimal("80.25"),
            internal_rate_per_hour=0,
            currency="EUR",
            status="returned" if number == 32 else "active",
            metadata=metadata,
        )


ON_HIRE = BACK.format(MORE.format(30))
CASES += [
    Case(
        "a machine is hired", HIRE, method="POST", body=hire(), expect=201, leaves=HIRED
    ),
    Case(
        "a hire with an end and a reason",
        HIRE,
        method="POST",
        body=hire(end_date=day(9), override_reason="short notice"),
        expect=201,
        leaves=HIRED,
    ),
    Case(
        "a hire that ends before it starts",
        HIRE,
        method="POST",
        body=hire(end_date=day(0)),
        expect=409,
    ),
    Case(
        "a hire of no machine",
        HIRE,
        method="POST",
        body=hire(equipment_id=UNKNOWN),
        expect=409,
    ),
    Case(
        "a hire to a foreign project",
        HIRE,
        method="POST",
        body=hire(project_id="{foreign}"),
        expect=404,
    ),
    Case(
        "a hire without a start",
        HIRE,
        method="POST",
        body={"equipment_id": CRANE},
        expect=422,
        by="python",
    ),
    Case(
        "a hire without the permission",
        HIRE,
        method="POST",
        body=hire(),
        who="nobody",
        expect=403,
    ),
    Case(
        "a machine comes back",
        ON_HIRE + "?end_date=2026-03-10",
        method="POST",
        before=back_to_front,
        borrowed=True,
    ),
    Case(
        "a machine comes back today",
        ON_HIRE,
        method="POST",
        before=back_to_front,
        borrowed=True,
    ),
    Case(
        "a machine billed by telematics comes back",
        BACK.format(MORE.format(31)) + "?end_date=2026-03-10",
        method="POST",
        before=back_to_front,
        borrowed=True,
    ),
    Case(
        "a return before the start",
        ON_HIRE + "?end_date=2026-02-01",
        method="POST",
        expect=409,
        before=back_to_front,
        borrowed=True,
    ),
    Case(
        "a second return",
        BACK.format(MORE.format(32)),
        method="POST",
        expect=409,
        before=back_to_front,
        borrowed=True,
    ),
    Case("a return of no rental", BACK.format(UNKNOWN), method="POST", expect=404),
    Case(
        "a return in a foreign project",
        BACK.format("{rental_id_foreign}"),
        method="POST",
        expect=404,
    ),
    Case(
        "a return on a day that is none",
        ON_HIRE + "?end_date=x",
        method="POST",
        expect=422,
        by="python",
    ),
    Case(
        "a return without the permission",
        ON_HIRE,
        method="POST",
        who="nobody",
        expect=403,
    ),
]
CASES += [
    Case(
        "a hire of a retired machine",
        HIRE,
        method="POST",
        body=hire(equipment_id=BARE),
        expect=409,
    ),
]

# After the hires that succeed: the first body of a route is the one its general cases send.
CASES += [
    Case(
        "a hire of a machine with a lapsed certificate",
        HIRE,
        method="POST",
        body=hire(equipment_id=CRANE),
        expect=409,
    )
]


TELEMETRY = ROOT + "/equipment/{}/telemetry"
# Far enough ahead to be the newest reading of any machine.
FRESH = {"recorded_at": "2031-01-02T03:04:05Z"}
BODY["POST " + ROOT + "/equipment/{equipment_id}/telemetry"] = FRESH


def reading(
    name: str, machine_id: str, body: dict[str, Any], expect: int = 201, **how: Any
) -> Case:
    return post(f"a reading, {name}", TELEMETRY.format(machine_id), body, expect, **how)


CASES += [
    reading("the newest", BUSY, FRESH),
    reading(
        "with every figure",
        CRANE,
        {
            "recorded_at": "2031-02-03T04:05:06.5+02:00",
            "fuel_level": "55.5",
            "hour_meter": "99999",
            "odometer_km": 123456,
            "lat": 49.25,
            "lng": 8.5,
            "engine_status": "running",
            "idle_hours": "3.25",
            "fuel_used_l": 120,
            "fault_codes": ["E-1", "Ü"],
            "source": "telematics",
            "raw_payload": {"b": 1, "a": [1.5, None, "x"]},
        },
    ),
    reading(
        "older than the last",
        BUSY,
        {"recorded_at": "2001-01-01T00:00:00", "hour_meter": 1},
    ),
    reading("of no machine", UNKNOWN, FRESH, 404, leaves={}),
    reading("with no moment", BUSY, {}, 422, by="python", leaves={}),
    reading("off the globe", BUSY, FRESH | {"lat": 91}, 422, by="python", leaves={}),
    reading("by a viewer", BUSY, FRESH, 403, who="viewer", leaves={}),
]
