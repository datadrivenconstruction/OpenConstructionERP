"""Framework agreements: the list of a project, orders, adjustments, the breakdown and extras, and the changes of the price list."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_framework_rate_period",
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
#: What the live period states for one item instead of its own rate.
OVERRIDES = '{"R1": "13.50", "R9": 7}'


async def own_project(world: World) -> None:
    """A project of these cases, open to the same people as "shared" while they run."""
    ident = str(uuid.uuid5(uuid.NAMESPACE_URL, "framework_case"))
    await world.db.execute(
        "INSERT INTO oe_projects_project SELECT (json_populate_record(p, json_build_object('id', $1::text, "
        "'name', 'framework_case'))).* FROM oe_projects_project p WHERE p.id = $2",
        ident,
        world.projects["shared"],
    )
    world.projects["framework_case"] = ident
    world.objects["framework_team"] = await world.add("oe_teams_team", project_id=ident, name="compare", metadata="{}")
    await close(world)


async def owned_by(world: World, who: str) -> None:
    await world.db.execute(
        "UPDATE oe_projects_project SET owner_id = $2 WHERE id = $1",
        world.projects["framework_case"],
        world.people[who],
    )


async def open_up(world: World) -> None:
    await owned_by(world, "ben")
    for who, user in world.people.items():
        if who not in ("lead", "clerk", "stranger"):
            await world.add("oe_teams_membership", team_id=world.objects["framework_team"], user_id=user, role="member")


async def close(world: World) -> None:
    """Only an administrator sees the project, so the lists of the other modules stay as they are."""
    await owned_by(world, "admin")
    await world.db.execute("DELETE FROM oe_teams_membership WHERE team_id = $1", world.objects["framework_team"])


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

    await add(
        "oe_framework_rate_item",
        ID.format(23),
        2,
        agreement_id=FULL,
        code="R2",
        description="Überstunden",
        unit="h",
        base_rate=Decimal("33.335"),
        estimated_qty=Decimal("10.5"),
        classification="23.10",
        surcharge_flags='["night", "far away"]',
        escalation_group="labour",
        is_active=False,
        sort_order=-1,
    )

    async def period(n: int, agreement: str, method: str, start: str, end: str | None, **more: Any) -> None:
        row = {
            "agreement_id": agreement,
            "label": f"Jahr {n}",
            "effective_from": date.fromisoformat(start),
            "effective_to": date.fromisoformat(end) if end else None,
            "method": method,
            "series_refs": "[]",
            "rate_overrides": "{}",
            "status": "active",
        }
        await add("oe_framework_rate_period", ID.format(600 + n), n, **{**row, **more})

    await period(1, FULL, "fixed_table", "2020-01-01", None, fixed_factor=Decimal("1.045"), rate_overrides=OVERRIDES)
    await period(2, FULL, "none", "2019-01-01", "2019-12-31", fixed_part=Decimal("0.15"), template_code="T")
    await period(3, FULL, "index_ratio", "2098-01-01", None, status="draft", series_refs='[{"series": "x"}]')
    await period(4, SIGNED, "index_ratio", "2020-01-01", None)
    await period(5, CLOSED, "formula", "2020-01-01", None, base_period="2019-12", fixed_price_until=date(2098, 1, 1))
    await period(6, OPEN, "index_ratio", "2020-01-01", None, base_period="2019-12", series_refs='[{"series": "x"}]')
    for n, agreement in ((24, SIGNED), (25, CLOSED), (26, OPEN), (27, THEIRS)):
        await add(
            "oe_framework_rate_item",
            ID.format(n),
            n,
            agreement_id=agreement,
            code="R1",
            description="",
            unit="m3",
            base_rate=Decimal("12.5"),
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
    Case(
        "items",
        of(FULL, "items"),
        check=lambda body: (
            [(row["code"], row["effective_rate"]) for row in body["items"]]
            == [("R2", "34.84"), ("FREE", "7.32"), ("R1", "14.11")]
        ),
    ),
    Case("items of an agreement without a base month", of(SIGNED, "items")),
    Case("items at a price that is still fixed", of(CLOSED, "items")),
    Case("items priced by an index", of(OPEN, "items"), by="python"),
    Case("periods", of(FULL, "periods"), check=lambda body: len(body["items"]) == 4),
    Case("periods without a base month", of(SIGNED, "periods")),
    Case("periods at a price that is still fixed", of(CLOSED, "periods")),
    Case("periods priced by an index", of(OPEN, "periods"), by="python"),
    *(
        case
        for part in ("items", "periods")
        for case in (
            Case(f"{part} none", of(DRAFT, part)),
            Case(f"{part} viewer", of(FULL, part), who="viewer"),
            Case(f"{part} stranger", of(FULL, part), who="stranger", expect=404),
            Case(f"{part} of somebody else", of(THEIRS, part), expect=404),
            Case(f"{part} of an order", of(FIRST, part), expect=404),
            Case(f"{part} unknown", of(UNKNOWN, part), expect=404),
        )
    ),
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


def codes(*expected: str):
    return lambda body: [finding["code"] for finding in body["findings"]] == list(expected)


ORDER = API + "orders/"
GERMAN = {"Accept-Language": "de"}
SET_ORDER = {"UPDATE oe_contracts_contract": 1}
SET_LINE = {"UPDATE oe_contracts_contract_line": 1}
MEASURE = f"{ORDER}{FIRST}/measurements"
L1, L2 = ID.format(101), ID.format(102)


def write(name: str, path: str, body: Any, leaves: dict | None = None, method: str = "POST", **more: Any) -> Case:
    return Case(name, path, method=method, body=body, leaves=leaves, **more)


NEW = {"project_id": "{framework_case}", "title": "Rahmen Δ", "start_date": "2026-01-01", "end_date": "2028-12-31"}
NEW_ROWS = {"INSERT oe_contracts_contract": 1, "INSERT oe_framework_rate_period": 1}
ITEMS = [
    {"code": " A1 ", "description": "dig", "unit": "m3", "base_rate": "12.34567", "max_qty": 5},
    {"code": "A2", "base_rate": 0, "surcharge_flags": ["night"], "is_active": False, "source": "excel"},
]


CASES += [
    Case("an order", ORDER + FIRST, check=codes("FWK_MEASURED_OVER_ORDERED")),
    Case("an order in German", ORDER + FIRST, headers=GERMAN),
    Case("an order claimed", ORDER + SECOND, check=lambda body: body["order_status"] == "claimed"),
    Case("an order without lines", ORDER + THIRD, check=codes()),
    Case("an order viewer", ORDER + FIRST, who="viewer"),
    Case("an order stranger", ORDER + FIRST, who="stranger", expect=404),
    Case("an order that is an agreement", ORDER + FULL, expect=404),
    Case("an order unknown", ORDER + UNKNOWN, expect=404),
    write("create", API, dict(NEW), {**NEW_ROWS}, expect=201),
    write(
        "create with a price list",
        API,
        {
            **NEW,
            "items": ITEMS,
            "currency": "gbp",
            "cap_value": "100.005",
            "escalation_method": "index_ratio",
            "code": "FA-NEW",
            "client_id": UNKNOWN,
            "min_value": 10,
            "pack_values": {"leitweg_id": "1"},
        },
        {**NEW_ROWS, "INSERT oe_framework_rate_item": 2},
        expect=201,
        again=409,
    ),
    write("create in German", API, {**NEW, "min_value": "1000"}, {**NEW_ROWS}, expect=201, headers=GERMAN),
    write("create with a code taken", API, {**NEW, "code": "FA-1"}, expect=409),
    write("create ending before it starts", API, {**NEW, "end_date": "2025-01-01"}, expect=422),
    write("create with an item twice", API, {**NEW, "items": [ITEMS[0], ITEMS[0]]}, expect=422),
    write("create without a title", API, {**NEW, "title": ""}, expect=422, by="python"),
    write("create in a foreign project", API, {**NEW, "project_id": "{foreign}"}, expect=404),
    write("create viewer", API, dict(NEW), who="viewer", expect=403),
    write("start an order", f"{ORDER}{FIRST}/status", {"status": "in_progress"}, SET_ORDER, again=409),
    write("cancel a draft order", f"{ORDER}{THIRD}/status", {"status": "cancelled"}, SET_ORDER),
    write("close at once", f"{ORDER}{SECOND}/status", {"status": "closed"}, SET_ORDER, together=3, statuses=(200, 409)),
    write("close a draft order", f"{ORDER}{THIRD}/status", {"status": "closed"}, expect=409),
    write("order status of another word", f"{ORDER}{FIRST}/status", {"status": "draft"}, expect=422, by="python"),
    write("order status stranger", f"{ORDER}{FIRST}/status", {"status": "closed"}, who="stranger", expect=404),
    write("order status viewer", f"{ORDER}{FIRST}/status", {"status": "closed"}, who="viewer", expect=403),
    write("order status unknown", f"{ORDER}{UNKNOWN}/status", {"status": "closed"}, expect=404),
    write(
        "measure",
        MEASURE,
        {"measurements": {L1: "99.12345", L2: 3}},
        {"UPDATE oe_contracts_contract_line": 2},
        again=200,
    ),
    write("measure the same", MEASURE, {"measurements": {L1: "120"}}),
    write("measure nothing", MEASURE, {"measurements": {}}),
    write("measure, at once", MEASURE, {"measurements": {L1: "7"}}, SET_LINE, together=3),
    write("measure below zero", MEASURE, {"measurements": {L1: "-1"}}, expect=422),
    write("measure a line of another order", MEASURE, {"measurements": {ID.format(103): "1"}}, expect=404),
    write("measure without a body", MEASURE, {}, expect=422, by="python"),
    write("measure stranger", MEASURE, {"measurements": {L1: "1"}}, who="stranger", expect=404),
    Case("an agreement", API + FULL, check=codes()),
    Case("an agreement in German", API + OPEN, headers=GERMAN),
    Case("a draft agreement", API + DRAFT),
    Case("a signed agreement", API + SIGNED),
    Case("a closed agreement", API + CLOSED),
    Case("an agreement viewer", API + FULL, who="viewer"),
    Case("an agreement stranger", API + FULL, who="stranger", expect=404),
    Case("an agreement of somebody else", API + THEIRS, expect=404),
    Case("an agreement that is an order", API + FIRST, expect=404),
    Case("an agreement unknown", API + UNKNOWN, expect=404),
    write(
        "a cap below the orders",
        API + FULL,
        {"cap_value": "5000.005"},
        SET_ORDER,
        "PATCH",
        again=200,
        check=codes("FWK_CAP_EXCEEDED"),
    ),
    write(
        "a cap almost used",
        API + FULL,
        {"cap_value": 8000},
        SET_ORDER,
        "PATCH",
        headers=GERMAN,
        check=codes("FWK_CAP_THRESHOLD"),
    ),
    write("a minimum far off", API + FULL, {"min_value": "100000"}, SET_ORDER, "PATCH"),
    write(
        "all terms",
        API + DRAFT,
        {
            "title": "Neu Δ",
            "client_name": None,
            "start_date": "2026-02-01",
            "end_date": "2036-03-31",
            "estimated_value": "0",
            "cap_basis": "invoiced",
            "threshold_pct": "90",
            "rounding": "per_total",
            "override_policy": "warn",
            "client_kind": "sector",
            "pack_values": {"leitweg_id": "991-1"},
        },
        SET_ORDER,
        "PATCH",
    ),
    write("dates cleared", API + FULL, {"start_date": None, "end_date": None}, SET_ORDER, "PATCH"),
    write("an edit of nothing", API + FULL, {}, method="PATCH"),
    write("an edit, at once", API + FULL, {"title": "Once"}, SET_ORDER, "PATCH", together=3),
    write("an empty title", API + FULL, {"title": ""}, method="PATCH", expect=422, by="python"),
    write("a threshold of nothing", API + FULL, {"threshold_pct": "0"}, method="PATCH", expect=422, by="python"),
    write("an edit stranger", API + FULL, {"title": "x"}, method="PATCH", who="stranger", expect=404),
    write("an edit unknown", API + UNKNOWN, {"title": "x"}, method="PATCH", expect=404),
    write("activate", of(DRAFT, "status"), {"status": "active"}, SET_ORDER, again=409),
    write("activate a signed one", of(SIGNED, "status"), {"status": "active"}, SET_ORDER),
    write("activate, at once", of(DRAFT, "status"), {"status": "active"}, SET_ORDER, together=3, statuses=(200, 409)),
    write("activate an active one", of(FULL, "status"), {"status": "active"}, expect=409),
    write("close an agreement", of(FULL, "status"), {"status": "closed"}, SET_ORDER, again=200),
    write("close a closed one", of(CLOSED, "status"), {"status": "closed"}),
    write("agreement status of another word", of(FULL, "status"), {"status": "draft"}, expect=422, by="python"),
    write("agreement status stranger", of(FULL, "status"), {"status": "closed"}, who="stranger", expect=404),
    write("agreement status unknown", of(UNKNOWN, "status"), {"status": "closed"}, expect=404),
]
EMPTY = [Case("no agreements", API + "?project_id={shared}", check=lambda body: body["total"] == 0)]
LARGE = [LIST]

AGREEMENT = API + FULL
ITEM_LIST, PERIODS = f"{AGREEMENT}/items", f"{AGREEMENT}/periods"
ADJUSTMENTS = f"{AGREEMENT}/adjustments"
IMPORT, ORDERED = f"{ITEM_LIST}/import", f"{ITEM_LIST}/{ITEM}"
FREE = ITEM_LIST + "/{free_item}"
PERIOD = PERIODS + "/{period_id}"
ADJUSTMENT = ADJUSTMENTS + "/{adjustment_id}"
RATE_ITEM, RATE_PERIOD, ADJUSTED = "oe_framework_rate_item", "oe_framework_rate_period", "oe_framework_adjustment"
NEW_ITEM = {"code": " N1 ", "base_rate": "4.5"}
FULL_ITEM = {
    "code": "N2",
    "description": "Ärde",
    "unit": "m3",
    "base_rate": 12.123456,
    "classification": "300",
    "max_qty": "10",
    "estimated_qty": 2,
    "surcharge_flags": ["night"],
    "escalation_group": "g",
    "is_active": False,
    "source": "gaeb",
}
NEW_PERIOD = {"effective_from": "2027-03-01"}
FULL_PERIOD = {
    "label": "Q2",
    "effective_from": "2027-04-01",
    "effective_to": "2027-06-30",
    "method": "formula",
    "base_period": "2026-01",
    "fixed_part": "0.15",
    "fixed_factor": 1.02,
    "series_refs": [{"code": "steel", "weight": 0.5}],
    "rate_overrides": {"R1": "13.75"},
}
NEW_ADJUSTMENT = {"code": "C", "value": "1.5", "kind": "add_per_unit", "scope_items": [ITEM]}


async def arrive(world: World) -> None:
    """What only the writes need: an item no order cites, a period and an adjustment."""
    await open_up(world)
    world.objects["free_item"] = await world.fill(
        RATE_ITEM, agreement_id=FULL, code="FREE", base_rate=Decimal("7"), surcharge_flags="[]", source="manual"
    )
    world.objects["period_id"] = await world.fill(
        RATE_PERIOD,
        agreement_id=FULL,
        label="P",
        effective_from=date(2027, 1, 1),
        method="none",
        status="draft",
        series_refs="[]",
        rate_overrides="{}",
    )
    world.objects["adjustment_id"] = await world.fill(
        ADJUSTED, agreement_id=FULL, code="Z", kind="multiplier", value=Decimal("1"), scope="all", scope_items="[]"
    )


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {RATE_ITEM} WHERE id = $1", world.objects["free_item"])
    await world.db.execute(f"DELETE FROM {RATE_PERIOD} WHERE id = $1", world.objects["period_id"])
    await world.db.execute(f"DELETE FROM {ADJUSTED} WHERE id = $1", world.objects["adjustment_id"])
    await close(world)


def post(name: str, path: str, body=None, expect: int = 201, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def put_(name: str, path: str, body, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="PUT", body=body, expect=expect, **how)


def patch(name: str, path: str, body, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


def delete(name: str, path: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="DELETE", expect=expect, **how)


SCOPE = "/api/v1/framework-agreements/{agreement_id}"
BODY = {
    f"POST {SCOPE}/items/import": {"items": [NEW_ITEM]},
    f"PATCH {SCOPE}/items/{{item_id}}": {"description": "d"},
    f"POST {SCOPE}/periods": NEW_PERIOD,
    f"PUT {SCOPE}/periods/{{period_id}}": FULL_PERIOD,
    f"POST {SCOPE}/adjustments": NEW_ADJUSTMENT,
}

CASES += [
    post("import items", IMPORT, {"items": [NEW_ITEM, FULL_ITEM]}, 200),
    post("replace a list that orders cite", IMPORT, {"items": [NEW_ITEM], "replace": True}, 200),
    post("import a code that is there", IMPORT, {"items": [{**NEW_ITEM, "code": "R1"}]}, 422, by="python"),
    post("import a code twice", IMPORT, {"items": [NEW_ITEM, NEW_ITEM]}, 422, by="python"),
    post("import nothing", IMPORT, {"items": []}, 422, by="python"),
    patch("describe an item", ORDERED, {"description": "new", "max_qty": None}),
    patch("the same rate", ORDERED, {"base_rate": "12.50"}, leaves={}),
    patch("another rate of an ordered item", ORDERED, {"base_rate": "13"}, by="python"),
    patch("another rate of a free item", FREE, {"base_rate": 8.25, "surcharge_flags": ["x"], "is_active": False}),
    patch("an unknown item", f"{ITEM_LIST}/{UNKNOWN}", {}, 404, by="python"),
    post("a new period", PERIODS, NEW_PERIOD),
    post("a period with all of it", PERIODS, FULL_PERIOD),
    post("a period without a day", PERIODS, {}, 422, by="python"),
    put_("replace a period", PERIOD, FULL_PERIOD),
    put_("replace and activate", PERIOD + "?activate=true", FULL_PERIOD),
    put_("replace with the same", PERIOD, {"effective_from": "2027-01-01", "label": "P"}, leaves={}),
    put_("an unknown period", f"{PERIODS}/{UNKNOWN}", NEW_PERIOD, 404, by="python"),
    post("a new adjustment", ADJUSTMENTS, NEW_ADJUSTMENT),
    post("an adjustment of no kind", ADJUSTMENTS, {**NEW_ADJUSTMENT, "kind": "x"}, 422, by="python"),
    post("an adjustment of no agreement", f"{API}{UNKNOWN}/adjustments", NEW_ADJUSTMENT, 404, by="python"),
    post("an adjustment, an outsider", ADJUSTMENTS, NEW_ADJUSTMENT, 404, who="stranger", leaves={}),
    delete("delete an adjustment", ADJUSTMENT, leaves={f"DELETE {ADJUSTED}": 1}),
    delete("delete it twice", ADJUSTMENT, again=404),
    delete("delete an unknown adjustment", f"{ADJUSTMENTS}/{UNKNOWN}", 404, by="python"),
]
