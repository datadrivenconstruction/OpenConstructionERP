"""Service and maintenance: contracts on and off projects, their tickets, work orders and schedules."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from generated.service import CASES as WRITTEN
from generated.service import ROWS
from kit import Case, World, put

TABLES = [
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
        contract = await add(
            "oe_service_contract",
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
            "oe_service_asset", contract_id=contract, asset_type="lift", name=f"Lift {name}", status="active"
        )
        world.objects[f"asset_{name}"] = asset
        for i, days in enumerate((-3, 30, 31)):
            schedule = await add(
                "oe_service_schedule",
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
            )
            world.objects.setdefault(f"ticket_{name}", ticket)
            order = await add(
                "oe_service_work_order",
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
            for line in range(3 if i == 0 else 0):
                await add(
                    "oe_service_work_order_item",
                    work_order_id=order,
                    item_type="labor",
                    description=f"Line {line}",
                    quantity=Decimal("1.5"),
                    unit="h",
                    unit_rate=Decimal("0.0001"),
                    total=Decimal("0.00"),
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
BASE = {RECURRING: RECURRING + "?project_id={shared}"}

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
    Case("contracts of everything open", CONTRACTS, check=numbers("contract_number", "SC-shared", "SC-none")),
    Case(
        "contracts, administrator, nothing archived",
        CONTRACTS,
        who="admin",
        check=numbers("contract_number", "SC-shared", "SC-own", "SC-foreign", "SC-company", "SC-none"),
    ),
    Case("contracts of a project", CONTRACTS + "?project_id={shared}", check=numbers("contract_number", "SC-shared")),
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
    Case("orders of everything open", ORDERS, check=lambda body: body["total"] == 10),
    Case(
        "orders of a project",
        ORDERS + "?project_id={shared}",
        check=lambda body: sorted(len(row["items"]) for row in body["items"]) == [0, 0, 0, 0, 3],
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

LARGE = [TICKETS + "?limit=200", CONTRACTS + "?limit=200", ORDERS + "?limit=200"]
