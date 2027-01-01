"""Service and maintenance: contracts on and off projects, their tickets, work orders and schedules."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from generated.service import CASES as WRITTEN
from generated.service import ROWS
from kit import (
    UNKNOWN,
    Case,
    World,
    as_sent,
    put,
)

TABLES = [
    "oe_service_debrief",
    "oe_service_work_order_item",
    "oe_service_work_order",
    "oe_service_ticket",
    "oe_service_schedule",
    "oe_service_asset",
    "oe_service_recurring_schedule",
    "oe_service_contract",
    "oe_service_sla_definition",
    "oe_service_checklist",
]
ROOT = "/api/v1/service/"
CONTRACTS, ASSETS, TICKETS = ROOT + "contracts/", ROOT + "assets/", ROOT + "tickets/"
ORDERS, SCHEDULES, RECURRING = ROOT + "work-orders/", ROOT + "schedules/", ROOT + "recurring-schedules/"
CUSTOMER = "7a1d7a1e-0c57-4d6e-8c3a-2f9b1d5e6a10"
#: Who the contract is for, and the project it is on.
PLACES = ("shared", "own", "foreign", "company", "archived", None)


def day(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).date().isoformat()


def moment(days: float) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


_BULK = """
INSERT INTO oe_service_ticket
    (id, contract_id, ticket_number, title, description, priority, reported_at, status, created_at, updated_at)
SELECT gen_random_uuid()::text, $1, 'B-' || lpad(i::text, 6, '0'), 'Bulk', '', 'low',
       '2025-01-01T00:00:00.' || lpad(i::text, 6, '0') || '+00:00', 'closed', $2, $2
