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
#: Orders to change, with their lines.
OPEN_ID = "c0de0000-0000-4000-8001-00000000000{}"
DRAFT, UNEVEN, YEN, SPLIT, MIRROR, SUBMITTED, FAR = (OPEN_ID.format(i) for i in range(7))
LINE_ID = "c0de0000-0000-4000-8002-0000000000{}{}"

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


async def add_open(world: World) -> None:
    commitment = {"kind": "purchase_order", "id": UNKNOWN, "amount": "90.00"}
    for id, code, values, lines in (
        (DRAFT, "O-0", {"cost_impact": 150}, [("0", "0", "10", "20", "200"), ("5", "10", "0", "10", "-50")]),
        (UNEVEN, "O-1", {"cost_impact": 999}, [("0", "0", "1", "10", "10")]),
        (YEN, "O-2", {"cost_impact": 100, "currency": "JPY"}, [("0", "0", "3", "33.4", "100")]),
        (SPLIT, "O-3", {"cost_impact": 100, "commitment_allocations": json.dumps([commitment])}, []),
        (
            MIRROR,
            "O-4",
            {"cost_impact": 1, "metadata": json.dumps({"variation_order_id": UNKNOWN})},
            [("0", "0", "1", "1", "1")],
        ),
        (SUBMITTED, "O-5", {"status": "submitted", "cost_impact": 1}, [("0", "0", "1", "1", "1")]),
        (FAR, "O-6", {"schedule_impact_days": 4000}, []),
    ):
        await order(world, "mine", code, **{"id": id, "currency": "EUR", **values})
        for at, (was, rate, now, new_rate, delta) in enumerate(lines):
            await world.add(
                "oe_changeorders_item",
                id=LINE_ID.format(id[-1], at),
                change_order_id=id,
                description=f"line {at}",
                change_type="modified",
                original_quantity=Decimal(was),
                original_rate=Decimal(rate),
                new_quantity=Decimal(now),
                new_rate=Decimal(new_rate),
                cost_delta=Decimal(delta),
                unit="m3",
                sort_order=at,
            )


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
    await add_open(world)
    await add_waiting(world)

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


#: Orders to move on.
WAITING, STARTED, OWN_WAITING, OVER = (f"c0de0000-0000-4000-8003-00000000000{i}" for i in range(4))


async def add_waiting(world: World) -> None:
    ben = world.people["ben"]
    for id, code, status, by in (
        (WAITING, "W-0", "submitted", ben),
        (STARTED, "W-1", "submitted", ben),
        (OWN_WAITING, "W-2", "submitted", world.people["manager"]),
        (OVER, "W-3", "draft", None),
    ):
        far = {"schedule_impact_days": 4000} if id == OVER else {}
        await order(world, "shared", code, id=id, status=status, submitted_by=by, currency="EUR", **far)
    await world.add(
        "oe_changeorder_approval",
        change_order_id=STARTED,
        step_order=1,
        approver_user_id=world.people["ann"],
        decision="pending",
    )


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
    Case("totals with an odd rate", TOTALS + "{company}", who="lead", expect=0, by="python", unordered=True),
]


ONE = ROOT + "/{}"
RECORDS = {"DELETE " + ROOT + "/{order_id}": True, "PATCH " + ROOT + "/{order_id}": True}
BASE["PATCH " + ROOT + "/{order_id}"] = ONE.format(BARE)
BODY = {
    "PATCH " + ROOT + "/{order_id}": {"title": "Changed"},
    "PATCH " + ROOT + "/{order_id}/items/{item_id}": {"description": "Changed"},
}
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

GERMAN = {"Accept-Language": "de"}
ORDER, ITEM = "oe_changeorders_order", "oe_changeorders_item"


