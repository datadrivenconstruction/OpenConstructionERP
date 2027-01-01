"""Leases of a project, their events, documents and rent schedule."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World, changed_rules

LEASE = "oe_leasing_lease"
LINK = "oe_leasing_lease_document"
LINE = "oe_leasing_schedule_line"
EVENT = "oe_leasing_event"
DOCUMENT = "oe_documents_document"
TABLES = [LINK, LINE, EVENT, LEASE, DOCUMENT]
ROOT = "/api/v1/leasing/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-800f-0000000000{:02}"
FULL, BARE, TWO, FOREIGN, PLAN, SPARE, OTHER = (ID.format(i) for i in range(7))
UNKNOWN = ID.format(99)
SHARED = ROOT + "?project_id={shared}"
CONTACT, ENTITY = "oe_contacts_contact", "oe_legal_entities_entity"
STRICT, IN_DOLLARS = ID.format(70), ID.format(71)
#: Leases to be checked, in a project of their own: number, code, unit and what is unusual.
CHECKED: tuple[tuple[int, str, str, dict[str, Any]], ...] = (
    (
        20,
        "C-wrong",
        "u0",
        {
            "end_date": date(2025, 12, 31),
            "deposit": Decimal("-5"),
            "currency": "CHF",
            "landlord_legal_entity_id": UNKNOWN,
        },
    ),
    (21, "C-draft", "u1", {}),
    (22, "C-holds", "u1", {"status": "active"}),
    (23, "C-last day", "u1", {"start_date": date(2026, 12, 31), "end_date": date(2027, 12, 31)}),
    (24, "C-later", "u1", {"start_date": date(2027, 1, 1), "end_date": date(2027, 12, 31)}),
    (25, "C-another kind", "u1", {"unit_kind": "parking", "status": "notice"}),
    (26, "C-two", "u2", {}),
    (27, "C-one of two", "u2", {"status": "active"}),
    (28, "C-other of two", "u2", {"status": "notice"}),
    (29, "C-strict", "u3", {"landlord_legal_entity_id": STRICT}),
    (30, "C-no landlord", "u4", {"landlord_legal_entity_id": OTHER}),
    (31, "C-no tenant", "u5", {"tenant_contact_id": OTHER}),
    (32, "C-one day", "u6", {"end_date": date(2026, 1, 1)}),
    (33, "C-dollars", "u7", {"landlord_legal_entity_id": IN_DOLLARS, "currency": "USD"}),
)


async def seed(world: World) -> None:
    async def document(row_id: str, name: str, project: str = "shared") -> None:
        await world.add(
            DOCUMENT,
            id=row_id,
            project_id=world.projects[project],
            name=name,
            description="",
            category="contract",
            file_size=1,
            mime_type="application/pdf",
            file_path="x",
            version=1,
            uploaded_by="",
            tags="[]",
        )

    await document(PLAN, "Mietvertrag – Süd.pdf")
    await document(SPARE, "Anlage.pdf")
    await document(OTHER, "elsewhere.pdf", "foreign")

    async def lease(row_id: str, code: str, project: str = "shared", **values: Any) -> None:
        row = {
            "id": row_id,
            "project_id": world.projects[project],
            "code": code,
            "unit_ref": f"unit {code}",
            "tenant_contact_id": UNKNOWN,
            "start_date": date(2026, 1, 1),
            "end_date": date(2026, 12, 31),
            "rent_amount": Decimal("0"),
            "currency": "EUR",
            "ext_refs": "{}",
            "created_at": START + timedelta(microseconds=1200),
            **values,
        }
        await world.add(LEASE, **row)

    await lease(
        FULL,
        "L-1",
        unit_label="Büro 1",
        status="active",
        rent_amount=Decimal("1234567.50"),
        deposit=Decimal("0.01"),
        escalation_kind="fixed",
        escalation_rate=Decimal("2.5000"),
        escalation_index="VPI",
        tax_code="DE19",
        tax_rate=Decimal("19"),
        term_months=12,
        payment_terms_days=14,
        break_date=date(2026, 6, 30),
        landlord_legal_entity_id=UNKNOWN,
        renewed_from_id=UNKNOWN,
        ext_refs=json.dumps({"sap": "1", "n": [1.5, None]}),
        notes="Über alles",
    )
    await lease(BARE, "L-2")
    await lease(TWO, "L-3")
    await lease(FOREIGN, "F-1", "foreign")
    for number, code, unit, more in CHECKED:
        await lease(ID.format(number), code, "mine", unit_ref=unit, **more)
    for at, (of, what) in enumerate([(FULL, PLAN), (FULL, OTHER), (TWO, PLAN), (TWO, SPARE)]):
        await world.add(LINK, lease_id=of, document_id=what, created_at=START + timedelta(minutes=at))
    for at, kind in enumerate(["created", "activated"]):
        await world.add(
            EVENT,
            lease_id=FULL,
            project_id=world.projects["shared"],
            kind=kind,
            event_date=date(2026, 1, 1 + at),
            payload=json.dumps({"rate": "2.5", "n": at}),
            actor_id=world.people["ben"],
            created_at=START + timedelta(minutes=at, microseconds=3400),
        )
    for at in (2, 1):
        await world.add(
            LINE,
            lease_id=FULL,
            project_id=world.projects["shared"],
            seq=at,
            period_start=date(2026, at, 1),
            period_end=date(2026, at, 28),
            due_date=date(2026, at, 15),
            amount=Decimal("1000.10"),
            tax_amount=Decimal("190.02"),
            tax_code="DE19" if at == 1 else None,
        )


async def arrive(world: World) -> None:
    """The landlord and the tenant belong to the cases of their own modules."""
    await world.fill(CONTACT, id=UNKNOWN, contact_type="client", is_active=True)
    for key, country, currency in ((UNKNOWN, "AT", "EUR"), (STRICT, "SA", "EUR"), (IN_DOLLARS, "US", "USD")):
        code = f"lease {country}"
        await world.fill(ENTITY, id=key, code=code, name=code, country_code=country, functional_currency=currency)


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {CONTACT} WHERE id = $1", UNKNOWN)
    for key in (UNKNOWN, STRICT, IN_DOLLARS):
        await world.db.execute(f"DELETE FROM {ENTITY} WHERE id = $1", key)


def rules(checked: int, *failed: str):  # noqa: ANN201
    return lambda body: (
        body["checked"] == checked
        and [row["rule_id"].removeprefix("leasing.") for row in body["results"]] == list(failed)
        and body["status"] == ("errors" if failed else "passed")
    )


def validate(name: str, number: int, **how: Any) -> Case:
    return Case(f"check of a lease, {name}", f"{ROOT}{ID.format(number)}/validate", **how)


def codes(*wanted: str):  # noqa: ANN201
    return lambda body: [row["code"] for row in body["items"]] == list(wanted) and body["total"] == len(wanted)


ONE = ROOT + FULL
WRONG = ("end_after_start", "deposit_non_negative", "currency_matches_entity")

EMPTY = []

CASES = [
    Case("leases by code", SHARED, check=codes("L-1", "L-2", "L-3")),
    Case("leases in a state", SHARED + "&status=active", check=codes("L-1")),
    Case("leases of a unit", SHARED + "&unit_ref=unit%20L-2", check=codes("L-2")),
    Case("leases of an empty unit", SHARED + "&unit_ref=", check=codes("L-1", "L-2", "L-3")),
    Case("leases, a page", SHARED + "&limit=1&offset=1", check=codes("L-2")),
    *(
        Case(f"leases with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in ("status=", "status=gone", "limit=0", "limit=501")
    ),
    Case("leases, German", SHARED, headers={"Accept-Language": "de"}),
    Case("leases of a foreign project", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("leases, a role without the permission", SHARED, who="nobody", expect=403),
    Case("a lease", ONE, check=lambda body: len(body["events"]) == 2 and len(body["documents"]) == 1),
    Case("a lease with nothing on it", ROOT + BARE, check=lambda body: body["events"] == []),
    Case("a lease with two documents", ROOT + TWO, by="python"),
    Case("a lease, no sign-in", ONE, who=None, expect=401),
    Case("a lease, a role without the permission", ONE, who="nobody", expect=403),
    Case("a lease of a foreign project", ROOT + FOREIGN, who="stranger", expect=404),
    Case("a lease, unknown", ROOT + UNKNOWN, expect=404, by="python"),
    Case("a lease, an id that is none", ROOT + "nothing", expect=400, by="python"),
    Case("a schedule", ONE + "/schedule", check=lambda body: body["total"] == "2380.24"),
    Case("a schedule with no lines", f"{ROOT}{BARE}/schedule", check=lambda body: body["total"] == "0"),
    Case("a schedule, a role without the permission", ONE + "/schedule", who="nobody", expect=403),
    validate("in order", 1, check=rules(3)),
    validate("with a landlord", 0, check=rules(4)),
    validate("everything wrong", 20, check=rules(4, *WRONG)),
    validate("a unit that is let", 21, check=rules(3, "no_overlap")),
    validate("the one that holds the unit", 22, check=rules(3)),
    validate("from the last day of another", 23, check=rules(3, "no_overlap")),
    validate("after another", 24, check=rules(3)),
    validate("another kind of unit", 25, check=rules(3)),
    validate("a unit that is let twice", 26, by="python"),
    validate("one of two that hold a unit", 27, check=rules(3, "no_overlap")),
    validate("a country with rules of its own", 29, by="python"),
    validate("no such landlord", 30, expect=422, by="python"),
    validate("no such tenant", 31, expect=422, by="python"),
    validate("one day long", 32, check=rules(3, "end_after_start")),
    validate("another currency", 33, check=rules(4)),
    validate("German", 20, headers={"Accept-Language": "de"}),
    validate("a project of somebody else", 21, who="stranger", expect=404),
    validate("a foreign project", 3, who="stranger", expect=404),
    validate("no such lease", 98, expect=404, by="python"),
    validate("a role without the permission", 1, who="nobody", expect=403),
    Case("a schedule of a foreign project", f"{ROOT}{FOREIGN}/schedule", who="stranger", expect=404),
]

BASE = {"DELETE " + ROOT + "{lease_id}": ROOT + BARE}


def remove(name: str, lease: str, expect: int = 204, who: str = "manager", **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {LEASE}": 1} if expect == 204 else {})
    return Case(name, ROOT + lease, method="DELETE", who=who, expect=expect, **how)


CASES += [
    remove("remove a draft", BARE),
    remove("remove a draft with documents", TWO, leaves={f"DELETE {LEASE}": 1, f"DELETE {LINK}": 2}),
    remove("remove an active lease", FULL, 409),
    remove("an outsider removes", BARE, 404, who="stranger"),
    remove("remove a foreign lease", FOREIGN, 404),
    remove("remove an unknown lease", UNKNOWN, 404, by="python"),
    remove("removed twice", BARE, again=404),
    remove("removed at once", BARE, 0, together=4, statuses=(204, 404), leaves={f"DELETE {LEASE}": 1}),
]

CASES += changed_rules("leasing", f"{ROOT}{ID.format(1)}/validate")
ROLL = ROOT + "rent-roll?project_id={shared}"
CASES += [
    Case("the rent roll", ROLL),
    Case("the rent roll on a day", ROLL + "&as_of=2026-05-31"),
    Case("the rent roll before any lease", ROLL + "&as_of=2001-02-28"),
    Case("the rent roll, a stranger", ROLL, who="stranger", expect=404),
    Case("the rent roll, a date that is none", ROLL + "&as_of=soon", expect=422, by="python"),
]


async def owed(world: World) -> None:
    """Invoices behind rent lines: two late in part, one paid, one not yet due, one refunded, one cancelled."""
    if await world.db.fetchval("SELECT count(*) FROM oe_finance_invoice WHERE invoice_number LIKE 'RENT-%'"):
        return
    project = world.projects["shared"]
    invoices = [
        ("RENT-1", "sent", "EUR", "2026-01-15", None, "1000.10", "0", [("200.05", "2026-02-01", False)]),
        ("RENT-2", "approved", "CHF", None, "30", "500", "50", []),
        ("RENT-3", "pending", "EUR", "2026-03-15", None, "300", "0", [("300", "2026-03-20", False)]),
        ("RENT-4", "sent", "EUR", "2027-01-01", None, "10", "0", []),
        ("RENT-5", "sent", "EUR", "2026-04-15", None, "80", "0", [("80", "2026-04-16", False), ("5", None, True)]),
        ("RENT-6", "cancelled", "EUR", "2026-01-01", None, "99", "0", []),
    ]
    for at, (number, status, currency, due, terms, total, kept, payments) in enumerate(invoices):
        invoice = await world.fill(
            "oe_finance_invoice", project_id=project, invoice_number=number, status=status, currency_code=currency,
            invoice_direction="receivable", invoice_date="2026-02-03", due_date=due, payment_terms_days=terms,
            amount_total=Decimal(total), retention_amount=Decimal(kept),
        )  # fmt: skip
        for amount, on, refund in payments:
            await world.fill(
                "oe_finance_payment", invoice_id=invoice, amount=Decimal(amount), payment_date=on or "",
                is_refund=refund,
            )  # fmt: skip
        await world.add(
            LINE, lease_id=FULL, project_id=project, seq=10 + at, period_start=date(2027, 1 + at, 1),
            period_end=date(2027, 1 + at, 28), due_date=date(2027, 1 + at, 15), amount=Decimal(total),
            tax_amount=Decimal(0), invoice_id=invoice,
        )  # fmt: skip


def overdue(name: str, query: str, expect: int = 200, by: str = "rust", **how: Any) -> Case:
    return Case(name, ROOT + "arrears" + query, before=owed, expect=expect, by=by, **how)


CASES += [
    overdue("rent in arrears", "?project_id={shared}&as_of=2026-06-01"),
    overdue("arrears before anything is due", "?project_id={shared}&as_of=2026-01-01"),
    overdue("arrears as of today", "?project_id={shared}"),
    overdue("arrears of a project without leases", "?project_id={mine}&as_of=2026-06-01"),
    overdue("arrears of somebody else", "?project_id={shared}", 404, who="stranger"),
    overdue("arrears on no day", "?project_id={shared}&as_of=June", 422, "python"),
]


# Python writes the new row first and then what it renews.
IN_STEPS = {"POST " + ROOT + "{lease_id}/renew"}
NEW = {
    "project_id": "{shared}",
    "code": "N-1",
    "unit_ref": "unit N",
    "tenant_contact_id": UNKNOWN,
    "start_date": "2026-01-15",
    "end_date": "2027-01-14",
    "rent_amount": "1000.5",
    "currency": "EUR",
}
EVERY = {
    "unit_kind": "unit",
    "unit_label": " Stall 4 ",
    "landlord_legal_entity_id": UNKNOWN,
    "frequency": "quarterly",
    "deposit": "3000",
    "escalation_kind": "fixed",
    "escalation_rate": "2.5",
    "escalation_every_months": 12,
    "tax_code": "DE19",
    "tax_rate": 19,
    "payment_terms_days": 14,
    "break_date": "2026-12-31",
    "ext_refs": {"zz": 1, "a": 2},
    "notes": "as agreed",
}
BASE.update(
    {
        "POST " + ROOT: ROOT,
        "PATCH " + ROOT + "{lease_id}": ROOT + BARE,
        "POST " + ROOT + "{lease_id}/activate": ROOT + BARE + "/activate",
        "POST " + ROOT + "{lease_id}/renew": ROOT + FULL + "/renew",
    }
)
BODY = {
    "POST " + ROOT: NEW | {"project_id": "{project_id}"},
    "PATCH " + ROOT + "{lease_id}": {"notes": "seen"},
    "POST " + ROOT + "{lease_id}/activate": {},
    "POST " + ROOT + "{lease_id}/renew": {"end_date": "2028-12-31"},
}


def write(
    name: str,
    path: str,
    body: dict[str, Any],
    expect: int = 200,
    method: str = "POST",
    who: str = "manager",
    **how: Any,
) -> Case:
    return Case(name, path, method=method, body=body, who=who, expect=expect, **how)


def create(name: str, more: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    return write(f"new lease, {name}", ROOT, {**NEW, **more}, expect, **how)


def edit(name: str, lease: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    return write(f"edit of a lease, {name}", ROOT + lease, body, expect, method="PATCH", **how)


def activate(name: str, lease: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    return write(f"activation, {name}", ROOT + lease + "/activate", body, expect, **how)


def renew(name: str, lease: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    return write(f"renewal, {name}", ROOT + lease + "/renew", body, expect, **how)


CASES += [
    create("the least", {}),
    create("every field", EVERY),
    create("a code taken", {"code": "L-1"}, 409),
    create("a code taken, German", {"code": "L-1"}, 409, headers={"Accept-Language": "de"}),
    create("ending before it starts", {"end_date": "2025-01-01"}, 422, by="python"),
    create("too many places", {"rent_amount": "1.005"}, 422, by="python"),
    create("a lower-case currency", {"currency": "eur"}, 422, by="python"),
    create("by a viewer", {}, 403, who="viewer"),
    create("by a stranger", {}, 404, who="stranger"),
    create("sent twice", {}, again=409),
    create("sent four times at once", {}, together=4, statuses=(201, 409)),
    edit("notes and label", BARE, {"notes": "n", "unit_label": "L"}),
    edit("terms of a draft", BARE, {"rent_amount": "99.9", "end_date": "2028-03-31", "tax_rate": "7"}),
    edit("nothing", BARE, {}),
    edit("terms of a live lease", FULL, {"rent_amount": "1"}, 409),
    edit("a code taken", BARE, {"code": "L-1"}, 409),
    edit("a code of nothing", BARE, {"code": None}, 500, by="python"),
    edit("unknown", UNKNOWN, {"notes": "n"}, 404, by="python"),
    edit("of a foreign project", FOREIGN, {"notes": "n"}, 404, who="stranger"),
    edit("by a viewer", BARE, {"notes": "n"}, 403, who="viewer"),
    edit("sent twice", BARE, {"notes": "n"}, again=200),
    activate("a draft", BARE, {}),
    activate("on a day", BARE, {"on": "2026-02-01"}),
    activate("a live lease", FULL, {}, 409),
    activate("unknown", UNKNOWN, {}, 404, by="python"),
    activate("by a viewer", BARE, {}, 403, who="viewer"),
    activate("sent twice", BARE, {}, again=409),
    activate("sent four times at once", BARE, {}, together=4, statuses=(200, 409), python_repeats=True),
    renew("of a live lease", FULL, {"end_date": "2028-12-31"}),
    renew("at another rent under a code", FULL, {"end_date": "2028-12-31", "rent_amount": "1500", "code": "R-9"}),
    renew("of a draft", BARE, {"end_date": "2028-12-31"}, 409),
    renew("ending too early", FULL, {"end_date": "2026-01-01"}, 422),
    renew("no end", FULL, {}, 422, by="python"),
    renew("by a viewer", FULL, {"end_date": "2028-12-31"}, 403, who="viewer"),
    renew("sent twice", FULL, {"end_date": "2028-12-31"}, again=201),
]
