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
    # Only the list: a new document names its project in the body.
    "GET " + ROOT + "/": ROOT + "/?project_id={shared}",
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


# -- Registering and changing --

NEW = {
    "project_id": "{shared}", "doc_type": "bond_bid", "name": " Bürgschaft ", "effective_date": "2026-01-01",
    "expires_at": "2099-05-06",
}  # fmt: skip
ONE_DOC = ROOT + "/{doc_id}/"
BODY = {"POST " + ROOT + "/": NEW | {"project_id": "{project_id}"}, "PATCH " + ONE_DOC: {"name": "Changed"}}
ADDED = {f"INSERT {TABLES[0]}": 1}
EDITED = {f"UPDATE {TABLES[0]}": 1}
EVERY = {
    "issuer": "Ü AG", "policy_number": "P-9", "coverage_amount": "1000", "currency": "chf",
    "notify_days_before": 0, "status": "void", "notes": "ü", "metadata": {"z": 1, "a": 2},
}  # fmt: skip
LAPSED = {"effective_date": "2020-01-01", "expires_at": "2020-02-01"}


def made(name: str, body: dict, expect: int = 201, **how) -> Case:
    how.setdefault("leaves", ADDED if expect == 201 else {})
    return Case(f"new: {name}", ROOT + "/", method="POST", body=NEW | body, expect=expect, **how)


def amended(name: str, body: dict, expect: int = 200, id: str = FULL, **how) -> Case:
    how.setdefault("leaves", EDITED if expect == 200 else {})
    return Case(f"change: {name}", f"{ROOT}/{id}/", method="PATCH", body=body, expect=expect, **how)


CASES += [
    made("the least", {}),
    made("every field", EVERY),
    made("an amount with more places", {"coverage_amount": "10.005"}),
    made("an amount as a number", {"coverage_amount": 12.5}),
    made("lapsed already", LAPSED, leaves=None),
    made("not yet in force", {"effective_date": "2098-01-01"}),
    made("ends before it starts", {"expires_at": "2025-01-01"}, 400, by="python"),
    made("a type that is none", {"doc_type": "permit"}, 422, by="python"),
    made("an attachment nobody has", {"attachment_document_id": UNKNOWN}, 400, by="python"),
    made("by a viewer", {}, 403, who="viewer"),
    made("in a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    made("twice", {}, again=201, leaves={f"INSERT {TABLES[0]}": 2}),
    amended("every field", EVERY | {"status": None, "effective_date": "2026-01-01", "expires_at": "2099-05-06"}),
    amended("no field", {}),
    amended("nulls", {"issuer": None, "coverage_amount": None, "metadata": None}),
    amended("lapsed now", LAPSED, leaves=None),
    amended("a null for the name", {"name": None}, 500, by="python", leaves={}),
    amended("ends before it starts", {"expires_at": "2024-01-01"}, 400, by="python"),
    amended("a foreign one", {"name": "x"}, 404, FOREIGN),
    amended("no such one", {"name": "x"}, 404, UNKNOWN, by="python"),
    amended("by a viewer", {"name": "x"}, 403, who="viewer"),
]
