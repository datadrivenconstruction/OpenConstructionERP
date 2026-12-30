"""Compliance documents: the register of a project, what runs out, one document."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, World, at_once, removal_cases

TABLES = ["oe_compliance_docs_doc"]
ROOT = "/api/v1/compliance-docs"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "c1c1c1c1-0000-4000-8000-0000000000{:02}"
FULL, BARE, GONE, FOREIGN = (ID.format(i) for i in range(4))
UNKNOWN = ID.format(99)

BASE = {
    ROOT + "/": ROOT + "/?project_id={shared}",
    ROOT + "/expiring-soon/": ROOT + "/expiring-soon/?project_id={shared}",
    ROOT + "/{doc_id}/": f"{ROOT}/{FULL}/",
}


async def seed(world: World) -> None:
    today = datetime.now(UTC).date()
    rows = [
        (FULL, "shared", 400, "active", "insurance_gl", "Betriebshaftpflicht Müller", Decimal("2500000.00")),
        (BARE, "shared", 10, "expiring_soon", "permit", "", None),
        (GONE, "shared", -30, "expired", "insurance_gl", "Old policy", Decimal("0")),
        (FOREIGN, "foreign", 5, "expiring_soon", "permit", "Elsewhere", Decimal("9999999999999.99")),
    ]
    for minutes, (id, project, days, status, kind, name, amount) in enumerate(rows):
        extra = {}
        if id == FULL:
            extra = {"issuer": "Versicherer AG", "policy_number": "P-1", "notes": "Prüfen", "created_by": "someone"}
        await world.add(
            "oe_compliance_docs_doc",
            id=id,
            created_at=START + timedelta(minutes=minutes),
            updated_at=START,
            project_id=world.projects[project],
            doc_type=kind,
            name=name,
            coverage_amount=amount,
            currency="EUR" if amount is not None else "",
            effective_date=date(2025, 1, 1),
            expires_at=today + timedelta(days=days),
            notify_days_before=30,
            status=status,
            metadata=json.dumps({"attachment": {"size": 3}} if id == FULL else {}),
            **extra,
        )
    world.objects |= {"doc_id_shared": FULL, "doc_id_foreign": FOREIGN}
    for place in ("own", "company", "archived"):
        world.objects[f"doc_id_{place}"] = await world.add(
            "oe_compliance_docs_doc",
            project_id=world.projects[place],
            doc_type="permit",
            name=place,
            currency="",
            effective_date=date(2025, 1, 1),
            expires_at=today + timedelta(days=90),
            notify_days_before=30,
            status="active",
            metadata="{}",
        )


LIST = ROOT + "/?project_id="
SOON = ROOT + "/expiring-soon/?project_id={shared}"
CASES = [
    Case("by status", LIST + "{shared}&status=expired", check=lambda body: len(body) == 1),
    Case("by type", LIST + "{shared}&doc_type=insurance_gl", check=lambda body: len(body) == 2),
    Case("both filters", LIST + "{shared}&doc_type=permit&status=active", check=lambda body: body == []),
    Case("empty status", LIST + "{shared}&status=", check=lambda body: body == []),
    Case("another project", LIST + "{foreign}", who="ben", check=lambda body: len(body) == 1),
    Case("soonest only", SOON + "&limit=1", check=lambda body: body[0]["id"] == GONE),
    Case("limit zero", SOON + "&limit=0", expect=422, by="python"),
    Case("limit too high", SOON + "&limit=201", expect=422, by="python"),
    Case("a full document", f"{ROOT}/{FULL}/", check=lambda body: body["days_until_expiry"] == 400),
    Case("a bare document", f"{ROOT}/{BARE}/", check=lambda body: body["coverage_amount"] is None),
    Case("a lapsed document", f"{ROOT}/{GONE}/", check=lambda body: body["coverage_amount"] == "0.00"),
    Case("someone else's document", f"{ROOT}/{FOREIGN}/", expect=404),
    Case("unknown document", f"{ROOT}/{UNKNOWN}/", expect=404, by="python"),
]
EMPTY = [Case("no documents", LIST + "{shared}", check=lambda body: body == [])]


ONE = ROOT + "/{}/"
RECORDS = {"DELETE " + ROOT + "/{doc_id}/": True}
ONCE = {"DELETE oe_compliance_docs_doc": 1}
CASES += removal_cases(ONE, FULL, FOREIGN, ONCE)
CASES.append(at_once(ONE, FULL, ONCE))
