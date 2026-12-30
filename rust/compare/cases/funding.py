"""Public funding: programmes, the applications of a project, what hangs on them and the sums."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_funding_cost_allocation",
    "oe_funding_obligation",
    "oe_funding_proof_of_use",
    "oe_funding_disbursement",
    "oe_funding_application",
    "oe_funding_programme",
]
API = "/api/v1/funding/"
ID = "7c2e0000-0000-4000-8012-{:012d}"
UNKNOWN = ID.format(999)
GRANT, LOAN, PLAIN = (ID.format(i) for i in range(1, 4))
OPEN, BARE, DROPPED, FOREIGN, MIXED = (ID.format(i) for i in range(11, 16))
START = datetime(2026, 4, 2, 6, 5, 4, 30201, tzinfo=UTC)


async def seed(world: World) -> None:
    count = 0

    async def add(table: str, ident: str | None = None, **values: Any) -> None:
        nonlocal count
        count += 1
        moment = START + timedelta(minutes=count, microseconds=count)
        await world.add(table, id=ident or ID.format(100 + count), created_at=moment, updated_at=START, **values)

    async def programme(ident: str, code: str, country: str, **values: Any) -> None:
        row: dict[str, Any] = {
            "code": code,
            "country": country,
            "name": f" {code} energy retrofit \u00e4 ",
            "summary": "",
            "authority_name": "Agency",
            "authority_level": "national",
            "region_code": "",
            "instrument": "grant",
            "funding_rate_percent": Decimal("40"),
            "min_amount": Decimal("0"),
            "max_amount": Decimal("250000.50"),
            "currency": "EUR",
            "own_share_percent": Decimal("12.5"),
            "aid_intensity_cap_percent": Decimal("60"),
            "de_minimis": False,
            "cumulative": True,
            "requires_application_before_start": True,
            "application_window_start": "2026-01-01",
            "application_window_end": "",
            "rolling": True,
            "proof_of_use_due_days": 90,
            "disbursement_spend_days": 0,
            "retention_years": 10,
            "eligible_applicant_types": json.dumps([" company ", "municipality"]),
            "eligible_cost_categories": "[]",
            "excluded_cost_categories": "[]",
            "status": "open",
            "source_url": "",
            "last_verified_on": "",
            "pack_id": "",
            "notes": "",
            "metadata": "{}",
        }
        await add("oe_funding_programme", ident, **{**row, **values})

    await programme(GRANT, "B-10", "DE")
    await programme(
        LOAN, "A-20", "DE", instrument="loan", authority_level="regional", aid_intensity_cap_percent=Decimal("45.5")
    )
    await programme(PLAIN, "C-30", "AT", status="closed", aid_intensity_cap_percent=Decimal("0"))

    async def application(ident: str, code: str, of: str, project: str = "shared", **values: Any) -> None:
        row: dict[str, Any] = {
            "project_id": world.projects[project],
            "programme_id": of,
            "code": code,
            "title": f"Application {code} ",
            "applicant_name": "Owner",
            "applicant_type": "company",
            "status": "draft",
            "eligible_cost_base": Decimal("0"),
            "requested_amount": Decimal("0"),
            "own_share_amount": Decimal("0"),
            "currency": "EUR",
            "submitted_on": "",
            "decision_expected_on": "",
            "decided_on": "",
            "award_reference": "",
            "approved_amount": Decimal("0"),
            "award_period_start": "",
            "award_period_end": "",
            "conditions": "",
            "rejection_reason": "",
            "measure_start_on": "",
            "early_start_approved": False,
            "early_start_reference": "",
            "metadata": "{}",
        }
        await add("oe_funding_application", ident, **{**row, **values})

    await application(
        OPEN,
        "F-2",
        GRANT,
        status="approved",
        eligible_cost_base=Decimal("333333.33"),
        requested_amount=Decimal("120000"),
        approved_amount=Decimal("100000.01"),
        own_share_amount=Decimal("41666.67"),
        early_start_approved=True,
        responsible_user_id=world.people["ann"],
        linked_estimate_id=UNKNOWN,
    )
    await application(BARE, "F-1", PLAIN)
    await application(
        DROPPED, "F-3", LOAN, status="rejected", eligible_cost_base=Decimal("999999"), requested_amount=Decimal("5")
    )
    await application(FOREIGN, "F-9", GRANT, project="foreign", currency="CHF")

    for n, (status, received) in enumerate((("received", "25000.00"), ("requested", "0"), ("received", "0.07"))):
        await add(
            "oe_funding_disbursement",
            application_id=OPEN,
            sequence=3 - n,
            code=f"D-{n}",
            period_from="2026-01-01",
            period_to="2026-03-31",
            requested_on="2026-04-01",
            approved_on="",
            received_on="",
            spend_deadline_on="",
            amount_requested=Decimal("30000.10"),
            amount_approved=Decimal("29999.99"),
            amount_received=Decimal(received),
            status=status,
            invoice_ids=json.dumps([UNKNOWN] if n else []),
            notes=" note ",
        )
    for n, due in enumerate(("2027-01-31", "", "2026-10-01")):
        await add(
            "oe_funding_proof_of_use",
            application_id=OPEN,
            kind="interim",
            due_on=due,
            submitted_on="",
            accepted_on="",
            status="pending",
            narrative_report="",
            total_eligible_spent=Decimal("10.10") * n,
            total_funding_used=Decimal("4"),
            total_own_share=Decimal("0"),
            voucher_count=n,
            findings="",
            retention_until="",
        )
    duties = (
        ("2026-09-01", "open", "programme_rule", "spend_deadline", "Spend the money", {"sequence": 2, "days": 30}),
        ("2026-08-01", "completed", "programme_rule", "proof_of_use", "Proof", {}),
        ("", "open", "manual", "condition", "  Keep the sign up  ", {"sequence": 9}),
        ("2026-11-15", "open", "award_notice", "condition", "  ", None),
        ("2026-12-24T12:00:00", "open", "manual", "reporting", "Report", {}),
    )
    for n, (due, status, source, kind, title, params) in enumerate(duties):
        await add(
            "oe_funding_obligation",
            application_id=OPEN if n != 4 else DROPPED,
            kind=kind,
            title=title,
            detail="Detail ",
            detail_key="funding.obligation.spend" if source == "programme_rule" else "",
            detail_params=json.dumps(params),
            due_on=due,
            source=source,
            source_reference="",
            status=status,
            completed_on="",
        )
    for group, amount, eligible in (("300", "1000.005", "900"), ("200", "0.10", "0"), ("400", "77", "77.77")):
        await add(
            "oe_funding_cost_allocation",
            application_id=OPEN,
            cost_group=group,
            description="Works",
            amount=Decimal(amount),
            eligible_amount=Decimal(eligible),
            eligibility="eligible",
            reason="",
            source_kind="manual",
            source_ref_id=UNKNOWN if group == "300" else None,
        )


def of_application(name: str, tail: str) -> list[Case]:
    path = f"{API}applications/"
    return [
        Case(f"{name} of an approved application", path + OPEN + tail),
        Case(f"{name} of an application with nothing on it", path + BARE + tail),
        Case(f"{name} of an unknown application", path + UNKNOWN + tail, expect=404, by="python"),
        Case(f"{name}, somebody else's project", path + OPEN + tail, who="stranger", expect=404),
        Case(f"{name}, foreign application, administrator", path + FOREIGN + tail, who="admin"),
        Case(f"{name} by a viewer", path + OPEN + tail, who="viewer"),
        Case(f"{name} without the permission", path + OPEN + tail, who="field_worker", expect=403),
        Case(f"{name} without sign-in", path + OPEN + tail, who=None, expect=401),
    ]


def of_project(name: str, path: str) -> list[Case]:
    mine = API + path
    return [
        Case(f"{name} of the project", mine.replace("PROJECT", "{shared}")),
        Case(f"{name} of an empty project", mine.replace("PROJECT", "{own}"), who="lead"),
        Case(f"{name}, somebody else's project", mine.replace("PROJECT", "{shared}"), who="stranger", expect=404),
        Case(f"{name}, foreign project, administrator", mine.replace("PROJECT", "{foreign}"), who="admin"),
        Case(f"{name} without the permission", mine.replace("PROJECT", "{shared}"), who="field_worker", expect=403),
        Case(f"{name} without sign-in", mine.replace("PROJECT", "{shared}"), who=None, expect=401),
    ]


CATALOGUE = API + "programmes/"
DAY = "?today=2026-10-15"
CASES = [
    Case(
        "programmes", CATALOGUE, check=lambda body: [row["code"] for row in body["items"]] == ["C-30", "A-20", "B-10"]
    ),
    Case("programmes of a country", CATALOGUE + "?country=de", check=lambda body: body["total"] == 2),
    Case("closed programmes", CATALOGUE + "?status=closed", check=lambda body: body["total"] == 1),
    Case("regional loans", CATALOGUE + "?authority_level=regional&instrument=loan"),
    Case("programmes by a word", CATALOGUE + "?search=RETRO&limit=2&offset=1"),
    Case("programmes, empty filters", CATALOGUE + "?country=&status=&search=", who="viewer"),
    Case("programmes, a country too long", CATALOGUE + "?country=DEU", expect=422, by="python"),
    Case("too many programmes", CATALOGUE + "?limit=501", expect=422, by="python"),
    Case("programmes without the permission", CATALOGUE, who="field_worker", expect=403),
    Case("programmes without sign-in", CATALOGUE, who=None, expect=401),
    Case("one programme", CATALOGUE + GRANT, check=lambda body: body["max_amount"] == "250000.50"),
    Case("a programme without a cap", CATALOGUE + PLAIN, who="viewer"),
    Case("an unknown programme", CATALOGUE + UNKNOWN, expect=404, by="python"),
    *of_project("applications", "applications/?project_id=PROJECT"),
    *of_project("obligations", "obligations/?project_id=PROJECT"),
    *of_project("sums", "projects/PROJECT/summary"),
    Case("approved applications", API + "applications/?project_id={shared}&status=approved"),
    Case("all obligations, on a day", API + "obligations/?project_id={shared}&open_only=false&today=2026-10-15"),
    Case("open obligations, on a day", API + "obligations/?project_id={shared}&today=2026-12-31"),
    Case("sums on a day", API + "projects/{shared}/summary" + DAY, check=lambda b: b["received_amount"] == "25000.07"),
    Case("sums on no day", API + "projects/{shared}/summary?today=tomorrow"),
    *of_application("sums", "/summary"),
    *of_application("disbursements", "/disbursements/"),
    *of_application("proofs", "/proofs/"),
    *of_application("obligations", "/obligations/"),
    *of_application("allocations", "/allocations/"),
    Case(
        "sums of an application, on a day",
        f"{API}applications/{OPEN}/summary{DAY}",
        check=lambda body: body["own_share_required"] == "41666.67" and body["obligations_overdue"] == 1,
    ),
    Case("obligations on a day", f"{API}applications/{OPEN}/obligations/{DAY}&limit=2&offset=1"),
    Case("a page of disbursements", f"{API}applications/{OPEN}/disbursements/?limit=2&offset=2"),
    Case("a day too long", f"{API}applications/{OPEN}/summary?today={'1' * 41}", expect=422, by="python"),
]
EMPTY = [Case("no programmes", CATALOGUE, check=lambda body: body["total"] == 0)]
