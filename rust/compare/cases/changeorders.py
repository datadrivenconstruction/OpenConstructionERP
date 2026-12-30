"""Change orders: the register, one order with its lines and approvals, the totals, the variations to link."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World, at_once, removal_cases

TABLES = [
    "oe_variations_order",
    "oe_changeorder_approval",
    "oe_changeorders_item",
    "oe_changeorders_order",
]
ROOT = "/api/v1/changeorders"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "c0de0000-0000-4000-8000-00000000000{}"
FULL, BARE, FOREIGN, OUTSIDE, REJECTED, ODD, ARCHIVED = (ID.format(i) for i in range(7))
UNKNOWN = ID.format(9)

BASE = {ROOT + "/{order_id}": f"{ROOT}/{FULL}"}

_MANY = """
    INSERT INTO oe_changeorders_order (id, created_at, updated_at, project_id, code, title, description,
                                       reason_category, status, cost_impact, schedule_impact_days, currency)
    SELECT gen_random_uuid()::text, $1::timestamptz - i / 2 * interval '1 minute', $1, $2,
           'CO-' || lpad(i::text, 5, '0'),
           'order ' || i, '', CASE WHEN i % 3 = 0 THEN 'design_error' ELSE 'client_request' END,
           CASE i % 4 WHEN 0 THEN 'draft' WHEN 1 THEN 'submitted' ELSE 'approved' END, i / 7.0, i % 5,
           CASE WHEN i % 2 = 0 THEN 'EUR' ELSE '' END
      FROM generate_series(1, $3::int) AS i"""
_LINES = """
    INSERT INTO oe_changeorders_item (id, created_at, updated_at, change_order_id, description, change_type,
                                      original_quantity, new_quantity, original_rate, new_rate, cost_delta, unit,
                                      sort_order)
    SELECT gen_random_uuid()::text, $1, $1, o.id, 'line ' || n, 'modified', 0, n / 3.0, 0, 1, n, 'm3', n
      FROM oe_changeorders_order o, generate_series(1, 3) AS n WHERE o.project_id = $2"""


async def order(world: World, project: str, code: str, **values: Any) -> str:
    row = {
        "project_id": world.projects[project],
        "code": code,
        "title": code,
        "description": "",
        "reason_category": "client_request",
        "status": "draft",
        "cost_impact": 0,
        "schedule_impact_days": 0,
        "currency": "",
        "created_at": START + timedelta(days=1),
        "updated_at": START,
        **values,
    }
    return await world.add("oe_changeorders_order", **row)


async def variation(world: World, code: str, status: str, linked: str | None, project: str = "shared") -> str:
    return await world.add(
        "oe_variations_order",
        # Old, because the cases of variations check which row comes newest.
        created_at=datetime(2001, 1, 1, tzinfo=UTC),
        project_id=world.projects[project],
        code=code,
        title=f"Nachtrag {code}",
        final_cost_impact=1,
        final_schedule_days=0,
        currency="EUR",
        status=status,
        reference_change_order_id=linked,
    )


async def money(world: World, project: str, currency: str, rates: Any) -> None:
    await world.db.execute(
        "UPDATE oe_projects_project SET currency = $2, fx_rates = $3 WHERE id = $1",
        world.projects[project],
        currency,
        json.dumps(rates),
    )


async def add_odd(world: World) -> None:
    """Values only Python can answer, in a project no other case counts on."""
    approval = json.dumps({"external_approval": {"approved_on": "2026-02-29"}})
    await order(world, "company", "ODD", id=ODD, status="approved", currency="USD", cost_impact=5, metadata=approval)
    await money(world, "company", "EUR", [{"code": "USD", "rate": "1e-1"}])


async def seed(world: World) -> None:
    many = min(world.scale, 5000)
    await world.db.execute(_MANY, START, world.projects["shared"], many)
    await world.db.execute(_LINES, START, world.projects["shared"])
    await money(world, "shared", "EUR", [{"code": "usd ", "rate": "0.925"}, {"code": "CHF", "rate": 1.05}])
    await money(world, "own", "", [])
    people = world.people
    await order(
        world,
        "shared",
        "A-1",
        id=FULL,
        title='Dämmung "Süd"\n',
        description="\u2013",
        reason_category="",
        variation_type="addition",
        status="approved",
        submitted_by=people["ann"],
        approved_by=people["ben"],
        rejected_by=UNKNOWN,
        submitted_at="2026-05-01T10:00:00+00:00",
        approved_at="2026-05-02",
        cost_impact=Decimal("1234.565"),
        schedule_impact_days=-3,
        time_impact_days=0,
        currency="USD",
        metadata=json.dumps({"z": 1, "a": {"n": 0.1}}),
        linked_po_ids='["p1", "p2"]',
        linked_rfi_ids=None,
        commitment_allocations=json.dumps([{"id": "s", "kind": "subcontract", "amount": "12.50", "x": 1}]),
        current_approval_step=2,
        ball_in_court=people["ann"],
        response_due_date="2026-06-01",
    )
    await order(world, "shared", "A-2", id=BARE, linked_po_ids=None, commitment_allocations=None)
    approval = {
        "approved_on": "2026-04-30",
        "effective_on": "2026-05-01",
        "reference": "Protokoll 7",
        "party": "Bauherr",
        "documents": [{"id": "d1", "name": "Protokoll.pdf"}],
        "no_evidence_reason": "",
        "recorded_by": people["ben"],
        "recorded_at": "2026-05-03T08:09:10+00:00",
        "confirmed_closed_periods": [],
    }
    metadata = json.dumps({"external_approval": approval})
    await order(
        world, "shared", "A-3", id=OUTSIDE, status="approved", currency="chf", cost_impact=100, metadata=metadata
    )
    # Not approved, so the note of an approval is not shown.
    await order(world, "shared", "A-4", id=REJECTED, status="rejected", currency="GBP", metadata=metadata)
    for currency, amount in (("JPY", "1000"), ("GBP", "-0.005"), ("JPY", "0.5")):
        await order(
            world, "shared", f"A-{currency}-{amount}", status="approved", currency=currency, cost_impact=Decimal(amount)
        )
    await order(world, "own", "B-1", status="approved", currency="EUR", cost_impact=7, schedule_impact_days=4)
    await order(world, "own", "B-2", status="approved", cost_impact=8)
    await order(world, "foreign", "A-1", id=FOREIGN)
    await order(world, "archived", "A-1", id=ARCHIVED)

    for at in (3, 1, 2):
        await world.add(
            "oe_changeorders_item",
            change_order_id=FULL,
            description=f"line {at}",
            change_type="added",
            original_quantity=0,
            new_quantity=Decimal("0.000001") * at,
            original_rate=Decimal("12.3456785"),
            new_rate=Decimal("-5"),
            cost_delta=Decimal("0.125") * at,
            unit="m²",
            sort_order=at,
            cost_line_id=UNKNOWN if at == 1 else None,
            cost_line_source="boq" if at == 1 else None,
            metadata='{"b": 1, "a": 2.50}',
        )
        await world.add(
            "oe_changeorder_approval",
            change_order_id=FULL,
            step_order=at,
            approver_user_id=people["ben"] if at == 1 else None,
            decision="approved" if at == 1 else "pending",
            decided_at=START + timedelta(microseconds=10) if at == 1 else None,
            comments="gut" if at == 1 else None,
        )

    for at in range(120):
        await variation(world, f"V-{at:03}", "issued", None)
    for at, (status, linked) in enumerate(
        (("agreed", FULL), ("issued", REJECTED), ("issued", UNKNOWN), ("voided", None), ("cancelled", FULL))
    ):
        await variation(world, f"A-{at}", status, linked)
    await variation(world, "F-1", "issued", FOREIGN, "foreign")
    for table in TABLES:
        await world.db.execute(f"ANALYZE {table}")
    world.objects |= {"order_id_shared": BARE, "order_id_foreign": FOREIGN, "order_id_archived": ARCHIVED}
    for place in ("own", "company"):
        world.objects[f"order_id_{place}"] = await order(world, place, "W-1")


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


LIST = ROOT + "/?project_id="
TOTALS = ROOT + "/summary/?project_id="
VARIATIONS = ROOT + "/standalone-preflight?project_id="
EMPTY = [
    Case("no orders", LIST + "{shared}", check=size(0)),
    Case("nothing to add up", TOTALS + "{shared}", check=lambda body: body["total_cost_impact"] == "0.00"),
    Case("no variations", VARIATIONS + "{shared}", check=lambda body: body["limit"] == 50 and body["items"] == []),
]
CASES = [
    Case("the register", LIST + "{shared}", check=size(50)),
    Case("the register, German", LIST + "{shared}", headers={"Accept-Language": "de"}),
    Case("the largest page", LIST + "{shared}&limit=100", check=size(100)),
    Case("a page", LIST + "{shared}&limit=6&offset=9", check=size(6)),
    Case("a page after the end", LIST + "{shared}&offset=1000000", check=size(0)),
    Case("by status", LIST + "{shared}&status=rejected", check=size(1)),
    Case("by an empty status", LIST + "{shared}&status="),
    Case("by an unknown status", LIST + "{shared}&status=none", check=size(0)),
    *(
        Case(f"the register with {query}", f"{LIST}{{shared}}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=101", "offset=-1", "limit=x")
    ),
    Case("a bad page of a foreign project", LIST + "{foreign}&limit=0", who="stranger", expect=422, by="python"),
    Case("orders of every project", ROOT + "/", by="python"),
    Case(
        "a full order", f"{ROOT}/{FULL}", check=lambda body: [line["sort_order"] for line in body["items"]] == [1, 2, 3]
    ),
    Case("a bare order", f"{ROOT}/{BARE}", check=lambda body: body["linked_po_ids"] == [] and body["items"] == []),
    Case(
        "approved outside",
        f"{ROOT}/{OUTSIDE}",
        check=lambda body: body["external_approval"]["recorded_at"] == "2026-05-03T08:09:10Z",
    ),
    Case("rejected", f"{ROOT}/{REJECTED}", check=lambda body: body["external_approval"] is None),
    Case("unknown order", f"{ROOT}/{UNKNOWN}", expect=404),
    Case("foreign order", f"{ROOT}/{FOREIGN}", who="stranger", expect=404),
    Case("foreign order, viewer", f"{ROOT}/{FOREIGN}", who="viewer", expect=404),
    Case("foreign order, administrator", f"{ROOT}/{FOREIGN}", who="admin"),
    Case("order of an archived project", f"{ROOT}/{ARCHIVED}", who="lead"),
    Case("order id that is none", f"{ROOT}/nothing", expect=400, by="python"),
    Case("order id in capitals", f"{ROOT}/{FULL.upper()}", by="python"),
    Case("approvals", f"{ROOT}/{FULL}/approvals", check=size(3)),
    Case("no approvals", f"{ROOT}/{BARE}/approvals", check=size(0)),
    Case("approvals of an unknown order", f"{ROOT}/{UNKNOWN}/approvals", expect=404),
    Case("approvals of a foreign order", f"{ROOT}/{FOREIGN}/approvals", who="stranger", expect=404),
    Case(
        "totals",
        TOTALS + "{shared}",
        check=lambda body: body["unconverted_by_currency"] == {"GBP": "-0.01", "JPY": "1000.50"},
    ),
    Case(
        "totals without a currency",
        TOTALS + "{own}",
        who="lead",
        check=lambda body: body["total_cost_impact"] == "8.00" and body["unconverted_by_currency"] == {"EUR": "7.00"},
    ),
    Case(
        "variations",
        VARIATIONS + "{shared}",
        check=lambda body: (
            body["total"] == 100 and [row["can_link"] for row in body["items"][:4]] == [False, True, True, True]
        ),
    ),
    Case("an order with odd values", f"{ROOT}/{ODD}", who="lead", expect=0, by="python", before=add_odd),
    Case("a register with odd values", LIST + "{company}", who="lead", expect=0, by="python"),
    Case("totals with an odd rate", TOTALS + "{company}", who="lead", expect=0, by="python"),
]


ONE = ROOT + "/{}"
RECORDS = {"DELETE " + ROOT + "/{order_id}": True}
BASE["DELETE " + ROOT + "/{order_id}"] = ONE.format(BARE)
CASES += removal_cases(ONE, BARE, FOREIGN)
CASES.append(at_once(ONE, BARE))
CASES += [
    Case("removal of an approved order", ONE.format(FULL), method="DELETE", who="manager", expect=400, leaves={}),
    Case(
        "removal of a rejected order, German",
        ONE.format(REJECTED),
        method="DELETE",
        who="manager",
        expect=400,
        headers={"Accept-Language": "de"},
        leaves={},
    ),
]
