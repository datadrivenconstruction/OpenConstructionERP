"""Procurement: the orders of a project, one order, its retention releases, the goods receipts."""

import base64
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_procurement_req_change",
    "oe_procurement_req_ext_line",
    "oe_procurement_req_item_source",
    "oe_procurement_req_item",
    "oe_procurement_requisition",
    "oe_procurement_gr_cert",
    "oe_procurement_gr_item",
    "oe_procurement_goods_receipt",
    "oe_procurement_po_retainage_release",
    "oe_procurement_po_item",
    "oe_procurement_po",
    "oe_finance_invoice",
    "oe_costmodel_cost_line",
    "oe_contacts_contact",
    "oe_schedule_activity",
    "oe_schedule_schedule",
    "oe_procurement_req_item_source",
    "oe_procurement_req_item",
    "oe_procurement_requisition",
    "oe_procurement_req_change",
    "oe_procurement_project_settings",
    "oe_boq_position",
    "oe_boq_boq",
]
ROOT = "/api/v1/procurement"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
LATER = START + timedelta(microseconds=1500)
ID = "b0b0b0b0-0000-4000-8000-0000000000{:02}"
FULL, BARE, FOREIGN, ARCHIVED, ODD = (ID.format(i) for i in range(5))
RECEIPT, BARE_RECEIPT, FOREIGN_RECEIPT = (ID.format(i) for i in range(10, 13))
COMPANY, PERSON, REGISTERED, MAILED, NAMELESS = (ID.format(i) for i in range(20, 25))
COST_LINE, POSITION = ID.format(30), ID.format(31)
UNKNOWN = ID.format(99)
#: Orders to change: a draft, one without lines, approved, issued, received, cancelled and complete.
DRAFT, EMPTY_ORDER, APPROVED, ISSUED, RECEIVED, CANCELLED, COMPLETE = (ID.format(i) for i in range(70, 77))
#: Requisitions: a draft, one that waits, one that is approved, one that is ordered, one without lines.
REQ, WAITING, READY, ORDERED, NO_LINES, FOREIGN_REQ = (ID.format(i) for i in range(80, 86))
#: One that waits for the role of a manager, and one whose order is placed in another system.
FOR_ROLE, ELSEWHERE = ID.format(86), ID.format(87)
#: The line of an order `X` is LINE[X], that of a requisition likewise.
WITH_A_LINE = (DRAFT, APPROVED, ISSUED, RECEIVED, REQ, WAITING, READY, ORDERED, FOR_ROLE, ELSEWHERE)
LINE = {id: id[:-3] + "9" + id[-2:] for id in WITH_A_LINE}

BASE = {
    ROOT + "/{po_id}": f"{ROOT}/{FULL}",
    ROOT + "/{po_id}/retainage-releases/": f"{ROOT}/{FULL}/retainage-releases/",
    ROOT + "/goods-receipts/": ROOT + "/goods-receipts/?project_id={shared}",
    f"PATCH {ROOT}/{{po_id}}": f"{ROOT}/{DRAFT}",
    f"DELETE {ROOT}/{{po_id}}": f"{ROOT}/{DRAFT}",
    f"POST {ROOT}/{{po_id}}/approve/": f"{ROOT}/{DRAFT}/approve/",
    f"POST {ROOT}/{{po_id}}/issue/": f"{ROOT}/{APPROVED}/issue/",
    f"POST {ROOT}/{{po_id}}/cancel/": f"{ROOT}/{APPROVED}/cancel/",
    f"POST {ROOT}/{{po_id}}/release-retainage/": f"{ROOT}/{ISSUED}/release-retainage/",
    **{
        f"POST {ROOT}/requisitions/{{requisition_id}}/{verb}": f"{ROOT}/requisitions/{of}/{verb}"
        for verb, of in (
            ("submit", REQ),
            ("withdraw", WAITING),
            ("cancel", REQ),
            ("approve", FOR_ROLE),
            ("reject", FOR_ROLE),
            ("external-orders", ELSEWHERE),
        )
    },
}
REPORT = {"external_system": "SAP", "external_order_number": "4500", "lines": [
    {"requisition_item_id": LINE[ELSEWHERE], "status": "confirmed", "quantity_ordered": "4"},
]}  # fmt: skip
BODY = {
    f"POST {ROOT}/": {"project_id": "{project_id}"},
    f"PATCH {ROOT}/{{po_id}}": {"notes": "x"},
    f"POST {ROOT}/{{po_id}}/cancel/": {},
    f"POST {ROOT}/{{po_id}}/release-retainage/": {"amount": "1"},
    f"POST {ROOT}/goods-receipts/": {"po_id": ISSUED, "receipt_date": "2026-03-01"},
    f"POST {ROOT}/requisitions/{{requisition_id}}/cancel": {},
    f"POST {ROOT}/requisitions/{{requisition_id}}/approve": {},
    f"POST {ROOT}/requisitions/{{requisition_id}}/reject": {"comment": "x"},
    f"POST {ROOT}/requisitions/{{requisition_id}}/external-orders": REPORT,
}

_MANY = """
    INSERT INTO oe_procurement_po (id, created_at, updated_at, project_id, po_number, po_type, currency_code,
        amount_subtotal, tax_amount, amount_total, status, vendor_contact_id, retention_percent)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2,
           'PO-' || lpad(i::text, 5, '0'), 'standard', 'EUR', i::text, '0', (i * 3)::text || '.50',
           CASE i % 3 WHEN 0 THEN 'draft' WHEN 1 THEN 'issued' ELSE 'cancelled' END,
           CASE WHEN i % 4 = 0 THEN $4 END, i % 11
      FROM generate_series(1, $3::int) AS i"""
_LINES = """
    INSERT INTO oe_procurement_po_item (id, created_at, updated_at, po_id, description, quantity, unit_rate,
                                        amount, sort_order)
    SELECT gen_random_uuid()::text, $1, $1, o.id, 'line ' || n, n::text, '1.50', (n * 1.5)::text, n
      FROM oe_procurement_po o, generate_series(1, 3) AS n WHERE o.project_id = $2"""


def when(minutes: int) -> dict[str, datetime]:
    return {"created_at": START + timedelta(days=1, minutes=minutes), "updated_at": START}


async def order(world: World, id: str, project: str, number: str, at: int, **values: Any) -> None:
    row = {
        "id": id,
        "project_id": world.projects[project],
        "po_number": number,
        "po_type": "standard",
        "currency_code": "EUR",
        "amount_subtotal": "0",
        "tax_amount": "0",
        "amount_total": "0",
        "status": "draft",
        **when(at),
        **values,
    }
    await world.add("oe_procurement_po", **row)


