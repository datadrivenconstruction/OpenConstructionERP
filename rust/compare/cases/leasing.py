"""Leases of a project, their events, documents and rent schedule."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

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


def codes(*wanted: str):  # noqa: ANN201
    return lambda body: [row["code"] for row in body["items"]] == list(wanted) and body["total"] == len(wanted)


ONE = ROOT + FULL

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
    Case("a schedule of a foreign project", f"{ROOT}{FOREIGN}/schedule", who="stranger", expect=404),
]
