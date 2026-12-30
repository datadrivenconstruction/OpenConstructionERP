"""Haul tickets: the register, one ticket with its findings, totals, expected deliveries, invoices, rates."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_haul_tickets_ticket",
    "oe_haul_tickets_invoice",
    "oe_haul_tickets_rate",
    "oe_haul_tickets_material",
    "oe_haul_tickets_settings",
    "oe_site_logistics_delivery",
]
ROOT = "/api/v1/haul-tickets"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
DAY = date(2026, 3, 4)
ID = "c0c0c0c0-0000-4000-8000-0000000000{:02}"
FULL, BARE, WRONG, REJECTED, TWIN, OWN_TRUCK, FOREIGN, ARCHIVED = (ID.format(i) for i in range(8))
INVOICE, BARE_INVOICE, FOREIGN_INVOICE = (ID.format(i) for i in range(10, 13))
UNKNOWN = ID.format(99)
TICKETS = ROOT + "/projects/{project_id}/tickets"
SCAN = ROOT + "/projects/{project_id}/scan"
EXPECTED = ROOT + "/projects/{project_id}/expected"
SUMMARY = ROOT + "/projects/{project_id}/summary"

BASE = {
    ROOT + "/tickets/{ticket_id}": f"{ROOT}/tickets/{FULL}",
    ROOT + "/invoices/{invoice_id}": f"{ROOT}/invoices/{INVOICE}",
}
QUERY = {SCAN: "?code=TRUCK:HD-AB%20123", EXPECTED: "?day=2026-03-04"}

_MANY = """
    INSERT INTO oe_haul_tickets_ticket (id, created_at, updated_at, project_id, ticket_number, haul_type, direction,
        ticket_date, origin, origin_kind, destination, destination_kind, material_code, material_name, unit, net_t,
        loads, quantity, truck_source, haulier_name, plate, driver_name, rate_basis, currency, amount, cost_code,
        status, reject_reason, receiver_name, photos, waste_code, waste_catalogue, hazardous, receiving_facility,
        facility_permit_ref, qr_token, source, notes, metadata)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2, 'N' || lpad(i::text, 5, '0'),
        CASE i % 3 WHEN 0 THEN 'earthworks' WHEN 1 THEN 'aggregates' ELSE 'waste' END, 'inbound',
        date '2026-01-01' + i % 40, 'pit', 'quarry', 'site', 'site', CASE WHEN i % 5 = 0 THEN '' ELSE 'gravel' END,
        'Gravel ' || (i % 4), 't', CASE WHEN i % 7 = 0 THEN NULL ELSE (i % 9)::numeric / 4 END, 1 + i % 3,
        (i % 9)::numeric / 4, CASE i % 2 WHEN 0 THEN 'own' ELSE 'hired' END,
        CASE i % 4 WHEN 0 THEN '' WHEN 1 THEN 'Öztürk Transporte' WHEN 2 THEN 'abc Haulage' ELSE 'Zed' END,
        'P-' || (i % 25), '', 't', 'EUR', (i % 100)::numeric / 8, '',
        CASE i % 6 WHEN 0 THEN 'rejected' WHEN 1 THEN 'verified' WHEN 2 THEN 'invoiced' ELSE 'issued' END,
        '', '', '[]', '', '', false, '', '', 'tok-many-' || i, 'manual', '', '{}'
      FROM generate_series(1, $3::int) AS i"""


def ticket(world: World, id: str, project: str, at: int, **values: Any) -> dict[str, Any]:
    row = {
        "id": id,
        "project_id": world.projects[project],
        "created_at": START + timedelta(days=30, minutes=at),
        "updated_at": START,
        "ticket_date": DAY,
        "ticket_number": "",
        "haul_type": "other",
        "direction": "inbound",
        "origin": "",
        "origin_kind": "other",
        "destination": "",
        "destination_kind": "site",
        "material_code": "",
        "material_name": "",
        "unit": "t",
        "loads": 1,
        "quantity": Decimal("0"),
        "truck_source": "hired",
        "haulier_name": "",
        "plate": "",
        "driver_name": "",
        "rate_basis": "t",
        "currency": "",
        "amount": Decimal("0"),
        "cost_code": "",
        "status": "issued",
        "reject_reason": "",
        "receiver_name": "",
        "photos": "[]",
        "waste_code": "",
        "waste_catalogue": "",
        "hazardous": False,
        "receiving_facility": "",
        "facility_permit_ref": "",
        "qr_token": f"tok-{id[-2:]}",
        "source": "manual",
        "notes": "",
        "metadata": "{}",
    }
    return row | values


async def delivery(world: World, project: str, supplier: str, hour: int, **values: Any) -> str:
    start = datetime(2026, 3, 4, tzinfo=UTC) + timedelta(hours=hour)
    row = {
        "project_id": world.projects[project],
        "supplier_name": supplier,
        "window_start": start,
        "window_end": start + timedelta(minutes=45),
        "status": "approved",
        "metadata": "{}",
        **values,
    }
    return await world.add("oe_site_logistics_delivery", **row)


async def seed(world: World) -> None:
    full = {
        "ticket_number": "WB-100",
        "haul_type": "waste",
        "direction": "outbound",
        "time_out": START,
        "time_in": START + timedelta(hours=1, microseconds=1500),
        "origin": "Baugrube Süd",
        "destination": "Deponie",
        "material_code": "spoil_inert",
        "material_name": "Inert spoil",
        "gross_t": Decimal("41.200"),
        "tare_t": Decimal("14.000"),
        "net_t": Decimal("27.200"),
        "volume_m3": Decimal("15.100"),
        "quantity": Decimal("27.200"),
        "haulier_name": "Öztürk Transporte",
        "plate": "HD-AB 123",
        "driver_name": "Ayşe",
        "vehicle_max_gross_t": Decimal("40.00"),
        "vehicle_capacity": Decimal("20.00"),
        "rate": Decimal("7.5000"),
        "hours": Decimal("1.25"),
        "currency": "EUR",
        "amount": Decimal("204.00"),
        "status": "delivered",
        "photos": json.dumps([{"id": "a1", "name": "scale.jpg", "key": "secret/key"}, {"name": "b.png"}]),
        "signature": "data:image/png;base64,AAAA",
        "notes": "line one\nline two",
    }
    wrong = {
        "ticket_number": "wb-100",
        "haulier_name": "öztürk transporte",
        "net_t": Decimal("-1.000"),
        "status": "verified",
        "truck_source": "hired",
        "haul_type": "waste",
        "plate": "hd-ab 123",
        "quantity": Decimal("3.000"),
        "vehicle_capacity": Decimal("0.00"),
    }
    rows = [
        ticket(world, FULL, "shared", 1, **full),
        ticket(world, BARE, "shared", 2),
        ticket(world, WRONG, "shared", 3, **wrong),
        ticket(world, REJECTED, "shared", 4, status="rejected", ticket_number="WB-100", net_t=Decimal("5.000")),
        ticket(world, TWIN, "shared", 5, ticket_number="Twin", gross_t=Decimal("10.000"), net_t=Decimal("10.500")),
        ticket(world, OWN_TRUCK, "shared", 6, truck_source="own", status="verified", material_name="Kies 100%"),
        ticket(world, FOREIGN, "foreign", 7, plate="F-1"),
        ticket(world, ARCHIVED, "archived", 8, status="verified", net_t=Decimal("0.000")),
    ]
    for row in rows:
        await world.add("oe_haul_tickets_ticket", **row)
    await world.db.execute(_MANY, START, world.projects["mine"], world.scale)

    await world.add(
        "oe_haul_tickets_settings",
        project_id=world.projects["shared"],
        mandatory_fields=json.dumps(["plate", "cost_code", "photos", "time_in", "rate"]),
        max_gross_t=Decimal("38.00"),
        capacity_tolerance_pct=0,
        price_tolerance_pct=2,
        haul_variance_pct=None,
        waste_catalogue="generic",
        currency="EUR",
    )
    lines = [
        {"index": 0, "ticket_number": "WB-100", "status": "matched", "invoiced_amount": "204.00"},
        {"index": 1, "ticket_number": "X-1", "status": "missing_ticket", "invoiced_amount": "10.00"},
        {"index": 2, "ticket_number": "", "status": "missing_ticket"},
    ]
    invoice = {"haulier_name": "Öztürk Transporte", "currency": "EUR", "status": "discrepancies"}
    await world.add(
        "oe_haul_tickets_invoice",
        id=INVOICE,
        project_id=world.projects["shared"],
        invoice_number="R-1",
        invoice_date=DAY,
        period_from=DAY,
        total=Decimal("214.00"),
        lines=json.dumps([{"ticket_number": "WB-100", "quantity": "27.200", "amount": None}]),
        result=json.dumps({"lines": lines, "matched_total": "204.00"}),
        **invoice,
    )
    bare = {"invoice_number": "", "total": Decimal("0"), "lines": "[]", "result": "{}"}
    for id, project, at in ((BARE_INVOICE, "shared", 1), (FOREIGN_INVOICE, "foreign", 2)):
        await world.add(
            "oe_haul_tickets_invoice",
            id=id,
            project_id=world.projects[project],
            created_at=START + timedelta(minutes=at),
            **invoice,
            **bare,
        )
    rate = {"project_id": world.projects["shared"], "material_code": "gravel", "rate_basis": "t", "currency": "EUR"}
    await world.add("oe_haul_tickets_rate", haulier_name="Zed", rate=Decimal("0"), **rate)
    await world.add("oe_haul_tickets_rate", haulier_name="abc", rate=Decimal("7.1250"), po_id=UNKNOWN, **rate)
    await world.add("oe_haul_tickets_rate", haulier_name="", rate=Decimal("1234567.0001"), **rate)
    material = {"project_id": world.projects["shared"], "unit": "t", "haul_type": "aggregates", "waste_code": ""}
    await world.add("oe_haul_tickets_material", code="gravel", name="Kies", density_t_m3=Decimal("1.750"), **material)
    await world.add("oe_haul_tickets_material", code="ärde", name="Erde", **material)

    named = await delivery(world, "shared", "Beton AG", 7, gross_weight_t=Decimal("26.00"), po_ref="PO-001")
    await delivery(world, "shared", "Stahl", 0, direction="outbound", vehicle_type="artic", materials_desc="rebar")
    await delivery(world, "shared", "Holz", 23)
    await delivery(world, "shared", "Gone", 9, status="cancelled")
    await delivery(world, "shared", "Next day", 24)
    await delivery(world, "shared", "Day before", -1)
    await world.db.execute("UPDATE oe_haul_tickets_ticket SET delivery_id = $1 WHERE id = $2", named, FULL)


def _cases() -> list[Case]:
    tickets = f"{ROOT}/projects/{{shared}}/tickets"
    scan = f"{ROOT}/projects/{{shared}}/scan"
    expected = f"{ROOT}/projects/{{shared}}/expected"
    summary = f"{ROOT}/projects/{{shared}}/summary"
    one = f"{ROOT}/tickets/"
    invoices = f"{ROOT}/projects/{{shared}}/invoices"
    materials = f"{ROOT}/projects/{{shared}}/materials"
    rates = f"{ROOT}/projects/{{shared}}/rates"
    listed = [
        Case(f"tickets {query}", f"{tickets}?{query}")
        for query in (
            "status=verified",
            "status=",
            "haul_type=waste",
            "haulier=%C3%96zt%C3%BCrk%20Transporte",
            "q=wb-1",
            "q=%25",
            "q=%20%20",
            "q=nothing",
            "date_from=2026-03-04&date_to=2026-03-04",
            "date_from=2026-03-05",
            "limit=2&offset=1",
            "offset=500",
        )
    ]
    refused = [
        Case(f"tickets refused {query}", f"{tickets}?{query}", expect=422, by="python")
        for query in ("limit=0", "limit=501", "offset=-1", "date_from=x", f"q={'a' * 101}")
    ]
    return [
        *listed,
        *refused,
        Case("many tickets", f"{ROOT}/projects/{{mine}}/tickets?limit=500"),
        Case("many tickets searched", f"{ROOT}/projects/{{mine}}/tickets?q=N001&status=issued"),
        *[
            Case(f"ticket {name}", one + id, who="lead" if id == ARCHIVED else "ann")
            for name, id in (
                ("full", FULL),
                ("bare", BARE),
                ("wrong", WRONG),
                ("rejected", REJECTED),
                ("net above gross", TWIN),
                ("own truck", OWN_TRUCK),
                ("archived", ARCHIVED),
            )
        ],
        Case("ticket unknown", one + UNKNOWN, expect=404, by="python"),
        Case("ticket of another company", one + FOREIGN, who="lead", expect=404),
        Case("scan a ticket", f"{scan}?code=tok-00"),
        Case("scan a ticket link", f"{scan}?code=%20https://x/y/tok-01%20"),
        Case("scan a ticket of another project", f"{scan}?code=tok-06"),
        Case("scan a new truck", f"{scan}?code=zz-9"),
        Case("scan nothing", f"{scan}?code="),
        Case("scan without a code", scan, expect=422, by="python"),
        Case("expected another day", f"{expected}?day=2026-03-05"),
        Case("expected paged", f"{expected}?day=2026-03-04&limit=1&offset=1"),
        Case("expected past the end", f"{expected}?day=2026-03-04&offset=9"),
        Case("expected today", expected),
        Case("expected bad day", f"{expected}?day=1.3.2026", expect=422, by="python"),
        *[Case(f"summary by {by}", f"{summary}?group_by={by}") for by in ("day", "haulier", "material", "haul_type")],
        Case("summary counted", f"{summary}?verified_only=true&group_by=haulier"),
        Case("summary period", f"{summary}?date_from=2026-03-04&date_to=2026-03-04"),
        Case("summary empty", f"{summary}?date_from=2027-01-01"),
        Case("summary of zero weights", f"{ROOT}/projects/{{archived}}/summary", who="lead"),
        Case("summary of many", f"{ROOT}/projects/{{mine}}/summary?group_by=material"),
        Case("summary bad grouping", f"{summary}?group_by=plate", expect=422, by="python"),
        Case("invoices paged", f"{invoices}?limit=1&offset=1"),
        Case("invoices refused", f"{invoices}?limit=501", expect=422, by="python"),
        Case("invoice without lines", f"{ROOT}/invoices/{BARE_INVOICE}"),
        Case("invoice unknown", f"{ROOT}/invoices/{UNKNOWN}", expect=404, by="python"),
        Case("invoice of another company", f"{ROOT}/invoices/{FOREIGN_INVOICE}", who="lead", expect=404),
        Case("rates paged", f"{rates}?limit=1&offset=1"),
        Case("materials own only", f"{materials}?limit=1"),
        Case("materials across", f"{materials}?limit=3&offset=1"),
        Case("materials built in", f"{materials}?offset=5"),
        Case("materials past the end", f"{materials}?offset=50"),
        Case("materials without own", f"{ROOT}/projects/{{mine}}/materials"),
        Case("settings unset", f"{ROOT}/projects/{{mine}}/settings"),
        Case("catalogue", f"{ROOT}/waste-catalogues?catalogue=generic"),
        Case("catalogue empty", f"{ROOT}/waste-catalogues?catalogue="),
        Case("catalogue unknown", f"{ROOT}/waste-catalogues?catalogue=xx", expect=404, by="python"),
    ]


CASES = _cases()
EMPTY = [Case("no tickets", f"{ROOT}/projects/{{shared}}/tickets", check=lambda body: body["total"] == 0)]
