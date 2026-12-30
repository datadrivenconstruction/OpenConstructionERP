"""Framework agreements: the list of a project, orders, adjustments, the breakdown and extras."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_finance_invoice",
    "oe_contracts_progress_claim",
    "oe_contracts_contract_line",
    "oe_variations_request",
    "oe_framework_adjustment",
    "oe_framework_rate_item",
    "oe_contracts_contract",
]
API = "/api/v1/framework-agreements/"
ID = "7c2e0000-0000-4000-8015-{:012d}"
UNKNOWN = ID.format(999)
FULL, DRAFT, SIGNED, CLOSED, OPEN, THEIRS = (ID.format(i) for i in range(1, 7))
FIRST, SECOND, THIRD, DROPPED = (ID.format(i) for i in range(11, 15))
ITEM, UNUSED = ID.format(21), ID.format(22)
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


async def own_project(world: World) -> None:
    """A project of these cases, open to the same people as "shared"."""
    ident = str(uuid.uuid5(uuid.NAMESPACE_URL, "framework_case"))
    await world.db.execute(
        "INSERT INTO oe_projects_project SELECT (json_populate_record(p, json_build_object('id', $1::text, "
        "'name', 'framework_case'))).* FROM oe_projects_project p WHERE p.id = $2",
        ident,
        world.projects["shared"],
    )
    world.projects["framework_case"] = ident
    team = await world.add("oe_teams_team", project_id=ident, name="compare", metadata="{}")
    for who, user in world.people.items():
        if who not in ("lead", "clerk", "stranger"):
            await world.add("oe_teams_membership", team_id=team, user_id=user, role="member")


async def seed(world: World) -> None:
    await own_project(world)

    async def add(table: str, ident: str, at: int, **values: Any) -> None:
        moment = START + timedelta(minutes=at, microseconds=at * 7)
        await world.add(table, id=ident, created_at=moment, updated_at=START, **values)

    async def contract(ident: str, at: int, code: str, project: str, value: str, terms: dict, **more: Any) -> None:
        row = {
            "code": code,
            "title": f"{code} title Δ",
            "contract_type": "framework",
            "counterparty_type": "client",
            "project_id": world.projects[project],
            "start_date": "2026-01-01",
            "end_date": "2027-12-31",
            "total_value": Decimal(value),
            "currency": "EUR",
            "retention_percent": Decimal("5"),
            "retention_release_event": "substantial_completion",
            "status": "active",
            "terms": json.dumps(terms),
            "metadata": "{}",
        }
        await add("oe_contracts_contract", ident, at, **{**row, **more})

    capped = {"client_name": "Client", "cap_value": "10000", "min_value": "500.50", "threshold_pct": "75"}
    await contract(FULL, 1, "FA-1", "framework_case", "0", capped)
    await contract(DRAFT, 2, "FA-2", "framework_case", "0", {}, status="draft", start_date=None, end_date=None)
    await contract(SIGNED, 3, "FA-3", "framework_case", "0", {"cap_value": 100}, status="draft", signed_at="2026-02-02")
    await contract(
        CLOSED, 4, "FA-4", "framework_case", "0", {"cap_basis": "certified", "cap_value": "50"}, status="completed"
    )
    await contract(
        OPEN, 5, "FA-5", "framework_case", "0", {"cap_value": "0"}, end_date="2026-02-01", start_date="2025-01-01"
    )
    await contract(THEIRS, 6, "FA-6", "foreign", "0", {})

    call_off = {"contract_type": "call_off", "parent_contract_id": FULL}
    await contract(
        FIRST,
        11,
        "FA-1-001",
        "framework_case",
        "2500.25",
        {"order_status": "issued", "order_no": "N-1", "site_label": "north", "tags": ["a", "b"]},
        start_date="2026-03-05",
        **call_off,
    )
    await contract(
        SECOND,
        12,
        "FA-1-002",
        "framework_case",
        "4000",
        {"order_status": "in_progress", "site_label": "south", "ordered_at": "2026-04-01"},
        start_date="2026-04-02",
        status="completed",
        **call_off,
    )
    await contract(THIRD, 13, "FA-1-003", "framework_case", "0", {}, status="draft", start_date=None, **call_off)
    await contract(
        DROPPED,
        14,
        "FA-2-001",
        "framework_case",
        "75",
        {},
        status="terminated",
        **{**call_off, "parent_contract_id": OPEN},
    )

    await add(
        "oe_framework_rate_item",
        ITEM,
        1,
        agreement_id=FULL,
        code="R1",
        description="excavation",
        unit="m3",
        base_rate=Decimal("12.5"),
        max_qty=Decimal("1000"),
    )

    async def line(n: int, order: str, qty: str, rate: str, measured: str | None = None, **more: Any) -> None:
        row = {
            "contract_id": order,
            "code": f"L{n}",
            "description": "line",
            "line_type": "work",
            "quantity": Decimal(qty),
            "unit_rate": Decimal(rate),
            "total_value": Decimal(qty) * Decimal(rate),
            "order_index": n,
            "origin": "framework_item",
            "source_key": f"framework_item:{ITEM}@{UNKNOWN}",
            "metadata": json.dumps({} if measured is None else {"measured_qty": measured}),
        }
        await add("oe_contracts_contract_line", ID.format(100 + n), n, **{**row, **more})

    await line(1, FIRST, "100", "12.5", "120")
    await line(2, FIRST, "3", "33.3333", origin="variation", source_key=None)
    await line(3, SECOND, "200", "12.5")
    await line(4, SECOND, "1.5", "10", source_key=f"framework_item:{UNUSED}@x", code="GONE")

    async def claim(n: int, order: str, gross: str, status: str) -> str:
        await add(
            "oe_contracts_progress_claim",
            ID.format(200 + n),
            n,
            contract_id=order,
            claim_number=f"C{n}",
            gross_amount=Decimal(gross),
            retention_amount=Decimal("0"),
            prior_claims_total=Decimal("0"),
            net_due=Decimal(gross),
            status=status,
            currency="EUR",
            metadata="{}",
        )
        return ID.format(200 + n)

    certified = await claim(1, SECOND, "1000.125", "certified")
    await claim(2, SECOND, "200", "rejected")
    await add(
        "oe_finance_invoice",
        ID.format(301),
        1,
        project_id=world.projects["framework_case"],
        invoice_direction="receivable",
        invoice_number="FA-INV-1",
        invoice_date="2026-05-01",
        currency_code="EUR",
        amount_subtotal=Decimal("900"),
        tax_amount=Decimal("0"),
        retention_amount=Decimal("0"),
        amount_total=Decimal("900"),
        status="approved",
        source_claim_id=certified,
        metadata="{}",
    )
    for n, code, label, value, items, group in (
        (1, "B", "night", "1.25", "[]", None),
        (2, "A", "far away", "0.5", f'["{ITEM}"]', "g1"),
    ):
        await add(
            "oe_framework_adjustment",
            ID.format(400 + n),
            n,
            agreement_id=FULL,
            code=code,
            label=label,
            kind="multiplier",
            value=Decimal(value),
            scope="items",
            scope_items=items,
            scope_group=group,
            condition="",
        )
    for n, agreed, estimated, order in ((1, None, "12.34", FIRST), (2, "0", "99", FIRST), (3, "7", "8", SECOND)):
        await add(
            "oe_variations_request",
            ID.format(500 + n),
            n,
            project_id=world.projects["framework_case"],
            code=f"VR-{n}",
            title="extra",
            description="",
            classification="scope_change",
            urgency="med",
            estimated_cost_impact=Decimal(estimated),
            agreed_cost_impact=None if agreed is None else Decimal(agreed),
            estimated_schedule_days=0,
            currency="EUR",
            status="draft",
            decision_notes="",
            metadata=json.dumps({"contract_id": order}),
        )


LIST = API + "?project_id={framework_case}"


def of(agreement: str, tail: str) -> str:
    return f"{API}{agreement}/{tail}"


CASES = [
    Case("agreements", LIST),
    Case("agreements viewer", LIST, who="viewer"),
    Case("agreements stranger", LIST, who="stranger", expect=404),
    Case("agreements field worker", LIST, who="field_worker", expect=403),
    Case("orders", of(FULL, "orders")),
    Case("orders of another", of(OPEN, "orders")),
    Case("orders none", of(DRAFT, "orders")),
    Case("orders stranger", of(FULL, "orders"), who="stranger", expect=404),
    Case("orders unknown", of(UNKNOWN, "orders"), expect=404),
    Case("orders of an order", of(FIRST, "orders"), expect=404),
    Case("adjustments", of(FULL, "adjustments")),
    Case("adjustments none", of(DRAFT, "adjustments")),
    Case("adjustments stranger", of(FULL, "adjustments"), who="stranger", expect=404),
    Case("breakdown by site", of(FULL, "breakdown")),
    Case("breakdown by item", of(FULL, "breakdown?by=item")),
    Case("breakdown by month", of(FULL, "breakdown?by=month")),
    Case("breakdown none", of(DRAFT, "breakdown?by=month")),
    Case("breakdown bad", of(FULL, "breakdown?by=week"), expect=422, by="python"),
    Case("breakdown stranger", of(FULL, "breakdown"), who="stranger", expect=404),
    Case("extras", f"{API}orders/{FIRST}/extras"),
    Case("extras of another order", f"{API}orders/{SECOND}/extras"),
    Case("extras none", f"{API}orders/{THIRD}/extras"),
    Case("extras stranger", f"{API}orders/{FIRST}/extras", who="stranger", expect=404),
    Case("extras of an agreement", f"{API}orders/{FULL}/extras", expect=404),
    Case("extras unknown", f"{API}orders/{UNKNOWN}/extras", expect=404),
]
EMPTY = [Case("no agreements", API + "?project_id={shared}", check=lambda body: body["total"] == 0)]
LARGE = [LIST]