async def contacts(world: World) -> None:
    contact = {"contact_type": "supplier", "is_platform_user": False, "is_active": True}
    await world.add("oe_contacts_contact", id=COMPANY, company_name=" Stahl_100% GmbH ", **contact)
    await world.add("oe_contacts_contact", id=PERSON, first_name=" Åsa ", last_name="Öberg", **contact)
    await world.add("oe_contacts_contact", id=REGISTERED, company_name="  ", legal_name="Holz AG", **contact)
    await world.add("oe_contacts_contact", id=MAILED, primary_email="einkauf@example.org", **contact)
    await world.add("oe_contacts_contact", id=NAMELESS, **contact)


async def invoice(world: World, number: str, status: str, amount: str, **values: Any) -> None:
    row = {
        "project_id": world.projects["shared"],
        "invoice_direction": "payable",
        "invoice_number": number,
        "invoice_date": "2026-03-01",
        "currency_code": "EUR",
        "amount_subtotal": Decimal(amount),
        "tax_amount": Decimal("0"),
        "retention_amount": Decimal("0"),
        "amount_total": Decimal(amount),
        "status": status,
        **values,
    }
    await world.add("oe_finance_invoice", **row)


async def invoices(world: World) -> None:
    await invoice(world, "R-1", "approved", "100.10", purchase_order_id=FULL)
    await invoice(world, "R-2", "paid", "50", currency_code=" eur ", metadata=json.dumps({"po_id": FULL}))
    credit = json.dumps({"einvoice": {"type_code": "381"}})
    await invoice(world, "R-3", "approved", "25.05", purchase_order_id=FULL, metadata=credit)
    await invoice(world, "R-4", "sent", "7", purchase_order_id=FULL, currency_code="")
    await invoice(world, "R-5", "sent", "999", purchase_order_id=FULL, currency_code="USD")
    await invoice(world, "R-6", "draft", "999", purchase_order_id=FULL)
    await invoice(world, "R-7", "paid", "999", purchase_order_id=FULL, invoice_direction="receivable")


async def receipts(world: World, line: str) -> None:
    for at, (id, po, status) in enumerate(
        ((RECEIPT, FULL, "confirmed"), (BARE_RECEIPT, BARE, "draft"), (FOREIGN_RECEIPT, FOREIGN, "draft"))
    ):
        await world.add(
            "oe_procurement_goods_receipt",
            id=id,
            po_id=po,
            receipt_date="2026-03-10",
            status=status,
            delivery_note_number="LS-7" if at == 0 else None,
            notes="Zwei Paletten" if at == 0 else None,
            metadata='{"b": 2.50}',
            **when(at),
        )
    first = await world.add(
        "oe_procurement_gr_item",
        receipt_id=RECEIPT,
        po_item_id=line,
        quantity_ordered="10.00",
        quantity_received="7.5",
        quantity_rejected="0",
        serial_numbers='["S-1", "S-2"]',
    )
    await world.add(
        "oe_procurement_gr_item",
        receipt_id=RECEIPT,
        quantity_ordered="2",
        quantity_received="0",
        quantity_rejected="1.250",
        rejection_reason="nass",
    )
    for at, kind in enumerate(("mill_test", "ce")):
        await world.add(
            "oe_procurement_gr_cert",
            receipt_id=RECEIPT,
            gr_item_id=first,
            certificate_type=kind,
            certificate_number=f"Z-{at}",
            **when(2 - at),
        )


DRAFT_LINE, DRAFT_CERT = "b0b0b0b0-0000-4000-8000-000000000040", "b0b0b0b0-0000-4000-8000-000000000041"


async def draft_certificate(world: World) -> None:
    """A certificate on a receipt that is still a draft, so that it can be taken off."""
    await world.add(
        "oe_procurement_gr_item",
        id=DRAFT_LINE,
        receipt_id=BARE_RECEIPT,
        quantity_ordered="3.00",
        quantity_received="0",
        quantity_rejected="0.0",
    )
    await world.add(
        "oe_procurement_gr_cert",
        id=DRAFT_CERT,
        receipt_id=BARE_RECEIPT,
        gr_item_id=DRAFT_LINE,
        certificate_type="ce",
        certificate_number="Z-9",
    )


async def add_odd(world: World) -> None:
    """An amount only Python reads, added after the general cases of the routes have run."""
    await order(world, ODD, "company", "PO-001", 1, amount_total="1e3")


async def seed(world: World) -> None:
    await contacts(world)
    many = min(world.scale, 3000)
    await world.db.execute(_MANY, START, world.projects["shared"], many, PERSON)
    await world.db.execute(_LINES, START, world.projects["shared"])
    await order(
        world,
        FULL,
        "shared",
        "PO-9001",
        3,
        vendor_contact_id=COMPANY,
        po_type="blanket",
        issue_date="2026-03-05",
        delivery_date="2026-04-05",
        amount_subtotal="1000.00",
        tax_amount="190.00",
        amount_total="1190.00",
        tax_rate_pct="19",
        status="issued",
        payment_terms="30 Tage",
        notes='Süd "A"\n',
        created_by=world.people["ben"],
        metadata='{"supplier_name": "not shown", "n": 1.50}',
        retention_percent=Decimal("5"),
        retain_on_receipt=True,
        retainage_released_amount="10.5",
    )
    await order(world, BARE, "shared", "X-1", 2, metadata='{"supplier_name": "  Kiosk Süd  "}')
    for at, (vendor, released) in enumerate(
        ((PERSON, "0"), (REGISTERED, "1000"), (MAILED, ""), (NAMELESS, "0"), (UNKNOWN, "0"), ("", "0"))
    ):
        await order(
            world,
            ID.format(40 + at),
            "own",
            f"PO-{at:03}",
            at,
            vendor_contact_id=vendor,
            amount_total="0.03",
            retention_percent=Decimal("0.5"),
            retainage_released_amount=released,
        )
    await order(world, FOREIGN, "foreign", "PO-001", 1)
    await order(world, ARCHIVED, "archived", "PO-001", 1)

    await world.add(
        "oe_costmodel_cost_line",
        id=COST_LINE,
        project_id=world.projects["own"],
        code="03.10",
        boq_position_id=POSITION,
    )
    lines = []
    for at in (2, 1):
        lines.append(
            await world.add(
                "oe_procurement_po_item",
                po_id=FULL,
                description=f"Stahl {at}",
                quantity="10.00",
                unit="t",
                unit_rate="50.0000",
                amount="500.00",
                sort_order=at,
                cost_line_id=COST_LINE if at == 1 else None,
                requires_inspection=at == 1,
                **when(at),
            )
        )
    for at in range(3):
        await world.add(
            "oe_procurement_po_retainage_release",
            po_id=FULL,
            release_date=f"2026-0{at + 4}-01",
            release_amount=Decimal("3.5"),
            release_reason="Abnahme" if at == 0 else None,
            released_by_id=world.people["ben"] if at == 0 else None,
            **when(at),
        )
    await invoices(world)
    await receipts(world, lines[0])
    await draft_certificate(world)
    await rollups(world)
    await requisition_trail(world, lines)
    await changing(world)
    for table in TABLES:
        await world.db.execute(f"ANALYZE {table}")