def change(name: str, id: str, body: Any, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", {"UPDATE " + ORDER: 1} if expect == 200 else {})
    return Case(f"change an order: {name}", ONE.format(id), method="PATCH", body=body, expect=expect, **how)


def reprice(name: str, order: str, at: int, body: Any, expect: int = 200, total: bool = True, **how: Any) -> Case:
    path = how.pop("path", f"{ONE.format(order)}/items/{LINE_ID.format(order[-1], at)}")
    leaves = {"UPDATE " + ITEM: 1} | ({"UPDATE " + ORDER: 1} if total else {})
    how.setdefault("leaves", leaves if expect == 200 else {})
    return Case(f"change a line: {name}", path, method="PATCH", body=body, expect=expect, **how)


def drop(name: str, order: str, at: int, expect: int = 204, **how: Any) -> Case:
    path = how.pop("path", f"{ONE.format(order)}/items/{LINE_ID.format(order[-1], at)}")
    how.setdefault("leaves", {"DELETE " + ITEM: 1, "UPDATE " + ORDER: 1} if expect == 204 else {})
    return Case(f"remove a line: {name}", path, method="DELETE", expect=expect, **how)


CASES += [
    change(
        "every field",
        DRAFT,
        {
            "title": " Dämmung ",
            "description": "a\nb",
            "reason_category": "regulatory",
            "variation_type": "claim",
            "schedule_impact_days": 12,
            "currency": "EUR",
            "cost_impact": " 150.005 ",
            "response_due_date": "2026-07-01",
        },
        check=lambda b: (b["title"], b["cost_impact"], b["variation_type"]) == ("Dämmung", "150.01", "claim"),
    ),
    change("what may be empty", DRAFT, {"variation_type": None, "response_due_date": None, "description": ""}),
    change("the same again", DRAFT, {"title": "O-0"}),
    change("nothing", DRAFT, {}, leaves={}),
    change("an unknown field", DRAFT, {"code": "X"}, leaves={}),
    change("another amount than the lines", DRAFT, {"cost_impact": "1234567.89"}, 422),
    change("another amount than the lines, German", DRAFT, {"cost_impact": "-1234567.89"}, 422, headers=GERMAN),
    change("an amount without a currency", BARE, {"cost_impact": "5"}, 422, who="manager"),
    change("the currency goes", DRAFT, {"currency": " "}, 422, headers=GERMAN),
    change("another currency", DRAFT, {"currency": "jpy"}),
    change("too many days", DRAFT, {"schedule_impact_days": 3651}, 422),
    change("too many days of old", FAR, {"title": "Far"}),
    change("an amount that never was the sum", UNEVEN, {"title": "Uneven"}),
    change("a split that never added up", SPLIT, {"title": "Split"}, 422),
    change("a split that never added up, German", SPLIT, {"title": "Split"}, 422, headers=GERMAN),
    change("a split adds up", SPLIT, {"cost_impact": "90"}),
    change("a mirrored one", MIRROR, {"title": "Mirror", "currency": "CHF"}),
    change("the amount of a mirrored one", MIRROR, {"cost_impact": "5"}, 409, by="python"),
    change("a submitted one", SUBMITTED, {"title": "x"}, 400),
    change("a submitted one, German", SUBMITTED, {}, 400, headers=GERMAN),
    change("its status", DRAFT, {"status": "approved"}, 422, by="python"),
    change("notes of a program", DRAFT, {"metadata": {"a": 1}}, by="python"),
    change("whose turn it is", DRAFT, {"ball_in_court": "ann"}, by="python", leaves=None),
    change("an amount that is a number", DRAFT, {"cost_impact": 150}, 422, by="python"),
    change("an amount that is none", DRAFT, {"cost_impact": "NaN"}, 422, by="python"),
    change("no title", DRAFT, {"title": "  "}, 422, by="python"),
    change("a reason that is none", DRAFT, {"reason_category": "other"}, 422, by="python"),
    change("unknown", UNKNOWN, {"title": "x"}, 404),
    change("of another project", FOREIGN, {"title": "x"}, 404, who="stranger"),
    change("a role without the permission", DRAFT, {"title": "x"}, 403, who="viewer"),
    change("sent again", DRAFT, {"title": "x"}, again=200, leaves={"UPDATE " + ORDER: 2}),
    change("at once", DRAFT, {"title": "x"}, together=4, leaves={"UPDATE " + ORDER: 1}),
    reprice(
        "every field",
        DRAFT,
        0,
        {
            "description": " Riss ",
            "change_type": "added",
            "original_quantity": "1",
            "new_quantity": 12.5,
            "original_rate": "2.345",
            "new_rate": "20.0000005",
            "unit": " m² ",
            "sort_order": 7,
        },
        check=lambda b: (b["cost_delta"], b["unit"], b["new_rate"]) == ("247.66", "m²", "20.000001"),
    ),
    reprice("the words only", DRAFT, 1, {"description": "Neu"}, total=False),
    reprice("nothing", DRAFT, 1, {}, leaves={}),
    reprice("the quantity it has", DRAFT, 0, {"new_quantity": "10.0"}, total=False),
    reprice("an amount that never was the sum", UNEVEN, 0, {"unit": "m"}),
    reprice("in yen", YEN, 0, {"new_rate": "33.5"}, check=lambda b: b["cost_delta"] == "101.00"),
    reprice("a rate beyond any", DRAFT, 0, {"new_rate": "1000000000000.5"}, 422),
    reprice("a rate beyond any, German", DRAFT, 1, {"original_rate": 2e12}, 422, headers=GERMAN),
    reprice("below zero", DRAFT, 0, {"new_rate": "-1"}, 422, by="python"),
    reprice("a type that is none", DRAFT, 0, {"change_type": "moved"}, 422, by="python"),
    reprice("no account", DRAFT, 0, {"cost_line_id": None}, by="python", leaves=None),
    reprice("a mirrored one", MIRROR, 0, {"unit": "m"}, 409, by="python"),
    reprice("a submitted one", SUBMITTED, 0, {"unit": "m"}, 400),
    reprice("a line of another order", DRAFT, 0, {"unit": "m"}, 404, path=f"{ONE.format(DRAFT)}/items/{UNKNOWN}"),
    reprice("an unknown order", UNKNOWN, 0, {"unit": "m"}, 404, headers=GERMAN),
    reprice("from outside", FOREIGN, 0, {"unit": "m"}, 404, who="stranger"),
    reprice("a role without the permission", DRAFT, 0, {"unit": "m"}, 403, who="viewer"),
    reprice("sent again", DRAFT, 0, {"new_rate": "21"}, again=200, leaves={"UPDATE " + ITEM: 2, "UPDATE " + ORDER: 1}),
    drop("one of two", DRAFT, 0),
    drop("the last", YEN, 0),
    drop("a mirrored one", MIRROR, 0, 409, by="python"),
    drop("a submitted one", SUBMITTED, 0, 400),
    drop("an unknown line", DRAFT, 0, 404, path=f"{ONE.format(DRAFT)}/items/{UNKNOWN}"),
    drop("an unknown order", UNKNOWN, 0, 404),
    drop("from outside", FOREIGN, 0, 404, who="stranger"),
    drop("a role without the permission", DRAFT, 0, 403, who="viewer"),
    drop("twice", DRAFT, 1, again=404),
]


def step(name: str, way: str, id: str, expect: int = 200, **how: Any) -> Case:
    """One order moves on. Who hears of it depends on the project, so the rows are compared and not counted."""
    how.setdefault("leaves", None if expect < 300 else {})
    how.setdefault("who", "manager")
    return Case(f"{way}: {name}", f"{ONE.format(id)}/{way}", method="POST", expect=expect, **how)


def chain(name: str, id: str, approvers: Any, expect: int = 201, **how: Any) -> Case:
    return step(name, "approval-chain", id, expect, body={"approver_user_ids": approvers}, **how)


CASES += [
    step("a draft", "submit/", DRAFT, who="ann", check=lambda b: b["status"] == "submitted" and b["submitted_by_name"]),
    step("a bare one", "submit/", BARE),
    step("a submitted one", "submit/", SUBMITTED, 400, who="ann", headers=GERMAN),
    step("one that never added up", "submit/", UNEVEN, 422, who="ann"),
    step("a split that does not add up, German", "submit/", SPLIT, 422, who="ann", headers=GERMAN),
    step("too many days", "submit/", OVER, 422),
    step("a mirrored one", "submit/", MIRROR, 0, who="ann", by="python", leaves=None),
    step("an unknown one", "submit/", UNKNOWN, 404),
    step("from outside", "submit/", FOREIGN, 404, who="stranger"),
    step("a role without the permission", "submit/", DRAFT, 403, who="viewer"),
    step("sent again", "submit/", DRAFT, again=400, who="ann"),
    step("a waiting one", "reject/", WAITING, check=lambda b: b["status"] == "rejected" and b["rejected_by_name"]),
    step("one with a chain", "reject/", STARTED, 409, headers=GERMAN),
    step("one's own", "reject/", OWN_WAITING, 403),
    step("a draft", "reject/", BARE, 400),
    step("an unknown one", "reject/", UNKNOWN, 404),
    step("from outside", "reject/", FOREIGN, 0, who="stranger", leaves={}),
    step("a role without the permission", "reject/", WAITING, 403, who="viewer"),
    step("sent again", "reject/", WAITING, again=400),
    chain("two approvers", WAITING, ["{ann}", "{manager}"], check=lambda b: [s["step_order"] for s in b] == [1, 2]),
    chain("one approver twice", WAITING, ["{ann}", "{ann}"]),
    chain("the submitter among them", WAITING, ["{ann}", "{ben}"], 403),
    chain("one that has a chain", STARTED, ["{ann}"], 409),
    chain("a draft", BARE, ["{ann}"], 400),
    chain("nobody", WAITING, [], 422, by="python"),
    chain("no list", WAITING, None, 422, by="python"),
    chain("a person who is none", WAITING, [UNKNOWN], 0, by="python", leaves={}),
    chain("an unknown order", UNKNOWN, ["{ann}"], 404),
    chain("a role without the permission", WAITING, ["{ann}"], 403, who="viewer"),
]
for way in ("submit/", "reject/", "approval-chain"):
    BASE["POST " + ROOT + "/{order_id}/" + way] = f"{ONE.format(WAITING)}/{way}"
BASE["POST " + ROOT + "/{order_id}/submit/"] = f"{ONE.format(BARE)}/submit/"
BODY["POST " + ROOT + "/{order_id}/approval-chain"] = {"approver_user_ids": ["{ann}"]}
# What an order would do, and a copy of it kept with the order. In a project of its own with a budget and bills.
APART = "c0de0000-0000-4000-8000-000000000100"
#: A project of the lead which no other case file gives a variation.
CALM = "c0de0000-0000-4000-8000-000000000101"
LATER = "c0de0000-0000-4000-8000-0000000001{:02}"
OPEN, FOREIGN_MONEY, UNRATED, DONE = (LATER.format(at) for at in range(1, 5))
SIMULATE, PUBLISH = ROOT + "/{order_id}/simulate-impact/", ROOT + "/{order_id}/publish-scenario/"
RECORDS |= {f"POST {SIMULATE}": True, f"POST {PUBLISH}": True}
BASE |= {f"POST {SIMULATE}": ONE.format(BARE) + "/simulate-impact/"}
BASE |= {f"POST {PUBLISH}": ONE.format(BARE) + "/publish-scenario/"}
BODY |= {f"POST {SIMULATE}": {}, f"POST {PUBLISH}": {}}


async def arrive(world: World) -> None:
    await world.project_apart(CALM)
    await world.db.execute("UPDATE oe_projects_project SET owner_id = $2 WHERE id = $1", CALM, world.people["lead"])
    await world.project_apart(APART)
    world.objects.pop("shared")
    world.objects["calm"] = CALM
    rates = json.dumps([{"code": "usd ", "rate": "0.925"}, {"code": "CHF", "rate": 1.05}, 5])
    await world.db.execute(
        "UPDATE oe_projects_project SET currency = 'EUR', planned_end_date = '2026-12-31', fx_rates = $2 WHERE id = $1",
        APART,
        rates,
    )
    for at, (currency, revised, committed, actual) in enumerate(
        (("EUR", "100000", "40000", "50000"), ("USD", "1000.55", "0", "10"), ("JPY", "700", "0", "0"))
    ):
        await world.fill(
            "oe_finance_budget",
            project_id=APART,
            category=f"c{at}",
            currency_code=currency,
            original_budget=Decimal(90000),
            revised_budget=Decimal(revised),
            committed=Decimal(committed),
            actual=Decimal(actual),
            metadata="{}",
        )
    bill = await world.fill("oe_boq_boq", project_id=APART, name="Nachträge", is_locked=False)
    section = LATER.format(20)
    base = {"boq_id": bill, "unit": "", "metadata": "{}"}
    stamp = json.dumps({"change_order_id": DONE})
    await world.fill("oe_boq_position", id=section, description="CO", **{**base, "metadata": stamp})
    for at in range(2):
        await world.fill("oe_boq_position", parent_id=section, description=f"p{at}", **base)
    earlier = json.dumps({"simulations": [{"at": "2026-01-01", "snapshot": {"n": at}} for at in range(10)], "z": 1.5})
    for row_id, values in (
        (OPEN, {"cost_impact": Decimal("2500"), "schedule_impact_days": 14, "currency": "EUR", "metadata": earlier}),
        (FOREIGN_MONEY, {"cost_impact": Decimal("-100.005"), "currency": "usd"}),
        (UNRATED, {"cost_impact": Decimal("12"), "currency": "GBP", "status": "submitted"}),
        (DONE, {"cost_impact": Decimal("300"), "schedule_impact_days": 5, "currency": "EUR", "status": "approved"}),
    ):
        await order(world, "shared", row_id[-3:], **{"id": row_id, "project_id": APART, **values})
    await world.add(
        "oe_changeorders_item", change_order_id=OPEN, description="x", change_type="added", original_quantity=0,
        new_quantity=1, original_rate=0, new_rate=1, cost_delta=1, unit="m", sort_order=0, metadata="{}",
    )  # fmt: skip


async def leave(world: World) -> None:
    await world.db.execute(
        "DELETE FROM oe_boq_position WHERE boq_id IN (SELECT id FROM oe_boq_boq WHERE project_id = $1)", APART
    )
    await world.clear_apart(APART, "oe_finance_budget", "oe_boq_boq", "oe_changeorders_order")
    await world.clear_apart(CALM, "oe_changeorders_order")
    world.objects.pop("calm")


_HEARD = {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}


def scenario(name: str, order_id: str, body: dict[str, Any], expect: int = 200, **how: Any) -> list[Case]:
    """The projection alone, and kept with the order."""
    made = []
    for path, more in ((SIMULATE, {}), (PUBLISH, {"UPDATE oe_changeorders_order": 1})):
        leaves = {**_HEARD, **more} if expect == 200 else {}
        case = {"who": "manager", "leaves": leaves, **how}
        word = "kept" if more else "seen"
        made.append(
            Case(f"{name}, {word}", path.format(order_id=order_id), method="POST", body=body, expect=expect, **case)
        )
    return made


CASES += [
    *scenario("the effect of a draft", OPEN, {}),
    *scenario("the effect of other figures", OPEN, {"cost_impact": " -99999.995 ", "schedule_impact_days": 0}),
    *scenario("the effect in another currency", FOREIGN_MONEY, {}),
    *scenario("the effect without a rate", UNRATED, {"schedule_impact_days": 400}),
    *scenario("the effect of an approved order", DONE, {"cost_impact": "350"}),
    *scenario("the effect without a budget", BARE, {"cost_impact": "1"}),
    *scenario("the effect of a foreign order", FOREIGN, {}, 404, who="stranger"),
    *scenario("the effect of an unknown order", UNKNOWN, {}, 404),
    *scenario("the effect of no number", OPEN, {"cost_impact": "x"}, 422, by="python"),
    *scenario("the effect of a sum beyond reason", OPEN, {"cost_impact": "1e15"}, 422, by="python"),
    *scenario("the effect of days below zero", OPEN, {"schedule_impact_days": -1}, 422, by="python"),
]

# -- creating one -----------------------------------------------------------------------------------------------------

_MADE = {"INSERT " + ORDER: 1, "INSERT oe_activity_log": 1}
#: The warning about variations of the project is written after the order.
_WARNED = {**_MADE, "UPDATE " + ORDER: 1}
BODY["POST " + ROOT + "/"] = {"project_id": "{project_id}", "title": "New order"}


def create(name: str, body: dict[str, Any], expect: int = 201, project: str = "{shared}", **how: Any) -> Case:
    how.setdefault("leaves", _WARNED if expect == 201 else {})
    body = {"project_id": project, "title": "New order", **body}
    return Case(f"create an order: {name}", ROOT + "/", method="POST", body=body, expect=expect, **how)


CASES += [
    create(
        "every field",
        {
            "title": "  Zusatz Dämmung ",
            "description": "text",
            "reason_category": "design_change",
            "variation_type": "claim",
            "schedule_impact_days": 12,
            "currency": "CHF",
            "cost_impact": "1250.5",
            "metadata": {"z": 1, "a": {"n": 2}},
        },
        check=lambda b: b["cost_impact"] == "1250.5" and b["title"] == "Zusatz Dämmung",
    ),
    create("only a title", {}, check=lambda b: b["cost_impact"] == "0" and b["status"] == "draft"),
    create("in a project without variations", {}, project="{calm}", who="lead", leaves=_MADE, check=lambda b: b["metadata"] == {}),
    create("nulls that are allowed", {"variation_type": None, "cost_impact": None}),
    create("a credit with more places than the column", {"cost_impact": "-10.005", "currency": "EUR"}),
    create("an amount with an exponent", {"cost_impact": "1e3"}, by="python"),
    create("an amount that is no number", {"cost_impact": "x"}, 422, by="python"),
    create("an amount that is too large", {"cost_impact": "1000000000000000"}, 422, by="python"),
    create("days below zero", {"schedule_impact_days": -1}, 422, by="python"),
    create("days beyond the rule", {"schedule_impact_days": 4000}, 422),
    create("days beyond the rule, German", {"schedule_impact_days": 4000}, 422, headers=GERMAN),
    create("an empty title", {"title": " "}, 422, by="python"),
    create("an unknown reason", {"reason_category": "weather"}, 422, by="python"),
    create("an approval of the client", {"metadata": {"external_approval": {}}}, by="python"),
    create("an overlap the author saw", {"metadata": {"standalone_overlap_acknowledged": True}}, by="python", leaves=_MADE),
    create("by a viewer", {}, 403, who="viewer"),
    create("from outside", {}, 404, who="stranger"),
    create("in an unknown project", {}, 404, project="00000000-0000-4000-8000-00000000dead"),
]