FROM generate_series(0, $3::int - 1) AS i
"""


async def seed(world: World) -> None:
    await put(world, ROWS)
    start = datetime(2025, 1, 1, tzinfo=UTC)
    clock = iter(start + timedelta(seconds=i) for i in range(1_000_000))

    async def add(table: str, **values: object) -> str:
        return await world.add(table, created_at=next(clock), **values)

    for at, place in enumerate(PLACES):
        name = place or "none"
        # What a change sends is laid over stored metadata, so there has to be some.
        stored = {"metadata": '{"a": 1, "z": 2}'}
        contract = await add(
            "oe_service_contract",
            **stored,
            customer_id=CUSTOMER,
            project_id=world.projects[place] if place else None,
            contract_number=f"SC-{name}",
            title=f"Wartung {name} ü",
            description="",
            period_start="2026-01-01",
            period_end="2027-03-01",
            sla_tier="standard",
            status="draft" if place == "own" else "active",
            value=Decimal("1000.00") if at % 2 == 0 else Decimal("0"),
            currency="EUR",
            auto_renew=at % 2 == 0,
        )
        world.objects[f"contract_{name}"] = contract
        asset = await add(
            "oe_service_asset", contract_id=contract, asset_type="lift", name=f"Lift {name}", status="active", **stored
        )
        world.objects[f"asset_{name}"] = asset
        for i, days in enumerate((-3, 30, 31)):
            schedule = await add(
                "oe_service_schedule",
                **stored,
                asset_id=asset,
                frequency="quarterly",
                next_due_date=day(days),
                is_active=i != 0 or at % 2 == 0,
            )
            world.objects[f"schedule_{name}"] = schedule
        for i, status in enumerate(("new", "assigned", "in_progress", "resolved", "cancelled")):
            ticket = await add(
                "oe_service_ticket",
                contract_id=contract,
                asset_id=asset if i else None,
                ticket_number=f"T-{i}",
                title=f"Störung {i}",
                description="",
                priority="high" if i % 2 else "med",
                reported_at=moment(-100 + at + i / 10),
                sla_due_at=moment(-1) if i < 2 or status == "resolved" else moment(5) if i == 2 else None,
                status=status,
                reported_by=world.people["ben"] if status == "in_progress" else None,
            )
            world.objects.setdefault(f"ticket_{name}", ticket)
            world.objects[f"{status}_{name}"] = ticket
            order = await add(
                "oe_service_work_order",
                **stored,
                ticket_id=ticket,
                work_order_number=f"WO-{name}-{i}",
                status=("scheduled", "dispatched", "completed", "billed", "cancelled")[i],
                debrief_summary="",
                billed_amount=Decimal(("0", "0.00", "120.55", "79.45", "999")[i]),
                currency="EUR",
                technician_id=world.people["ben"] if i % 2 else None,
                completed_at=moment(-1 if i == 2 else -45) if i in (2, 3) else None,
            )
            world.objects.setdefault(f"order_{name}", order)
            world.objects[f"order_{status}_{name}"] = order
            if status == "assigned":
                world.objects[f"part_{name}"] = await add(
                    "oe_service_work_order_item",
                    work_order_id=order,
                    item_type="material",
                    description="Dichtung ü",
                    quantity=Decimal("2.5"),
                    unit="pcs",
                    unit_rate=Decimal("0.0001") if at else Decimal("12.3"),
                    total=Decimal("30.75"),
                    metadata='{"a": 1}',
                )
            for line in range(3 if i == 0 else 0):
                world.objects[f"hours_{name}"] = await add(
                    "oe_service_work_order_item",
                    work_order_id=order,
                    item_type="labor",
                    description=f"Line {line}",
                    quantity=Decimal("1.5"),
                    unit="h",
                    unit_rate=Decimal("0.0001"),
                    total=Decimal("0.00"),
                )
        if place is None:
            running = await add(
                "oe_service_work_order",
                ticket_id=world.objects["in_progress_none"],
                work_order_number="WO-running",
                status="in_progress",
                debrief_summary="so far",
                customer_signature="s",
                billed_amount=Decimal("0"),
                currency="CHF",
            )
            world.objects["running"] = running
            for total in ("10.10", "0.05"):
                await add(
                    "oe_service_work_order_item",
                    work_order_id=running,
                    item_type="fee",
                    description="",
                    quantity=Decimal("1"),
                    unit="",
                    unit_rate=Decimal(total),
                    total=Decimal(total),
                )
        if place:
            for param, what in (("contract", "contract"), ("asset", "asset"), ("ticket", "ticket")):
                world.objects[f"{param}_id_{place}"] = world.objects[f"{what}_{name}"]
            world.objects[f"wo_id_{place}"] = world.objects[f"order_{name}"]
            world.objects[f"schedule_id_{place}"] = world.objects[f"schedule_{name}"]
        world.objects[f"recurring_{name}"] = await add(
            "oe_service_recurring_schedule",
            project_id=world.projects[place] if place else None,
            name=f"Rundgang {name}",
            rrule="FREQ=MONTHLY",
            template_ticket_data='{"priority": "low"}',
            enabled=True,
            metadata="{}",
        )
    world.objects["contract_late"] = await add(
        "oe_service_contract",
        customer_id=CUSTOMER,
        project_id=world.projects["shared"],
        contract_number="SC-late",
        title="Wartung late",
        description="",
        period_start="2026-01-01",
        period_end="2027-03-01",
        sla_tier="standard",
        status="active",
        value=Decimal("0"),
        currency="EUR",
        auto_renew=False,
        metadata="{}",
    )
    await add(
        "oe_service_ticket",
        contract_id=world.objects["contract_late"],
        ticket_number="T-late",
        title="Late",
        description="",
        priority="low",
        reported_at=moment(-90),
        sla_due_at=moment(-1),
        status="new",
    )
    world.objects["sla_a"] = await add(
        "oe_service_sla_definition",
        name="Gold",
        description="",
        response_time_minutes=60,
        resolution_time_minutes=480,
        severity_levels="{}",
        is_active=True,
        metadata='{"a": 1, "z": 2}',
    )
    world.objects["checklist_a"] = await add(
        "oe_service_checklist", name="Jahrespruefung", description="", items="[]", is_active=True, metadata='{"a": 1}'
    )
    # Python loads every ticket of a listed contract, so their number stays in the thousands.
    await world.db.execute(_BULK, world.objects["contract_shared"], start, min(max(world.scale, 300), 5000))


def numbers(key: str, *wanted: str) -> object:
    """Whether exactly the records of these places are in the list, apart from the generated ones."""

    def check(body: object) -> bool:
        rows = body["items"] if isinstance(body, dict) else body
        found = {row[key] for row in rows}
        return found == set(wanted)

    return check


#: A list across projects is left to Python, so the common cases ask for one project.
#: So is a look for late tickets across contracts.
BASE = {
    "GET " + RECURRING: RECURRING + "?project_id={shared}",
    # One late ticket, since Python names several in no order.
    "POST " + TICKETS + "check-breaches": TICKETS + "check-breaches?contract_id={contract_late}",
}

EMPTY = [
    Case(f"nothing on file: {path}", path, check=lambda body: body == [] or body["total"] == 0)
    for path in (CONTRACTS, TICKETS, ORDERS, ROOT + "sla-definitions/", ROOT + "checklists/")
]

ONE = {
    "contract": CONTRACTS + "{contract_%s}",
    "dashboard": CONTRACTS + "{contract_%s}/dashboard",
    "asset": ASSETS + "{asset_%s}",
    "ticket": TICKETS + "{ticket_%s}",
    "order": ORDERS + "{order_%s}",
    "schedule": SCHEDULES + "{schedule_%s}",
}
LISTS = {
    "assets": ASSETS + "?contract_id={contract_%s}",
    "schedules": SCHEDULES + "?asset_id={asset_%s}",
    "tickets of a contract": TICKETS + "?contract_id={contract_%s}",
}

CASES = [
    *WRITTEN,
    *(
        Case(f"{what}: {place}", path % place, expect=200)
        for what, path in (ONE | LISTS).items()
        for place in ("shared", "none")
    ),
    *(
        Case(f"{what} of a foreign project", path % "foreign", who="stranger", expect=404, by="python")
        for what, path in (ONE | LISTS).items()
    ),
    *(
        Case(f"{what} of a foreign project, administrator", path % "foreign", who="admin")
        for what, path in (ONE | LISTS).items()
    ),
    *(Case(f"{what}: unknown", path % "nothing", expect=404, by="python") for what, path in ONE.items()),
    Case(
        "contracts of everything open", CONTRACTS, check=numbers("contract_number", "SC-shared", "SC-late", "SC-none")
    ),
    Case(
        "contracts, administrator, nothing archived",
        CONTRACTS,
        who="admin",
        check=numbers("contract_number", "SC-shared", "SC-late", "SC-own", "SC-foreign", "SC-company", "SC-none"),
    ),
    Case(
        "contracts of a project",
        CONTRACTS + "?project_id={shared}",
        check=numbers("contract_number", "SC-shared", "SC-late"),
    ),
    Case("contracts of a project, status left out", CONTRACTS + "?project_id={shared}&status=draft"),
    Case(
        "contracts of a foreign project", CONTRACTS + "?project_id={foreign}", who="stranger", expect=404, by="python"
    ),
    Case("contracts of a customer", CONTRACTS + f"?customer_id={CUSTOMER}&status=active", who="admin"),
    Case("contracts, a page", CONTRACTS + "?limit=1&offset=1", who="admin", check=lambda body: len(body) == 1),
    Case("contracts, too long a page", CONTRACTS + "?limit=201", expect=422, by="python"),
    Case("assets without a contract", ASSETS, expect=422, by="python"),
    Case("assets by status", ASSETS + "?contract_id={contract_shared}&status=retired", check=lambda body: body == []),
    Case("schedules without an asset", SCHEDULES, expect=422, by="python"),
    Case("tickets of everything open", TICKETS + "?limit=200", check=lambda body: body["total"] >= 310),
    Case("tickets, administrator", TICKETS + "?priority=high", who="admin", check=lambda body: body["total"] == 10),
    Case("tickets of a project", TICKETS + "?project_id={shared}&status=new&priority=med"),
    Case("tickets far behind", TICKETS + "?offset=100000", check=lambda body: body["items"] == []),
    Case("orders of everything open", ORDERS, check=lambda body: body["total"] == 11),
    Case(
        "orders of a project",
        ORDERS + "?project_id={shared}",
        check=lambda body: sorted(len(row["items"]) for row in body["items"]) == [0, 0, 0, 1, 3],
    ),
    Case("orders of a technician", ORDERS + "?technician_id={ben}&status=billed", who="admin"),
    Case("orders of a foreign project", ORDERS + "?project_id={foreign}", who="stranger", expect=404, by="python"),
    Case("recurring of a project", RECURRING + "?project_id={shared}"),
    Case(
        "recurring, switched off",
        RECURRING + "?project_id={shared}&enabled=false",
        check=lambda body: not any(r["enabled"] for r in body),
    ),
    Case("recurring, no project", RECURRING, who="admin", by="python"),
    Case(
        "dashboard numbers",
        CONTRACTS + "{contract_shared}/dashboard",
        check=lambda body: (
            (
                body["open_tickets"],
                body["sla_breaches"],
                body["scheduled_work_orders"],
                body["completed_work_orders_30d"],
                body["billed_amount_total"],
                body["monthly_revenue"],
                body["upcoming_ppm_30d"],
            )
            == (3, 2, 2, 1, "120.55", "71.43", 2)
        ),
    ),
]

CONTRACT, ASSET = CONTRACTS + "{contract_id}", ASSETS + "{asset_id}"
TICKET, ORDER = TICKETS + "{ticket_id}", ORDERS + "{wo_id}"
SCHEDULE, RECURRENCE = SCHEDULES + "{schedule_id}", RECURRING + "{schedule_id}"
SLAS, CHECKLISTS = ROOT + "sla-definitions/", ROOT + "checklists/"
SLA, CHECKLIST = SLAS + "{sla_id}", CHECKLISTS + "{checklist_id}"
RECORDS = {
    f"{method} {path}": True
    for method, paths in (
        ("PATCH", (CONTRACT, ASSET, ORDER, SCHEDULE)),
        ("DELETE", (CONTRACT, ASSET, TICKET, ORDER, SCHEDULE)),
    )
    for path in paths
}
BODY = {
    "PATCH " + CONTRACT: {"title": " Umbenannt "},
    "POST " + ASSETS: {"contract_id": "{contract_shared}", "asset_type": "pump"},
    "PATCH " + ASSET: {"name": "Pumpe"},
    "PATCH " + ORDER: {"status": "dispatched"},
    "PATCH " + TICKET: {"title": "Aufzug"},
    "POST " + SCHEDULES: {"asset_id": "{asset_shared}", "next_due_date": "2027-01-01"},
    "PATCH " + SCHEDULE: {"frequency": "monthly"},
    "PATCH " + RECURRENCE: {"enabled": False},
    "POST " + SLAS: {"name": "Silber"},
    "PATCH " + SLA: {"name": "Platin"},
    "POST " + CHECKLISTS: {"name": "Liste"},
    "PATCH " + CHECKLIST: {"name": "Neue Liste"},
    "POST " + TICKETS: {"contract_id": "{contract_shared}", "title": "Aufzug steht"},
    "POST " + TICKET + "/dispatch": {"technician_id": "{ben}"},
    "POST " + ORDERS: {"ticket_id": "{ticket_shared}"},
    "POST " + ORDER + "/complete": {"debrief": {}},
    "POST " + RECURRING: {"name": "Runde", "rrule": "FREQ=DAILY", "next_run_at": "2027-01-01T06:00:00Z"},
}
GERMAN = {"Accept-Language": "de"}


def post(name: str, path: str, body: Any = None, expect: int = 201, **how: Any) -> Case:
    return Case(name, path, method="POST", expect=expect, body=body, **how)


def patch(name: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, method="PATCH", expect=expect, body=body, **how)


def delete(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    return Case(name, path, method="DELETE", expect=expect, **{"who": "manager", **how})


def one(kind: str, table: str, count: int = 1) -> dict[str, int]:
    return {f"{kind} oe_service_{table}": count}


def is_(**wanted: Any):  # noqa: ANN201
    return lambda body: all(body[name] == value for name, value in wanted.items())


def gone(*kinds: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for kind in kinds:
        found |= one("DELETE", kind, 3 if kind == "work_order_item" else 1)
    return found


def removal(what: str, path: str, table: str, leaves: dict[str, int] | None = None) -> list[Case]:
    """The cases of a removal, the path ending in the name of the record."""
    unknown = path.rsplit("/", 1)[0] + "/" + UNKNOWN
    return [
        delete(f"delete {what}", path, leaves=leaves or one("DELETE", table)),
        delete(f"delete {what}, unknown", unknown, 404, leaves={}),
        delete(f"delete {what}, unknown, German", unknown, 404, headers=GERMAN, leaves={}),
        delete(f"delete {what} twice", path, again=404),
        delete(f"delete {what} without the right", path, 403, who="ann", leaves={}),
    ]


FULL_ASSET = {
    "contract_id": "{contract_shared}",
    "asset_tag": " A-7 ",
    "asset_type": " pump ",
    "name": "Pumpe \u00d6",
    "location": "",
    "manufacturer": "m",
    "model": None,
    "serial": "s",
    "install_date": "2026-02-30",
    "warranty_until": None,
    "status": "maintenance",
    "metadata": {"z": 1, "a": [None, True, 2.5]},
    "nobody": "asks",
}

WRITES = [
    # Contracts.
    patch("change a contract", CONTRACTS + "{contract_shared}", {"title": " Neu "}, leaves=one("UPDATE", "contract")),
    patch(
        "change all of a contract",
        CONTRACTS + "{contract_shared}",
        {
            "project_id": "{shared}",
            "title": "T",
            "description": "d",
            "period_start": "2026-02-01",
            "period_end": "2028-02-30",
            "sla_definition_id": "{sla_a}",
            "sla_tier": "gold",
            "status": "expired",
            "value": "1234.5",
            "currency": "CHF",
            "auto_renew": False,
            "metadata": {"b": 2},
        },
        check=is_(status="expired", currency="CHF"),
        leaves=one("UPDATE", "contract"),
    ),
    patch(
        "a contract as it is", CONTRACTS + "{contract_shared}", {"status": "active"}, leaves=one("UPDATE", "contract")
    ),
    patch("change nothing of a contract", CONTRACTS + "{contract_shared}", {}, leaves={}),
    patch("a contract back to draft", CONTRACTS + "{contract_shared}", {"status": "draft"}, 409, leaves={}),
    patch(
        "a contract back to draft, German",
        CONTRACTS + "{contract_shared}",
        {"status": "draft"},
        409,
        headers=GERMAN,
        leaves={},
    ),
    patch("a contract that ends early", CONTRACTS + "{contract_shared}", {"period_end": "2025-01-01"}, 422, leaves={}),
    patch("a contract that starts late", CONTRACTS + "{contract_shared}", {"period_start": "2029-01-01"}, 422),
    patch("a contract to a foreign project", CONTRACTS + "{contract_shared}", {"project_id": "{foreign}"}, 404),
    patch("a contract off every project", CONTRACTS + "{contract_shared}", {"project_id": None}),
    patch("a foreign contract", CONTRACTS + "{contract_foreign}", {"title": "x"}, 404, leaves={}),
    patch("an unknown contract", CONTRACTS + UNKNOWN, {"title": "x"}, 404, leaves={}),
    patch("a contract of minus", CONTRACTS + "{contract_shared}", {"value": -1}, 422, by="python"),
    patch("a contract without a title", CONTRACTS + "{contract_shared}", {"title": None}, 0, by="python"),
    patch("change a contract at once", CONTRACTS + "{contract_shared}", {"title": "y"}, together=3),
    delete("delete a contract with all of it", CONTRACTS + "{contract_shared}"),
    delete("delete a contract twice", CONTRACTS + "{contract_own}", who="admin", again=404),
    delete("delete an unknown contract", CONTRACTS + UNKNOWN, 404, leaves={}),
    delete("delete an unknown contract, German", CONTRACTS + UNKNOWN, 404, headers=GERMAN, leaves={}),
    delete("delete a foreign contract", CONTRACTS + "{contract_foreign}", 404, leaves={}),
    delete("delete a contract without the right", CONTRACTS + "{contract_shared}", 403, who="ann"),
    # Assets.
    post("a new asset", ASSETS, BODY["POST " + ASSETS], leaves=one("INSERT", "asset")),
    post("an asset with all of it", ASSETS, FULL_ASSET, check=is_(asset_tag="A-7", asset_type="pump")),
    post("an asset of an unknown contract", ASSETS, {"contract_id": UNKNOWN, "asset_type": "x"}, 404, leaves={}),
    post(
        "an asset of an unknown contract, German",
        ASSETS,
        {"contract_id": UNKNOWN, "asset_type": "x"},
        404,
        headers=GERMAN,
        leaves={},
    ),
    post("an asset of a foreign contract", ASSETS, {"contract_id": "{contract_foreign}", "asset_type": "x"}, 404),
    post("an asset twice", ASSETS, BODY["POST " + ASSETS], again=201),
    post("an asset at once", ASSETS, BODY["POST " + ASSETS], together=3, statuses=(201,)),
    post("an asset of no type", ASSETS, {"contract_id": "{contract_shared}"}, 422, by="python"),
    patch("change an asset to a padded key", ASSETS + "{asset_shared}", {"metadata": {" k ": 1}}, by="python"),
    patch("change an asset", ASSETS + "{asset_shared}", {"name": "n", "location": None, "metadata": {"k": 1}}),
    patch("change nothing of an asset", ASSETS + "{asset_shared}", {}, leaves={}),
    patch("a foreign asset", ASSETS + "{asset_foreign}", {"name": "x"}, 404, leaves={}),
    patch("an unknown asset", ASSETS + UNKNOWN, {"name": "x"}, 404, leaves={}),
    patch("change an asset at once", ASSETS + "{asset_shared}", {"name": "y"}, together=3),
    delete("delete an asset", ASSETS + "{asset_shared}"),
    delete("delete an asset twice", ASSETS + "{asset_own}", who="admin", again=404),
    delete("delete an unknown asset", ASSETS + UNKNOWN, 404, leaves={}),
    delete("delete a foreign asset", ASSETS + "{asset_foreign}", 404, leaves={}),
    # Tickets.
    *removal("a ticket", TICKETS + "{ticket_shared}", "ticket", gone("ticket", "work_order", "work_order_item")),
    delete("delete a foreign ticket", TICKETS + "{ticket_foreign}", 404, leaves={}),
    # Work orders.
    patch(
        "dispatch a work order",
        ORDERS + "{order_shared}",
        {
            "status": "dispatched",
            "scheduled_for": "2026-07-01 08:30",
            "technician_id": "{ben}",
            "debrief_summary": " ok ",
            "currency": "CHF",
            "metadata": {"m": 1},
        },
        check=lambda body: body["status"] == "dispatched" and len(body["items"]) == 3,
        leaves=one("UPDATE", "work_order"),
    ),
    patch("change nothing of a work order", ORDERS + "{order_shared}", {}, leaves={}),
    patch("a work order done too soon", ORDERS + "{order_shared}", {"status": "completed"}, 409, leaves={}),
    patch(
        "a work order done too soon, German",
        ORDERS + "{order_shared}",
        {"status": "completed"},
        409,
        headers=GERMAN,
        leaves={},
    ),
    patch("a work order at no time", ORDERS + "{order_shared}", {"scheduled_for": "tomorrow"}, 422, by="python"),
    patch("a foreign work order", ORDERS + "{order_foreign}", {"currency": "x"}, 404, leaves={}),
    patch("an unknown work order", ORDERS + UNKNOWN, {"currency": "x"}, 404, leaves={}),
    patch("change a work order at once", ORDERS + "{order_shared}", {"currency": "x"}, together=3),
    *removal("a work order", ORDERS + "{order_shared}", "work_order", gone("work_order", "work_order_item")),
    delete("delete a foreign work order", ORDERS + "{order_foreign}", 404, leaves={}),
    # Maintenance schedules.
    post("a new schedule", SCHEDULES, BODY["POST " + SCHEDULES], leaves=one("INSERT", "schedule")),
    post(
        "a schedule with all of it",
        SCHEDULES,
        {
            "asset_id": "{asset_shared}",
            "frequency": "annual",
            "next_due_date": "2027-13-40",
            "checklist_template_id": "{checklist_a}",
            "is_active": False,
            "metadata": {"a": 1},
        },
        check=is_(frequency="annual", is_active=False),
    ),
    post("a schedule of an unknown asset", SCHEDULES, {"asset_id": UNKNOWN, "next_due_date": "2027-01-01"}, 404),
    post(
        "a schedule of a foreign asset",
        SCHEDULES,
        {"asset_id": "{asset_foreign}", "next_due_date": "2027-01-01"},
        404,
        leaves={},
    ),
    post("a schedule twice", SCHEDULES, BODY["POST " + SCHEDULES], again=201),
    post("a schedule at once", SCHEDULES, BODY["POST " + SCHEDULES], together=3, statuses=(201,)),
    post("a schedule without a day", SCHEDULES, {"asset_id": "{asset_shared}"}, 422, by="python"),
    patch(
        "change a schedule",
        SCHEDULES + "{schedule_shared}",
        {"next_due_date": "2027-05-05", "last_completed_at": "2026-05-05T10:00:00+02:00", "is_active": True},
        leaves=one("UPDATE", "schedule"),
    ),
    patch("change nothing of a schedule", SCHEDULES + "{schedule_shared}", {}, leaves={}),
    patch("a foreign schedule", SCHEDULES + "{schedule_foreign}", {"is_active": False}, 404, leaves={}),
    patch("an unknown schedule", SCHEDULES + UNKNOWN, {"is_active": False}, 404, leaves={}),
    patch("change a schedule at once", SCHEDULES + "{schedule_shared}", {"is_active": False}, together=3),
    *removal("a schedule", SCHEDULES + "{schedule_shared}", "schedule"),
    delete("delete a foreign schedule", SCHEDULES + "{schedule_foreign}", 404, leaves={}),
    delete("delete a schedule at once", SCHEDULES + "{schedule_shared}", together=4, statuses=(204, 404)),
    # Recurring schedules.
    patch(
        "change a recurring schedule",
        RECURRING + "{recurring_shared}",
        {
            "name": "n",
            "rrule": "FREQ=WEEKLY;BYDAY=MO",
            "template_ticket_data": {"priority": "high"},
            "next_run_at": "2027-01-01T00:00:00Z",
            "enabled": False,
            "metadata": {"m": 1},
        },
        check=is_(name="n", enabled=False),
        leaves=one("UPDATE", "recurring_schedule"),
    ),
    patch("change nothing of a recurring schedule", RECURRING + "{recurring_shared}", {}, leaves={}),
    patch("a recurring schedule off every project", RECURRING + "{recurring_none}", {"name": "x"}),
    patch("a recurring schedule of the own project", RECURRING + "{recurring_own}", {"name": "x"}, who="lead"),
    patch("a recurring schedule of a foreign project", RECURRING + "{recurring_foreign}", {"name": "x"}, 404),
    patch(
        "a recurring schedule to a foreign project",
        RECURRING + "{recurring_shared}",
        {"project_id": "{foreign}"},
        404,
        leaves={},
    ),
    patch("an unknown recurring schedule", RECURRING + UNKNOWN, {"name": "x"}, 404, leaves={}),
    patch("an unknown recurring schedule, German", RECURRING + UNKNOWN, {"name": "x"}, 404, headers=GERMAN),
    patch("a rule that is none", RECURRING + "{recurring_shared}", {"rrule": "weekly"}, 422, by="python"),
    patch("change a recurring schedule at once", RECURRING + "{recurring_shared}", {"name": "y"}, together=3),
    *removal("a recurring schedule", RECURRING + "{recurring_shared}", "recurring_schedule"),
    delete("delete a foreign recurring schedule", RECURRING + "{recurring_foreign}", 404, leaves={}),
    delete("delete a recurring schedule at once", RECURRING + "{recurring_none}", together=4, statuses=(204, 404)),
    # Service levels.
    post("a new service level", SLAS, BODY["POST " + SLAS], leaves=one("INSERT", "sla_definition")),
    post(
        "a service level with all of it",
        SLAS,
        {
            "name": " Bronze ",
            "description": "d",
            "response_time_minutes": 1,
            "resolution_time_minutes": 2,
            "severity_levels": {"high": {"response": 1.5}},
            "is_active": False,
            "metadata": {"a": 1},
        },
        check=is_(name="Bronze", response_time_minutes=1),
    ),
    post("a service level twice", SLAS, BODY["POST " + SLAS], again=201),
    post("a service level at once", SLAS, BODY["POST " + SLAS], together=3, statuses=(201,)),
    post("a service level of no time", SLAS, {"name": "x", "response_time_minutes": 0}, 422, by="python"),
    patch(
        "change a service level",
        SLAS + "{sla_a}",
        {"response_time_minutes": 30, "severity_levels": {"a": 1}, "metadata": {"z": 3, "b": 1}},
        check=is_(response_time_minutes=30, metadata={"a": 1, "z": 3, "b": 1}),
        leaves=one("UPDATE", "sla_definition"),
    ),
    patch("change nothing of a service level", SLAS + "{sla_a}", {}, leaves={}),
    patch("an unknown service level", SLAS + UNKNOWN, {"name": "x"}, 404, leaves={}),
    patch("change a service level at once", SLAS + "{sla_a}", {"name": "y"}, together=3),
    *removal("a service level", SLAS + "{sla_a}", "sla_definition"),
    delete("delete a service level at once", SLAS + "{sla_a}", together=4, statuses=(204, 404)),
    # Checklists.
    post("a new checklist", CHECKLISTS, BODY["POST " + CHECKLISTS], leaves=one("INSERT", "checklist")),
    post(
        "a checklist with all of it",
        CHECKLISTS,
        {
            "name": " L ",
            "description": "d",
            "asset_type": "lift",
            "items": [{"q": "Bremse", "ok": None}, {}],
            "is_active": False,
            "metadata": {"a": 1},
        },
        check=is_(name="L", asset_type="lift"),
    ),
    post("a checklist twice", CHECKLISTS, BODY["POST " + CHECKLISTS], again=201),
    post("a checklist at once", CHECKLISTS, BODY["POST " + CHECKLISTS], together=3, statuses=(201,)),
    post("a checklist without a name", CHECKLISTS, {}, 422, by="python"),
    patch(
        "change a checklist",
        CHECKLISTS + "{checklist_a}",
        {"items": [{"q": 1}], "asset_type": None, "metadata": {"b": 2}},
        check=is_(metadata={"b": 2}, items=[{"q": 1}]),
        leaves=one("UPDATE", "checklist"),
    ),
    patch("change nothing of a checklist", CHECKLISTS + "{checklist_a}", {}, leaves={}),
    patch("an unknown checklist", CHECKLISTS + UNKNOWN, {"name": "x"}, 404, leaves={}),
    patch("change a checklist at once", CHECKLISTS + "{checklist_a}", {"name": "y"}, together=3),
    *removal("a checklist", CHECKLISTS + "{checklist_a}", "checklist"),
    delete("delete a checklist at once", CHECKLISTS + "{checklist_a}", together=4, statuses=(204, 404)),
]
CASES += WRITES

NEW_TICKET = TICKETS + "{new_shared}"
RUNNING = TICKETS + "{in_progress_shared}"
TICKET_SET = one("UPDATE", "ticket")


def ticket(name: str, body: Any, expect: int = 200, path: str = NEW_TICKET, **how: Any) -> Case:
    how.setdefault("leaves", TICKET_SET if expect < 300 else {})
    return patch(name, path, body, expect, **how)


CASES += [
    ticket("change a ticket", {"title": " Neu ", "description": "d", "priority": "critical", "metadata": {"b": 1}}),
    ticket(
        "change what a dispatcher may",
        {
            "assigned_to": "tech",
            "sla_due_at": "2026-05-06T07:08:09Z",
            "asset_id": "{asset_shared}",
            "status": "assigned",
        },
        who="manager",
    ),
    ticket("a ticket without its asset", {"asset_id": None}),
    ticket("change nothing of a ticket", {}, leaves={}),
    ticket("a ticket assigned by an editor", {"assigned_to": None}, 403),
    ticket("a deadline and a person by an editor", {"sla_due_at": None, "assigned_to": "x"}, 403),
    ticket("an asset of another contract", {"asset_id": "{asset_own}"}, 400),
    ticket("an asset nobody has", {"asset_id": UNKNOWN}, 400),
    ticket("a ticket resolved too early", {"status": "resolved"}, 409),
    ticket("a status it has", {"status": "new"}),
    ticket("a ticket resolved", {"status": "resolved"}, path=RUNNING),
    ticket("a ticket closed", {"status": "closed"}, path=TICKETS + "{resolved_shared}"),
    ticket("a cancelled ticket back", {"status": "new"}, 409, path=TICKETS + "{cancelled_shared}"),
    ticket("a status that is null", {"status": None}, 0, by="python", leaves={}),
    ticket("a title that is too long", {"title": "x" * 501}, 422, by="python"),
    ticket("a ticket of nobody", {"title": "x"}, 404, path=TICKETS + UNKNOWN),
    ticket("a foreign ticket", {"title": "x"}, 404, path=TICKETS + "{ticket_foreign}"),
]

# What other modules hear of.
DELIVERY = "oe_integrations_delivery"


def heard(events: int, lines: int = 0) -> dict[str, int]:
    """The deliveries of the webhook and the lines of the timeline that the events of a change leave."""
    found = {f"INSERT {DELIVERY}": events, f"UPDATE {DELIVERY}": events}
    return found | ({"INSERT oe_activity_log": lines} if lines else {})


#: A message to a person is a row, and an event of its own.
MESSAGE = {"INSERT oe_notifications_notification": 1}
ORDER_SET = one("UPDATE", "work_order")


def act(name: str, path: str, body: Any = None, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", {} if expect >= 400 else None)
    return post(name, path, body, expect, **{"who": "manager", **how})


def refusals(what: str, root: str, row: str, tail: str, body: Any = None, who: str = "viewer") -> list[Case]:
    return [
        act(f"{what}, unknown", f"{root}{UNKNOWN}{tail}", body, 404),
        act(f"{what}, unknown, German", f"{root}{UNKNOWN}{tail}", body, 404, headers=GERMAN),
        act(f"{what}, foreign", f"{root}{{{row}_foreign}}{tail}", body, 404, who="stranger"),
        act(f"{what} without the right", f"{root}{{{row}_shared}}{tail}", body, 403, who=who),
    ]


SENT = {"technician_id": "{ben}", "scheduled_for": "2026-07-01 08:30:00.5+0200", "notes": " n "}
DONE = {
    "debrief": {
        "problem": " Tür klemmt ",
        "cause": "Rost",
        "solution": "ö" * 1200,
        "root_cause_category": "wear",
        "follow_up_required": True,
        "metadata": {"k": [1, None]},
    },
    "customer_signature": " data ",
}
LINES = [
    {"item_type": "material", "description": " Seil ", "quantity": "1.5", "unit": " m ", "unit_rate": "0.03"},
    {"quantity": "0.5", "unit_rate": "0.01"},
    {"item_type": "fee", "total": "12.345", "metadata": {"a": 1}},
    {"item_type": "travel", "quantity": 1.23456, "unit_rate": 2, "total": None},
]
RUNNING_ORDER = ORDERS + "{running}"
PART = ORDERS + "{order_assigned_%s}/items/{part_%s}/request-purchase"
CHECK = TICKETS + "check-breaches"


def new_ticket(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {} if expect >= 400 else None)
    return post(f"a new ticket, {name}", TICKETS, {"contract_id": "{contract_shared}", **body}, expect, **how)


def new_order(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {} if expect >= 400 else None)
    return post(f"a new order, {name}", ORDERS, {"ticket_id": "{ticket_shared}", **body}, expect, **how)


def new_recurring(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {} if expect >= 400 else None)
    return post(f"a new recurring schedule, {name}", RECURRING, BODY["POST " + RECURRING] | body, expect, **how)


CASES += [
    # Tickets.
    new_ticket(
        "the least",
        {},
        leaves=one("INSERT", "ticket") | heard(1),
        check=is_(status="new", priority="med", source="manual", sla_due_at=None),
    ),
    new_ticket(
        "all of it",
        {
            "asset_id": "{asset_shared}",
            "title": " Störung ",
            "description": " d ",
            "priority": "critical",
            "reported_at": None,
            "reported_by": " Hausmeister ",
            "assigned_to": "{ben}",
            "source": "email",
            "metadata": {"a": [1, None]},
        },
        leaves=one("INSERT", "ticket") | MESSAGE | heard(3),
        check=is_(status="assigned", title="Störung", reported_by="Hausmeister"),
    ),
    new_ticket(
        "empty names",
        {"reported_by": "", "assigned_to": ""},
        check=lambda body: body["status"] == "new" and body["assigned_to"] == "" and body["reported_by"] != "",
    ),
    new_ticket("assigned to a name", {"assigned_to": "Kolonne 7"}, leaves=one("INSERT", "ticket") | heard(2)),
    new_ticket("no project", {"contract_id": "{contract_none}"}),
    new_ticket("twice", {}, again=201, leaves=one("INSERT", "ticket", 2) | heard(2)),
    new_ticket("an asset of another contract", {"asset_id": "{asset_own}"}, 400),
    new_ticket("an unknown asset, German", {"asset_id": UNKNOWN}, 400, headers=GERMAN),
    new_ticket("an unknown contract", {"contract_id": UNKNOWN}, 404),
    new_ticket("an unknown contract, German", {"contract_id": UNKNOWN}, 404, headers=GERMAN),
    new_ticket("a foreign contract", {"contract_id": "{contract_foreign}"}, 404, who="stranger"),
    new_ticket("a viewer", {}, 403, who="viewer"),
    new_ticket("reported earlier", {"reported_at": "2026-05-05T10:00:00Z"}, by="python"),
    new_ticket("no such priority", {"priority": "urgent"}, 422, by="python"),
    new_ticket("a null title", {"title": None}, 422, by="python"),
    act("dispatch a ticket", NEW_TICKET + "/dispatch", SENT, leaves=TICKET_SET | MESSAGE | heard(2)),
    act(
        "dispatch a ticket to a name with spaces",
        NEW_TICKET + "/dispatch",
        {"technician_id": " Kolonne 7 "},
        check=is_(status="assigned", assigned_to=" Kolonne 7 "),
        leaves=TICKET_SET | heard(1),
    ),
    act("dispatch an assigned ticket", TICKETS + "{assigned_shared}/dispatch", SENT, check=is_(status="assigned")),
    act("dispatch a ticket twice", NEW_TICKET + "/dispatch", {"technician_id": "x"}, again=200),
    act("dispatch a ticket at once", NEW_TICKET + "/dispatch", {"technician_id": "x"}, together=3),
    act("dispatch a running ticket", RUNNING + "/dispatch", SENT, 409),
    act("dispatch a resolved ticket", TICKETS + "{resolved_shared}/dispatch", SENT, 409, headers=GERMAN),
    act("dispatch a cancelled ticket", TICKETS + "{cancelled_shared}/dispatch", SENT, 409),
    act("dispatch a ticket to nobody", NEW_TICKET + "/dispatch", {"technician_id": ""}, 422, by="python"),
    act("dispatch without a technician", NEW_TICKET + "/dispatch", {}, 422, by="python"),
    act(
        "dispatch at a padded time",
        NEW_TICKET + "/dispatch",
        {"technician_id": "x", "scheduled_for": " 2026-07-01T08:30"},
        422,
        by="python",
    ),
    *refusals("dispatch", TICKETS, "ticket", "/dispatch", SENT, who="ann"),
    act("resolve a ticket", RUNNING + "/resolve", who="ann", leaves=TICKET_SET | MESSAGE | heard(2, 1)),
    act(
        "resolve a ticket twice",
        RUNNING + "/resolve",
        again=200,
        leaves=one("UPDATE", "ticket", 2) | {"INSERT oe_notifications_notification": 2} | heard(4, 2),
    ),
    act("resolve a resolved ticket", TICKETS + "{resolved_shared}/resolve", leaves=TICKET_SET | heard(1, 1)),
    act("resolve a resolved ticket at once", TICKETS + "{resolved_shared}/resolve", together=3),
    act("resolve a new ticket", NEW_TICKET + "/resolve", expect=409),
    act("resolve an assigned ticket", TICKETS + "{assigned_shared}/resolve", expect=409),
    act("resolve a cancelled ticket", TICKETS + "{cancelled_shared}/resolve", expect=409, headers=GERMAN),
    *refusals("resolve", TICKETS, "ticket", "/resolve"),
    act("close a ticket", TICKETS + "{resolved_shared}/close", who="ann", leaves=TICKET_SET | heard(1, 1)),
    act("close a ticket twice", TICKETS + "{resolved_shared}/close", again=200),
    act("close a new ticket", NEW_TICKET + "/close", expect=409),
    act("close an assigned ticket", TICKETS + "{assigned_shared}/close", expect=409),
    act("close a running ticket", RUNNING + "/close", expect=409),
    act("close a cancelled ticket", TICKETS + "{cancelled_shared}/close", expect=409, headers=GERMAN),
    *refusals("close", TICKETS, "ticket", "/close"),
    act(
        "late tickets of a contract",
        CHECK + "?contract_id={contract_shared}",
        unordered=True,
        leaves=one("UPDATE", "ticket", 2) | heard(2),
        check=is_(newly_breached=2, total_breached=2),
    ),
    act(
        "late tickets of no project",
        CHECK + "?contract_id={contract_none}",
        unordered=True,
        check=is_(newly_breached=2),
    ),
    act(
        "late tickets twice",
        CHECK + "?contract_id={contract_shared}",
        unordered=True,
        again=200,
        leaves=one("UPDATE", "ticket", 2) | heard(2),
    ),
    act(
        "late tickets at once",
        CHECK + "?contract_id={contract_shared}",
        together=3,
        statuses=(200,),
        python_repeats=True,
        leaves=one("UPDATE", "ticket", 2) | {f"INSERT {DELIVERY}": 2},
    ),
    act(
        "late tickets of an unknown contract", CHECK + "?contract_id=" + UNKNOWN, check=is_(newly_breached=0), leaves={}
    ),
    act("late tickets, foreign", CHECK + "?contract_id={contract_foreign}", expect=404, who="stranger"),
    act("late tickets without the right", CHECK + "?contract_id={contract_shared}", expect=403, who="ann"),
    act("late tickets everywhere", CHECK, by="python", who="admin"),
    act("late tickets of no id", CHECK + "?contract_id=x", expect=422, by="python"),
    # Work orders.
    new_order(
        "the least",
        {},
        leaves=one("INSERT", "work_order") | heard(1),
        check=is_(status="scheduled", items=[], currency="", billed_amount="0.00"),
    ),
    new_order(
        "all of it",
        {
            "scheduled_for": " 2026-07-01T08:30 ",
            "technician_id": " {ben} ",
            "status": "in_progress",
            "items": LINES,
            "currency": " CHF ",
            "metadata": {"a": 1},
        },
        leaves=one("INSERT", "work_order") | one("INSERT", "work_order_item", 4) | heard(1),
        check=lambda body: [line["total"] for line in body["items"]] == ["0.04", "0.00", "12.35", "2.47"],
    ),
    new_order(
        "completed",
        {"status": "completed", "items": LINES},
        leaves=one("INSERT", "work_order") | ORDER_SET | one("INSERT", "work_order_item", 4) | heard(1),
        check=is_(billed_amount="14.86"),
    ),
    new_order("completed, no lines", {"status": "completed"}, check=is_(billed_amount="0.00")),
    new_order("no project", {"ticket_id": "{ticket_none}"}),
    new_order("twice", {}, again=201, leaves=one("INSERT", "work_order", 2) | heard(2)),
    new_order("billed", {"status": "billed"}, 422),
    new_order("cancelled, German", {"status": "cancelled"}, 422, headers=GERMAN),
    new_order("an unknown ticket", {"ticket_id": UNKNOWN}, 404),
    new_order("an unknown ticket, German", {"ticket_id": UNKNOWN}, 404, headers=GERMAN),
    new_order("a foreign ticket", {"ticket_id": "{ticket_foreign}"}, 404, who="stranger"),
    new_order("a viewer", {}, 403, who="viewer"),
    new_order("a line below zero", {"items": [{"quantity": -1}]}, 422, by="python"),
    new_order("a line of no kind", {"items": [{"item_type": "x"}]}, 422, by="python"),
    new_order("a line too large", {"items": [{"total": "1e17"}]}, 422, by="python"),
    act(
        "complete a work order",
        RUNNING_ORDER + "/complete",
        DONE,
        leaves=ORDER_SET | one("INSERT", "debrief") | heard(1),
        check=lambda body: (
            (body["status"], body["billed_amount"], len(body["debrief_summary"]), body["customer_signature"])
            == ("completed", "10.15", 1000, " data ")
        ),
    ),
    act(
        "complete a work order in few words",
        RUNNING_ORDER + "/complete",
        {"debrief": {"solution": "  "}, "customer_signature": None},
        check=is_(debrief_summary="so far", customer_signature="s"),
    ),
    act(
        "complete a work order without a signature",
        RUNNING_ORDER + "/complete",
        {"debrief": {}, "customer_signature": ""},
        check=is_(customer_signature=""),
    ),
    act(
        "complete a work order twice",
        RUNNING_ORDER + "/complete",
        {"debrief": {}},
        again=200,
        leaves=one("UPDATE", "work_order", 2) | one("INSERT", "debrief", 2) | heard(2),
    ),
    act("complete a work order at once", RUNNING_ORDER + "/complete", {"debrief": {}}, together=3),
    act("complete a scheduled work order", ORDERS + "{order_shared}/complete", {"debrief": {}}, 409),
    act("complete a dispatched work order", ORDERS + "{order_assigned_shared}/complete", {"debrief": {}}, 409),
    act("complete a billed work order", ORDERS + "{order_resolved_shared}/complete", {"debrief": {}}, 409),
    act("complete a cancelled one", ORDERS + "{order_cancelled_shared}/complete", {"debrief": {}}, 409, headers=GERMAN),
    act("complete without a debrief", RUNNING_ORDER + "/complete", {}, 422, by="python"),
    act(
        "complete with half a debrief",
        RUNNING_ORDER + "/complete",
        {"debrief": {"follow_up_required": None}},
        422,
        by="python",
    ),
    *refusals("complete", ORDERS, "order", "/complete", {"debrief": {}}),
    act(
        "bill a work order",
        ORDERS + "{order_in_progress_shared}/bill",
        leaves=ORDER_SET | heard(1),
        check=is_(status="billed", billed_amount="120.55"),
    ),
    act("bill a work order twice", ORDERS + "{order_in_progress_shared}/bill", again=200),
    act("bill a work order at once", ORDERS + "{order_in_progress_shared}/bill", together=3),
    act("bill a scheduled work order", ORDERS + "{order_shared}/bill", expect=409),
    act("bill a dispatched work order", ORDERS + "{order_assigned_shared}/bill", expect=409),
    act("bill a running work order", RUNNING_ORDER + "/bill", expect=409),
    act("bill a cancelled work order", ORDERS + "{order_cancelled_shared}/bill", expect=409, headers=GERMAN),
    *refusals("bill", ORDERS, "order", "/bill", who="ann"),
    act(
        "ask for a part",
        PART % ("shared", "shared"),
        expect=202,
        who="ann",
        leaves=one("UPDATE", "work_order_item") | heard(1, 1),
        check=is_(status="queued"),
    ),
    act("ask for a part of no project", PART % ("none", "none"), expect=202),
    act("ask for a part twice", PART % ("shared", "shared"), expect=202, again=202),
    act("ask for a part at once", PART % ("shared", "shared"), expect=202, together=3),
    act("ask for a part of another order", PART % ("shared", "none"), expect=404),
    act("ask for a part of another order, German", PART % ("shared", "none"), expect=404, headers=GERMAN),
    act(
        "ask for hours",
        ORDERS + "{order_shared}/items/{hours_shared}/request-purchase",
        expect=400,
    ),
    *refusals("ask for a part", ORDERS, "order", f"/items/{UNKNOWN}/request-purchase"),
    # Recurring schedules.
    new_recurring(
        "the least",
        {},
        leaves=one("INSERT", "recurring_schedule") | heard(1),
        check=is_(project_id=None, enabled=True, next_run_at="2027-01-01T06:00:00Z"),
    ),
    new_recurring(
        "all of it",
        {
            "name": " Runde ",
            "rrule": "FREQ=WEEKLY;BYDAY=MO",
            "project_id": "{shared}",
            "contract_id": "{contract_shared}",
            "template_ticket_data": {"priority": "high"},
            "next_run_at": " 2027-01-01 06:00 ",
            "enabled": False,
            "metadata": {"a": 1},
        },
        check=is_(name="Runde", enabled=False, next_run_at="2027-01-01 06:00"),
    ),
    new_recurring(
        "the project of the contract",
        {"contract_id": "{contract_shared}"},
        check=lambda body: body["project_id"] is not None,
    ),
    new_recurring("twice", {}, again=201, leaves=one("INSERT", "recurring_schedule", 2) | heard(2)),
    new_recurring("at once", {}, together=3, statuses=(201,)),
    new_recurring("an unknown contract", {"contract_id": UNKNOWN}, 404),
    new_recurring("an unknown contract, German", {"contract_id": UNKNOWN}, 404, headers=GERMAN),
    new_recurring("a foreign contract", {"contract_id": "{contract_foreign}"}, 404, who="stranger"),
    new_recurring("a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    new_recurring("a viewer", {}, 403, who="viewer"),
    new_recurring("no first run", {"next_run_at": None}, by="python", later=timedelta(days=1)),
    new_recurring("no rule", {"rrule": "daily"}, 422, by="python"),
    new_recurring("no name", {"name": " "}, 422, by="python"),
]

LARGE = [TICKETS + "?limit=200", CONTRACTS + "?limit=200", ORDERS + "?limit=200"]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a new asset", "metadata"),
]