REQUIRED, TRAIL_BILL, TRAIL_LINE = ID.format(80), ID.format(81), ID.format(82)


async def requisition_trail(world: World, order_lines: list[str]) -> None:
    """Requisitions of the shared project: their settings, what they hold, their feed and their orders."""
    shared = world.projects["shared"]
    ann, ben, lead = (world.people[name] for name in ("ann", "ben", "lead"))
    bands = {"currency": "EUR", "bands": [{"from_amount": "1000.00", "approvers": [lead], "roles": ["manager"]}]}
    await world.fill(
        "oe_procurement_project_settings",
        project_id=shared,
        order_owner="external",
        default_approval_chain=json.dumps([ann, ben, UNKNOWN]),
        approval_bands=json.dumps(bands),
    )
    await world.fill("oe_boq_boq", id=TRAIL_BILL, project_id=world.projects["mine"], name="trail")
    position = {"ordinal": "1.2", "description": "Wall", "unit": "m3"}
    await world.fill("oe_boq_position", id=REQUIRED, boq_id=TRAIL_BILL, **position)
    heads = (
        ("REQ-1", "submitted", None, (("t", "10.00", (("0:ST", "t", "2.50"), ("0:ST", " T", "1.2500"))),)),
        ("REQ-2", "draft", None, (("t", "1", (("0:ST", "t", "99"),)),)),
        ("REQ-3", "ordered", FULL, (("t", "7.5000", (("0:ST", "kg", "100"), ("1", None, "a lot"))),)),
    )
    for at, (number, status, po, items) in enumerate(heads):
        head = await world.fill(
            "oe_procurement_requisition",
            project_id=shared,
            req_number=number,
            status=status,
            title="Stahl" if po else None,
            po_id=po,
            **when(at),
        )
        for unit, quantity, sources in items:
            item = await world.fill(
                "oe_procurement_req_item",
                requisition_id=head,
                description=f"Bewehrung {number}",
                unit=unit,
                quantity_requested=quantity,
                quantity_ordered="0",
                sort_order=0,
            )
            for order_at, (key, of_unit, held) in enumerate(sources):
                await world.fill(
                    "oe_procurement_req_item_source",
                    item_id=item,
                    boq_position_id=REQUIRED,
                    resource_key=key,
                    unit=of_unit,
                    quantity=held,
                    sort_order=order_at,
                )
            if at != 1:
                await world.db.execute(
                    "UPDATE oe_procurement_po_item SET requisition_item_id = $2 WHERE id = $1",
                    order_lines[at // 2],
                    item,
                )
    for at, (event, moment) in enumerate((("created", START), ("submitted", START), ("edited", LATER))):
        await world.fill(
            "oe_procurement_req_change",
            id=ID.format(90 + at),
            project_id=shared,
            requisition_id=TRAIL_LINE,
            req_number="REQ-1" if at else None,
            event=event,
            status="draft",
            row_version=at + 1,
            actor_id=ann if at else None,
            payload=json.dumps({"z": 2.50, "a": "Grund", "lines": [{"quantity": "1.00"}]} if at else {}),
            created_at=moment,
        )


async def rollups(world: World) -> None:
    """Orders against cost lines and a schedule, in a project of their own."""
    mine = world.projects["mine"]
    bare_line = ID.format(33)
    await world.add("oe_costmodel_cost_line", id=ID.format(32), project_id=mine, code="1", boq_position_id=UNKNOWN)
    await world.add("oe_costmodel_cost_line", id=bare_line, project_id=mine, code="2")
    for at, status in enumerate(["issued", "draft", "cancelled"]):
        await order(world, ID.format(50 + at), "mine", f"PO-{at}", at, status=status)
        for line, quantity, amount in ((ID.format(32), "2.5", "100.005"), (bare_line, "3", ""), (None, "1", "9")):
            await world.add(
                "oe_procurement_po_item",
                po_id=ID.format(50 + at),
                description="Beton",
                quantity=quantity,
                unit_rate="1",
                amount=amount,
                cost_line_id=line,
                sort_order=0,
                **when(at),
            )
    promised = ((COMPANY, "2026-03-10"), (COMPANY, ""), (None, "2026-03-01"), (PERSON, "2026-03-20"))
    for at, (vendor, delivery) in enumerate(promised):
        po = ID.format(60 + at)
        await order(world, po, "mine", f"LF-{at}", at, vendor_contact_id=vendor, delivery_date=delivery)
        for day, got, rejected in (("2026-03-10", "10", "0"), ("2026-03-15", "10", "1.5")):
            receipt = await world.add(
                "oe_procurement_goods_receipt",
                po_id=po,
                receipt_date=day,
                status="confirmed",
                metadata="{}",
                **when(at),
            )
            await world.add(
                "oe_procurement_gr_item",
                receipt_id=receipt,
                quantity_ordered="10",
                quantity_received=got,
                quantity_rejected=rejected,
                serial_numbers="[]",
            )
    schedule = await world.add(
        "oe_schedule_schedule", project_id=mine, name="Bauzeitenplan Süd", description="", status="draft"
    )
    for name, start, end in (
        ("Rohbau", "2026-03-01T00:00:00", "2026-05-01T00:00:00"),
        ("Aushub", "2026-02-01", ""),
        ("Dach", "2026-06-01", "2026-07-01"),
    ):
        await world.add(
            "oe_schedule_activity",
            schedule_id=schedule,
            name=name,
            wbs_code=name,
            start_date=start,
            end_date=end,
            activity_type="task",
            description="",
            duration_days=1,
            progress_pct="0",
            status="not_started",
            color="#000000",
            sort_order=0,
        )


async def line(world: World, order: str, id: str | None = None, **values: Any) -> None:
    row = {
        "po_id": order,
        "description": "Kies",
        "quantity": "10",
        "unit": "t",
        "unit_rate": "12.5",
        "amount": "125.00",
        "sort_order": 0,
        "requires_inspection": False,
        **when(-9000),
        **values,
    }
    await world.add("oe_procurement_po_item", **({"id": id} if id else {}), **row)


async def requisition(world: World, id: str, status: str, project: str = "shared", **values: Any) -> None:
    row = {
        "id": id,
        "project_id": world.projects[project],
        "req_number": f"MR-{id[-2:]}",
        "status": status,
        "title": "Kies für Süd",
        "lead_time_days": 5,
        "requester_id": world.people["ben"],
        "row_version": 1,
        "metadata": "{}",
        **when(-9000),
        **values,
    }
    await world.add("oe_procurement_requisition", **row)
    if id in LINE:
        await world.add(
            "oe_procurement_req_item",
            id=LINE[id],
            requisition_id=id,
            description="Kies",
            unit="t",
            quantity_requested="10",
            quantity_ordered="10" if status == "ordered" else "0",
            quantity_received="0",
            quantity_consumed="0",
            unit_cost=Decimal("12.5"),
            extended_cost=Decimal("125"),
            currency_code="EUR",
            sort_order=0,
            **when(-9000),
        )


async def changing(world: World) -> None:
    """Records for the writes. They are older than everything the lists show first."""
    sums = {"amount_subtotal": "125.00", "tax_amount": "23.75", "amount_total": "148.75", "tax_rate_pct": "19"}
    held = {"retention_percent": Decimal("5"), "retainage_released_amount": "0"}
    for at, (id, status) in enumerate(
        (
            (DRAFT, "draft"),
            (EMPTY_ORDER, "draft"),
            (APPROVED, "approved"),
            (ISSUED, "issued"),
            (RECEIVED, "partially_received"),
            (CANCELLED, "cancelled"),
            (COMPLETE, "completed"),
        )
    ):
        values = {**sums, **held, "vendor_contact_id": REGISTERED, "metadata": '{"n": 1.50}'}
        await order(world, id, "shared", f"W-{at}", at - 9000, status=status, **values)
        if id in LINE:
            await line(world, id, LINE[id], requisition_item_id=LINE[ORDERED] if id == APPROVED else None)
    receipt = await world.add(
        "oe_procurement_goods_receipt",
        po_id=RECEIVED,
        receipt_date="2026-02-10",
        status="rejected",
        metadata="{}",
        **when(-9000),
    )
    await world.add(
        "oe_procurement_gr_item",
        receipt_id=receipt,
        po_item_id=LINE[RECEIVED],
        quantity_ordered="10",
        quantity_received="4",
        quantity_rejected="0",
    )
    await requisition(world, REQ, "draft")
    waiting = {"submitted_by": world.people["ben"], "approval_chain": json.dumps([world.people["ann"], "role:manager"])}
    await requisition(world, WAITING, "submitted", approval_step=0, **waiting)
    for_role = {**waiting, "approval_chain": json.dumps(["role:manager"])}
    await requisition(world, FOR_ROLE, "submitted", approval_step=0, **for_role)
    await requisition(world, READY, "approved")
    await requisition(world, ELSEWHERE, "approved", order_owner="external")
    await requisition(world, ORDERED, "ordered", po_id=APPROVED)
    await requisition(world, NO_LINES, "draft")
    await requisition(world, FOREIGN_REQ, "draft", "foreign")


def items(wanted: int):  # noqa: ANN201
    return lambda body: len(body["items"]) == wanted


def full(body: dict[str, Any]) -> bool:
    figures = ("vendor_name", "retainage_amount", "retainage_held", "invoiced_net", "invoice_count")
    return [body[name] for name in figures] == ["Stahl_100% GmbH", "59.5000", "49.0000", "132.05", 4]


LIST = ROOT + "/?project_id="
NEXT = ROOT + "/next-number/?project_id="
GOODS = ROOT + "/goods-receipts/"
EMPTY = [
    Case("no orders", LIST + "{shared}", check=lambda body: body["total"] == 0 and body["limit"] == 50),
    Case("the first number", NEXT + "{shared}", check=lambda body: body == {"po_number": "PO-001"}),
    Case("no receipts", GOODS + "?project_id={shared}", check=items(0)),
]
CASES = [
    Case(
        "deliveries",
        ROOT + "/delivery-performance/?project_id={mine}",
        check=lambda body: body["overall"]["total_receipts"] == 8,
    ),
    Case("deliveries of the shared project", ROOT + "/delivery-performance/?project_id={shared}"),
    Case(
        "deliveries of nothing",
        ROOT + "/delivery-performance/?project_id={company}",
        who="lead",
        check=lambda body: body["suppliers"] == [],
    ),
    Case(
        "deliveries of a foreign project",
        ROOT + "/delivery-performance/?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case("deliveries, no project", ROOT + "/delivery-performance/", expect=422, by="python"),
    Case(
        "deliveries, a role without the permission",
        ROOT + "/delivery-performance/?project_id={mine}",
        who="nobody",
        expect=403,
    ),
    Case(
        "committed by position", ROOT + "/project/{mine}/committed-by-position/", check=lambda body: body["total"] == 2
    ),
    Case("committed, a page", ROOT + "/project/{mine}/committed-by-position/?offset=1&limit=1", check=items(1)),
    Case("committed, the shared project", ROOT + "/project/{shared}/committed-by-position/", check=items(1)),
    Case("committed of nothing", ROOT + "/project/{company}/committed-by-position/", who="lead", check=items(0)),
    Case(
        "committed, too many at once",
        ROOT + "/project/{mine}/committed-by-position/?limit=501",
        expect=422,
        by="python",
    ),
    Case(
        "committed of a foreign project", ROOT + "/project/{foreign}/committed-by-position/", who="stranger", expect=404
    ),
    Case("committed, no sign-in", ROOT + "/project/{mine}/committed-by-position/", who=None, expect=401),
    Case(
        "activities",
        ROOT + "/requisitions/schedule-activities?project_id={mine}",
        check=lambda body: (
            [r["name"] for r in body["items"] if r["schedule_name"] == "Bauzeitenplan Süd"]
            == ["Aushub", "Rohbau", "Dach"]
        ),
    ),
    Case(
        "activities, a page",
        ROOT + "/requisitions/schedule-activities?project_id={mine}&offset=1&limit=1",
        check=items(1),
    ),
    Case(
        "activities of nothing",
        ROOT + "/requisitions/schedule-activities?project_id={company}",
        who="lead",
        check=items(0),
    ),
    Case(
        "activities of a foreign project",
        ROOT + "/requisitions/schedule-activities?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case(
        "activities, a role without the permission",
        ROOT + "/requisitions/schedule-activities?project_id={mine}",
        who="nobody",
        expect=403,
    ),
    Case("the register", LIST + "{shared}", check=items(50)),
    Case("the register, German", LIST + "{shared}", headers={"Accept-Language": "de"}),
    Case("the largest page", LIST + "{shared}&limit=100", check=items(100)),
    Case("a page", LIST + "{shared}&limit=6&offset=2", check=items(6)),
    Case("a page after the end", LIST + "{shared}&offset=1000000", check=items(0)),
    Case("by status", LIST + "{shared}&status=issued"),
    Case("by an empty status", LIST + "{shared}&status=", check=items(0)),
    Case("by vendor", LIST + "{shared}&vendor_contact_id=" + COMPANY, check=items(1)),
    Case("search by number", LIST + "{shared}&search=po-900", check=items(1)),
    Case("search by company", LIST + "{shared}&search=stahl_100%25", check=items(1)),
    Case("search by surname", LIST + "{shared}&search=%C3%B6berg&limit=5", check=items(5)),
    Case("search of blanks", LIST + "{shared}&search=%20%20", check=items(50)),
    Case("search that finds nothing", LIST + "{shared}&search=%5C", check=items(0)),
    Case("search too long", LIST + "{shared}&search=" + "a" * 101, expect=422, by="python"),
    *(
        Case(f"the register with {query}", f"{LIST}{{shared}}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=101", "offset=-1", "limit=x")
    ),
    Case("orders of no project", ROOT + "/", expect=422, by="python"),
    Case("vendors in every form", LIST + "{own}", who="lead", check=items(6)),
    Case("an odd amount", LIST + "{company}", who="lead", expect=0, by="python", before=add_odd),
    Case("a full order", f"{ROOT}/{FULL}", check=full),
    Case("a bare order", f"{ROOT}/{BARE}", check=lambda body: body["vendor_name"] == "Kiosk Süd"),
    Case("unknown order", f"{ROOT}/{UNKNOWN}", expect=404),
    Case("foreign order", f"{ROOT}/{FOREIGN}", who="stranger", expect=404),
    Case("foreign order, administrator", f"{ROOT}/{FOREIGN}", who="admin"),
    Case("order of an archived project", f"{ROOT}/{ARCHIVED}", who="lead"),
    Case("order id that is none", f"{ROOT}/nothing", expect=0, by="python"),
    Case("next number", NEXT + "{shared}", check=lambda body: body == {"po_number": "PO-9002"}),
    Case("next number after other forms", NEXT + "{own}", who="lead"),
    Case("releases", f"{ROOT}/{FULL}/retainage-releases/", check=items(3)),
    Case("releases, a page", f"{ROOT}/{FULL}/retainage-releases/?limit=1&offset=1", check=items(1)),
    Case("no releases", f"{ROOT}/{BARE}/retainage-releases/", check=items(0)),
    Case("releases with a bad page", f"{ROOT}/{FULL}/retainage-releases/?limit=501", expect=422, by="python"),
    Case("releases of an unknown order", f"{ROOT}/{UNKNOWN}/retainage-releases/", expect=404),
    Case("releases of a foreign order", f"{ROOT}/{FOREIGN}/retainage-releases/", who="stranger", expect=404),
    Case("receipts of a project", GOODS + "?project_id={shared}", check=items(3)),
    Case("receipts of an order", GOODS + "?po_id=" + FULL, check=items(1)),
    Case("receipts, the project wins", GOODS + "?project_id={shared}&po_id=" + FOREIGN, check=items(3)),
    Case("receipts by status", GOODS + "?project_id={shared}&status=confirmed", check=items(1)),
    Case("receipts, a page", GOODS + "?project_id={shared}&limit=1&offset=1", check=items(1)),
    Case("receipts of nothing", GOODS, expect=0, by="python"),
    Case("receipts of an unknown order", GOODS + "?po_id=" + UNKNOWN, expect=404),
    Case("receipts of a foreign order", GOODS + "?po_id=" + FOREIGN, who="stranger", expect=404),
    Case("receipts of a foreign project", GOODS + "?project_id={foreign}", who="stranger", expect=404),
    Case("receipts of a project that is none", GOODS + "?project_id=nothing", expect=422, by="python"),
    Case("receipts with a bad page", GOODS + "?project_id={shared}&limit=101", expect=422, by="python"),
]
TYPES = ROOT + "/certificate-types/"
CASES += [
    Case("certificate types", TYPES, check=lambda body: len(body) > 3 and "rank" in body[0]),
    Case("certificate types, German", TYPES, headers={"Accept-Language": "de"}),
    Case("certificate types without the permission", TYPES, who="nobody", expect=403),
]

STATS = ROOT + "/stats/?project_id="

CASES += [
    Case("figures of the shared project", STATS + "{shared}", check=lambda body: body["total_pos"] > 0),
    Case("figures of a project without", STATS + "{own}", who="lead"),
    Case("figures with an amount in another notation", STATS + "{company}", who="lead", by="python"),
    Case("figures of a foreign project", STATS + "{foreign}", who="stranger", expect=404),
    Case("figures of no project", ROOT + "/stats/", expect=422, by="python"),
]

OF_DRAFT = f"{GOODS}{BARE_RECEIPT}/certificates/"
TAKEN = {"DELETE oe_procurement_gr_cert": 1}


def take_off(name: str, path: str, expect: int = 200, who: str = "ann", **how: Any) -> Case:
    how.setdefault("leaves", TAKEN if expect == 200 else {})
    how.setdefault("by", "rust" if expect == 200 else "python")
    return Case(name, path, method="DELETE", who=who, expect=expect, **how)


CASES += [
    take_off("certificate taken off", OF_DRAFT + DRAFT_CERT + "/"),
    take_off("certificate taken off twice", OF_DRAFT + DRAFT_CERT + "/", by="rust", leaves=TAKEN, again=404),
    take_off(
        "certificate taken off at once",
        OF_DRAFT + DRAFT_CERT + "/",
        by="rust",
        leaves=TAKEN,
        together=3,
        statuses=(200, 404),
    ),
    take_off("certificate of another receipt", OF_DRAFT + UNKNOWN + "/", 404),
    take_off("certificate of a confirmed receipt", f"{GOODS}{RECEIPT}/certificates/{DRAFT_CERT}/", 409),
    take_off("certificate of no receipt", f"{GOODS}{UNKNOWN}/certificates/{DRAFT_CERT}/", 404),
    take_off(
        "certificate of a foreign receipt",
        f"{GOODS}{FOREIGN_RECEIPT}/certificates/{DRAFT_CERT}/",
        404,
        who="stranger",
        by="rust",
    ),
    take_off("certificate taken off by a viewer", OF_DRAFT + DRAFT_CERT + "/", 403, who="viewer"),
]

REQUISITIONS = ROOT + "/requisitions/"
SETTINGS = REQUISITIONS + "settings?project_id="
COVERAGE = REQUISITIONS + "coverage?project_id="
FEED = REQUISITIONS + "feed"
OF_SHARED = FEED + "?project_id={shared}"
AT_POSITION = REQUISITIONS + "trace/position/"
AT_ORDER = REQUISITIONS + "trace/purchase-order/"
MOMENTS = {FEED: "settled_before"}


def cursor(moment: datetime, row: str) -> str:
    return base64.urlsafe_b64encode(f"{moment.isoformat()}|{row}".encode()).decode().rstrip("=")


CASES += [
    Case("requisition settings", SETTINGS + "{shared}", check=lambda body: len(body["default_approvers"]) == 3),
    Case("requisition settings never set", SETTINGS + "{own}", who="lead", check=lambda b: b["order_owner"] == "ocerp"),
    Case("settings of a foreign project", SETTINGS + "{foreign}", who="stranger", expect=404),
    Case("settings without the permission", SETTINGS + "{shared}", who="nobody", expect=403),
    Case(
        "coverage",
        COVERAGE + "{shared}",
        check=lambda body: [row["covered_quantity"] for row in body["sources"]] == ["100", "3.7500", "0"],
    ),
    Case("coverage of a project without", COVERAGE + "{own}", who="lead", check=lambda body: body["sources"] == []),
    Case("coverage of a foreign project", COVERAGE + "{foreign}", who="stranger", expect=404),
    Case("coverage without the permission", COVERAGE + "{shared}", who="nobody", expect=403),
    Case("the feed", OF_SHARED, check=lambda body: len(body["items"]) == 3 and not body["has_more"]),
    Case("the feed, a page", OF_SHARED + "&limit=1", check=lambda body: body["has_more"]),
    Case("the feed after the first", OF_SHARED + "&after=" + cursor(START, ID.format(90)), check=items(2)),
    Case("the feed after a fraction", OF_SHARED + "&after=" + cursor(LATER, ID.format(92)), check=items(0)),
    Case("the feed of one requisition", OF_SHARED + "&requisition_id=" + TRAIL_LINE, check=items(3)),
    Case("the feed of another requisition", OF_SHARED + "&requisition_id=" + UNKNOWN, check=items(0)),
    Case("the feed with an empty cursor", OF_SHARED + "&after=&settle_seconds=30", check=items(3)),
    Case("an empty feed", FEED + "?project_id={own}", who="lead", check=lambda body: body["next_cursor"] is None),
    Case("a cursor nobody issued", OF_SHARED + "&after=abc", expect=422, by="python"),
    Case("the feed with a page too large", OF_SHARED + "&limit=501", expect=422, by="python"),
    Case("the feed settled for too long", OF_SHARED + "&settle_seconds=601", expect=422, by="python"),
    Case("the feed of a foreign project", FEED + "?project_id={foreign}", who="stranger", expect=404),
    Case("the feed without the permission", OF_SHARED, who="nobody", expect=403),
    Case("what a position became", AT_POSITION + REQUIRED + "?project_id={shared}", check=items(5)),
    Case("a position nothing was asked for", AT_POSITION + UNKNOWN + "?project_id={shared}", check=items(0)),
    Case("a position, another project", AT_POSITION + REQUIRED + "?project_id={own}", who="lead", check=items(0)),
    Case(
        "a position of a foreign project",
        AT_POSITION + REQUIRED + "?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case(
        "where an order came from",
        AT_ORDER + FULL,
        check=lambda body: len(body["requisitions"]) == 2 and len(body["lines"]) == 2,
    ),
    Case("an order without requisitions", AT_ORDER + BARE, check=lambda body: body["requisitions"] == []),
    Case("the trace of an unknown order", AT_ORDER + UNKNOWN, expect=404),
    Case("the trace of a foreign order", AT_ORDER + FOREIGN, who="stranger", expect=404),
    Case("an order traced without the permission", AT_ORDER + FULL, who="nobody", expect=403),
]


def heard(events: int) -> dict[str, int]:
    """The deliveries of the webhook that the events of a change leave."""
    return {"INSERT oe_integrations_delivery": events, "UPDATE oe_integrations_delivery": events}


ORDER, ORDER_LINE = "oe_procurement_po", "oe_procurement_po_item"
EVENT_LOG = {"INSERT oe_activity_log": 1}
#: A decision on an order has a line of history of its own, beside the one of its event.
LOGGED = {f"UPDATE {ORDER}": 1, "INSERT oe_activity_log": 2, **heard(1)}
STEPPED = {
    "UPDATE oe_procurement_requisition": 1,
    "INSERT oe_procurement_req_change": 1,
    **EVENT_LOG,
    **heard(1),
}
#: What the validation report of a refusal draws: its id and the time it took.
DRAWN = r'(?<="id":")[0-9a-f-]{36}(?=","status")|(?<="duration_ms":)[0-9.e-]+'
GERMAN = {"Accept-Language": "de"}


def one(name: str, method: str, path: str, expect: int, body: Any = None, **how: Any) -> Case:
    if expect >= 400:
        how.setdefault("leaves", {})
    return Case(name, f"{ROOT}/{path}", method=method, expect=expect, body=body, **{"who": "manager", **how})


def act(verb: str, name: str, of: str, expect: int = 200, body: Any = None, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", LOGGED)
    return one(f"{verb}: {name}", "POST", f"{of}/{verb}/", expect, body, **how)


def raised(name: str, body: dict[str, Any] | None = None, expect: int = 201, **how: Any) -> Case:
    body = {"project_id": "{shared}", **(body or {})}
    if expect == 201:
        lines = len(body.get("items", []))
        how.setdefault(
            "leaves",
            {f"INSERT {ORDER}": 1, **({f"INSERT {ORDER_LINE}": lines} if lines else {}), **EVENT_LOG, **heard(1)},
        )
    return one(f"raised: {name}", "POST", "", expect, body, **how)


def edit(name: str, body: Any, of: str = DRAFT, expect: int = 200, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", {f"UPDATE {ORDER}": 1, **EVENT_LOG, **heard(1)})
    return one(f"edit: {name}", "PATCH", of, expect, body, **how)


def receive(name: str, body: dict[str, Any] | None = None, expect: int = 201, **how: Any) -> Case:
    body = {"po_id": ISSUED, "receipt_date": "2026-03-01", **(body or {})}
    if expect == 201:
        how.setdefault("leaves", None)
    return one(f"receive: {name}", "POST", "goods-receipts/", expect, body, **how)


def need(verb: str, name: str, of: str, expect: int = 200, body: Any = None, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", STEPPED)
    return one(f"requisition, {verb}: {name}", "POST", f"requisitions/{of}/{verb}", expect, body, **how)


KIES = {"description": " Kies ", "quantity": "3", "unit": "t", "unit_rate": "10.005"}
SAND = {"description": "Sand", "quantity": "2.50", "unit_rate": "0.1", "amount": "99", "sort_order": 7,
        "wbs_id": "01", "cost_category": "material", "requires_inspection": True}  # fmt: skip
EVERYTHING = {
    "vendor_contact_id": REGISTERED, "po_number": " Z-77 ", "po_type": "blanket", "issue_date": "2026-03-01",
    "delivery_date": "2026-04-01", "currency_code": "JPY", "amount_subtotal": "1005", "tax_amount": "3",
    "amount_total": "9", "tax_rate_pct": "10", "payment_terms": " 30 Tage ", "delivery_address": "Süd 1",
    "notes": "", "metadata": {"b": 1, "a": {"z": None}}, "invoice_tolerance_pct": "", "invoice_tolerance_abs": "5",
}  # fmt: skip
REPLACED = {f"UPDATE {ORDER}": 1, f"DELETE {ORDER_LINE}": 1, f"INSERT {ORDER_LINE}": 2, **EVENT_LOG, **heard(1)}


def due(line: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"items": [{"po_item_id": LINE[ISSUED], "quantity_ordered": "10", **line}], **more}


CASES += [
    raised("no more than a project"),
    raised("everything", EVERYTHING, check=lambda b: (b["tax_amount"], b["amount_total"]) == ("101", "1106")),
    raised("two lines", {"items": [KIES, SAND]}, check=lambda b: b["amount_subtotal"] == "30.27"),
    raised("a tax without a rate", {"items": [KIES], "tax_amount": "1.5"}, check=lambda b: b["tax_rate_pct"] is None),
    raised("against a cost line", {"project_id": "{mine}", "items": [{**KIES, "cost_line_id": ID.format(33)}]}, who="admin"),
    raised("against a foreign cost line", {"items": [{**KIES, "cost_line_id": COST_LINE}]}, 404),
    raised("against an unknown budget line", {"items": [{**KIES, "budget_line_id": UNKNOWN}]}, 422),
    raised("against an unknown position", {"items": [{**KIES, "boq_position_id": UNKNOWN}]}, 404, by="python"),
    raised("for a requisition line", {"items": [{**KIES, "requisition_item_id": LINE[READY]}]}, 422),
    raised("approved at once", {"status": "approved"}, 400),
    raised("a number that is taken", {"po_number": "W-0"}, 409, by="python", leaves=None),
    raised("a negative rate", {"items": [{**KIES, "unit_rate": "-1"}]}, 422, by="python"),
    raised("an unknown certificate", {"items": [{**KIES, "required_certificate_type": "none"}]}, 422, by="python"),
    raised("in a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    raised("by a viewer", expect=403, who="viewer"),
    edit("notes", {"notes": " neu ", "metadata": {"c": 1}}, check=lambda b: b["metadata"] == {"n": 1.5, "c": 1}),
    edit("nothing", {}, leaves={**EVENT_LOG, **heard(1)}),
    edit("everything", {**EVERYTHING, "po_type": "standard"}),
    edit("a new subtotal under the rate", {"amount_subtotal": "200"}, check=lambda b: b["amount_total"] == "238.00"),
    edit("a tax of its own", {"tax_amount": "7"}, check=lambda b: b["tax_rate_pct"] is None),
    edit("no rate", {"tax_rate_pct": None}),
    edit("other lines", {"items": [KIES, SAND]}, leaves=REPLACED,
         check=lambda b: b["amount_subtotal"] == "30.27"),
    edit("no lines", {"items": []}, leaves=None),
    edit("lines of an approved order, back to draft", {"items": [KIES], "status": "draft"}, APPROVED, leaves=None),
    edit("back to draft", {"status": "draft"}, APPROVED, leaves={**LOGGED, **heard(2)}),
    edit("approved", {"status": "approved"}, leaves={**LOGGED, "INSERT oe_activity_log": 3, **heard(2)}),
    edit("approved without lines", {"status": "approved"}, EMPTY_ORDER, 422, by="python", random=DRAWN),
    edit("cancelled", {"status": "cancelled"}, ISSUED, leaves={**LOGGED, **heard(2)}),
    edit("cancelled with receipts", {"status": "cancelled"}, RECEIVED, 409),
    edit("issued", {"status": "issued"}, APPROVED, 409),
    edit("issued at once", {"status": "issued"}, DRAFT, 400),
    edit("reopened when complete", {"status": "draft"}, COMPLETE, 400),
    edit("a status that is none", {"status": "gone"}, expect=400),
    edit("the date of an approved order", {"delivery_date": "2026-05-01"}, APPROVED, leaves=None),
    edit("the same amounts", {"amount_subtotal": "125", "currency_code": "eur"}, ISSUED),
    edit("amounts of an issued order", {"amount_subtotal": "1", "vendor_contact_id": None}, ISSUED, 409),
    edit("currency of a cancelled order", {"currency_code": "USD"}, CANCELLED, 409),
    edit("lines with receipts", {"items": [KIES]}, RECEIVED, 409),
    edit("lines of an issued order", {"items": [KIES]}, ISSUED, 409, by="python"),
    edit("a line of another requisition", {"items": [{**KIES, "requisition_item_id": LINE[READY]}]}, expect=422),
    edit("the number of an issued order", {"po_number": "N"}, ISSUED, 409, by="python"),
    edit("a number that is taken", {"po_number": "W-1"}, expect=409, by="python", leaves=None),
    edit("the number it has", {"po_number": "W-0"}, leaves={**EVENT_LOG, **heard(1)}),
    edit("a taken number and no status", {"po_number": "W-1", "status": "gone"}, expect=409, by="python", leaves=None),
    edit("a null currency", {"currency_code": None}, expect=0, by="python", leaves=None),
    edit("a bad date", {"issue_date": "2026/01/01"}, expect=422, by="python"),
    edit("foreign", {"notes": "x"}, FOREIGN, 404, who="stranger"),
    edit("unknown", {"notes": "x"}, UNKNOWN, 404),
    edit("by a viewer", {"notes": "x"}, expect=403, who="viewer"),
    edit("four at once", {"notes": "x"}, together=4, leaves=None),
    act("approve", "a draft", DRAFT, check=lambda b: b["status"] == "approved"),
    act("approve", "again", APPROVED, leaves={}),
    act("approve", "one that is out", ISSUED, 409),
    act("approve", "without lines", EMPTY_ORDER, 422, by="python", random=DRAWN),
    act("approve", "foreign", FOREIGN, 404),
    act("approve", "by an editor", DRAFT, 403, who="ann"),
    act("issue", "an approved order", APPROVED, check=lambda b: b["vendor_warnings"] == []),
    act("issue", "a draft", DRAFT, 409),
    act("issue", "twice", APPROVED, again=409, leaves=None),
    act("issue", "unknown", UNKNOWN, 404),
    act("cancel", "a draft", DRAFT, body={}),
    act("cancel", "with a requisition", APPROVED, body={"reason": " zu spät "}, leaves=None,
        check=lambda b: b["metadata"]["cancellation"]["reason"] == "zu spät"),
    act("cancel", "with receipts", RECEIVED, 409, {}),
    act("cancel", "again", CANCELLED, 409, {}),
    act("cancel", "a complete order", COMPLETE, 409, {}),
    act("cancel", "foreign", FOREIGN, 404, {}),
    act("cancel", "by a viewer", DRAFT, 403, {}, who="viewer"),
    act("release-retainage", "a part", ISSUED, 201, {"amount": "2.5", "reason": " Abnahme "},
        leaves={**LOGGED, "INSERT oe_procurement_po_retainage_release": 1},
        check=lambda b: b["release_amount"] == "2.5000"),
    act("release-retainage", "all of it", ISSUED, 201, {"amount": "7.4375"}, leaves=None),
    act("release-retainage", "too much", ISSUED, 400, {"amount": "7.4376"}),
    act("release-retainage", "nothing", ISSUED, 422, {"amount": "0"}, by="python"),
    act("release-retainage", "of a draft", DRAFT, 409, {"amount": "1"}),
    act("release-retainage", "foreign", FOREIGN, 404, {"amount": "1"}),
    act("release-retainage", "by an editor", ISSUED, 403, {"amount": "1"}, who="ann"),
    one("deleted", "DELETE", DRAFT, 204, leaves=None),
    one("deleted twice", "DELETE", EMPTY_ORDER, 204, again=404, leaves=None),
    one("deleted, approved", "DELETE", APPROVED, 409),
    one("deleted, foreign", "DELETE", FOREIGN, 404),
    one("deleted, unknown", "DELETE", UNKNOWN, 404),
    receive("no lines"),
    receive("a part, with papers", due(
        {"quantity_received": "4", "quantity_rejected": "0.5", "rejection_reason": "nass", "batch_lot": "B1",
         "serial_numbers": ["1", "2"], "certificates": [{"certificate_type": "en10204_3_1", "certificate_number": "Z"}]},
        delivery_note_number="LS-1", notes="Tor 3", metadata={"a": 1})),
    receive("more than ordered", due({"quantity_received": "10.01"}), 400),
    receive("just within the tolerance", due({"quantity_received": "10.001"})),
    receive("a line of another order", {"items": [{"po_item_id": LINE[DRAFT]}]}, 400),
    receive("a paper that is none", due({"certificates": [{"certificate_type": "en10204_3_1", "document_id": UNKNOWN}]}), 422),
    receive("more rejected than received", due({"quantity_rejected": "1"}), 422, by="python"),
    receive("the same serial number twice", due({"quantity_received": "4", "serial_numbers": ["1", "1"]}), 422,
            by="python"),
    receive("confirmed at once", {"status": "confirmed"}, 400),
    receive("for a draft", {"po_id": DRAFT}, 400),
    receive("for a foreign order", {"po_id": FOREIGN}, 404),
    receive("by a viewer", expect=403, who="viewer"),
    need("submit", "a draft", REQ, who="ben"),
    need("submit", "again", WAITING, leaves={}, who="ben"),
    need("submit", "without lines", NO_LINES, 422),
    need("submit", "one that is approved", READY, 409),
    need("submit", "foreign", FOREIGN_REQ, 404),
    need("submit", "by a viewer", REQ, 403, who="viewer"),
    need("withdraw", "by its author", WAITING, who="ben"),
    need("withdraw", "a draft", REQ, 0, who="ben", leaves=None),
    need("cancel", "a draft", REQ, body={"reason": " nicht nötig "}),
    need("cancel", "by an unknown id", UNKNOWN, 404, {}),
    need("approve", "out of turn", WAITING, 0, {}, leaves=None),
    need("approve", "by the role it waits for", FOR_ROLE, body={}, leaves=None),
    need("approve", "a draft", REQ, 409, {}),
    need("approve", "by a viewer", WAITING, 403, {}, who="viewer"),
    need("reject", "without a reason", WAITING, 422, {}, by="python"),
    need("reject", "out of turn", WAITING, 0, {"comment": "nein"}, leaves=None),
    need("external-orders", "an order elsewhere", ELSEWHERE, body=REPORT, leaves=None),
    need("external-orders", "ordered here", READY, 409, REPORT),
    need("external-orders", "for a draft", REQ, 0, REPORT, leaves=None),
    need("external-orders", "foreign", FOREIGN_REQ, 404, REPORT),
]  # fmt: skip

# Python takes these without a body.
OPTIONAL_BODY = [
    "POST /api/v1/procurement/requisitions/{requisition_id}/cancel",
    "POST /api/v1/procurement/requisitions/{requisition_id}/approve",
]
