"""Public funding: programmes, the applications of a project, what hangs on them and the sums."""

import json
import re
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
SPARE, DRAFT = ID.format(4), ID.format(16)
FAULTY, EARLY = ID.format(31), ID.format(32)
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
        LOAN,
        "A-20",
        "DE",
        instrument="loan",
        disbursement_spend_days=30,
        authority_level="regional",
        aid_intensity_cap_percent=Decimal("45.5"),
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
        ("2026-09-01", "open", "programme_rule", "spend_window", "Spend the money", {"sequence": 2, "days": 30}),
        ("2026-08-01", "done", "programme_rule", "final_report", "Proof", {}),
        ("", "open", "manual", "condition", "  Keep the sign up  ", {"sequence": 9}),
        ("2026-11-15", "open", "award_notice", "condition", "  ", None),
        ("2026-12-24T12:00:00", "open", "manual", "interim_report", "Report", {}),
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
    await to_write(world, add, programme, application)


async def to_write(world: World, add: Any, programme: Any, application: Any) -> None:
    """What the writes change: a record of every kind in every project that has a person of its own.

    Nothing here counts in the sums the reads check.
    """
    number = 200

    async def child(table: str, name: str, **values: Any) -> None:
        nonlocal number
        number += 1
        world.objects[name] = ID.format(number)
        await add(table, ID.format(number), **values)

    await programme(SPARE, "Z-99", "FR", status="draft")
    for n, project in enumerate(("shared", "own", "company", "foreign", "archived")):
        ident = ID.format(21 + n)
        await application(ident, f"W-{project}", LOAN, project=project, status="approved")
        world.objects[f"application_id_{project}"] = ident
        await child(
            "oe_funding_disbursement",
            f"disbursement_id_{project}",
            application_id=ident,
            sequence=1,
            code="D-W",
            period_from="",
            period_to="",
            requested_on="",
            approved_on="",
            received_on="",
            spend_deadline_on="",
            amount_requested=Decimal("10"),
            amount_approved=Decimal("0"),
            amount_received=Decimal("0"),
            status="draft",
            invoice_ids="[]",
            notes="",
        )
        await child(
            "oe_funding_proof_of_use",
            f"proof_id_{project}",
            application_id=ident,
            kind="final",
            due_on="",
            submitted_on="",
            accepted_on="",
            status="pending",
            narrative_report="",
            total_eligible_spent=Decimal("0"),
            total_funding_used=Decimal("0"),
            total_own_share=Decimal("0"),
            voucher_count=0,
            findings="",
            retention_until="",
        )
        duty: dict[str, Any] = {
            "application_id": ident,
            "title": "Keep the sign up",
            "detail": "Detail",
            "detail_key": "",
            "detail_params": "{}",
            "due_on": "2027-03-01",
            "source_reference": "",
            "status": "open",
            "completed_on": "",
        }
        await child("oe_funding_obligation", f"obligation_id_{project}", kind="condition", source="manual", **duty)
        if project == "shared":
            await child("oe_funding_obligation", "derived", kind="spend_window", source="programme_rule", **duty)
        await child(
            "oe_funding_cost_allocation",
            f"allocation_id_{project}",
            application_id=ident,
            cost_group="300",
            description="",
            amount=Decimal("100"),
            eligible_amount=Decimal("50"),
            eligibility="eligible",
            reason="",
            source_kind="manual",
            source_ref_id=UNKNOWN,
        )
    await application(DRAFT, "W-draft", LOAN)
    world.objects["draft"] = DRAFT
    await child(
        "oe_funding_disbursement",
        "paid_draw",
        application_id=ID.format(21),
        sequence=2,
        code="D-P",
        period_from="",
        period_to="",
        requested_on="",
        approved_on="",
        received_on="2026-05-01",
        spend_deadline_on="",
        amount_requested=Decimal("0"),
        amount_approved=Decimal("0"),
        amount_received=Decimal("0"),
        status="paid",
        invoice_ids="[]",
        notes="",
    )
    await to_judge(add, application)


async def to_judge(add: Any, application: Any) -> None:
    """Applications on which the rules find something, in the project of the lead."""
    await application(
        FAULTY,
        "R-1",
        GRANT,
        project="own",
        status="approved",
        eligible_cost_base=Decimal("1000000"),
        approved_amount=Decimal("700000.50"),
        own_share_amount=Decimal("1234.5"),
        submitted_on="2026-03-01T09:00:00+01:00",
        measure_start_on="2026-02-01",
        award_period_start="2026-04-01",
        award_period_end="2026-09-30",
    )
    await application(
        EARLY,
        "R-2",
        PLAIN,
        project="own",
        status="approved",
        currency="JPY",
        eligible_cost_base=Decimal("80000000"),
        requested_amount=Decimal("400"),
        submitted_on="2026-03-01",
        measure_start_on="2026-02-01",
        early_start_approved=True,
        award_period_end="2026-09-30",
    )
    draws = (
        ("R-A", "requested", "2026-03-01", "2026-10-31"),
        ("", "received", "2026-03-31", "2026-05-31"),
        ("R-C", "received", "2026-05-01", "2026-10-01"),
        ("R-D", "received", "2026-04-01", "2026-09-30"),
        ("R-E", "draft", "2020-01-01", "2020-02-01"),
        ("R-F", "requested", "", "soon"),
    )
    for n, (code, status, start, end) in enumerate(draws):
        await add(
            "oe_funding_disbursement",
            application_id=FAULTY,
            sequence=n + 1,
            code=code,
            period_from=start,
            period_to=end,
            requested_on="",
            approved_on="",
            received_on="",
            spend_deadline_on="",
            amount_requested=Decimal("10"),
            amount_approved=Decimal("0"),
            amount_received=Decimal("0"),
            status=status,
            invoice_ids="[]",
            notes="",
        )
    proofs = (
        ("final", "2026-10-01", "", "pending"),
        ("final", "2026-10-02", "2026-10-05", "submitted"),
        ("final", "2026-10-03", "2026-10-05", "accepted"),
        ("interim", "2026-05-01", "", "pending"),
    )
    for kind, due, submitted, status in proofs:
        await add(
            "oe_funding_proof_of_use",
            application_id=FAULTY,
            kind=kind,
            due_on=due,
            submitted_on=submitted,
            accepted_on="",
            status=status,
            narrative_report="",
            total_eligible_spent=Decimal("0"),
            total_funding_used=Decimal("0"),
            total_own_share=Decimal("0"),
            voucher_count=0,
            findings="",
            retention_until="",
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


def failed(body: Any) -> list[str]:
    return [row["rule_id"].removeprefix("funding.") for row in body["findings"] if not row["passed"]]


def details() -> list[Case]:
    faulty, early = API + "applications/" + FAULTY + DAY, API + "applications/" + EARLY + DAY
    period, share = "costs_fall_in_the_award_period", "own_share_is_covered"
    cumulation, proof = "cumulation_within_aid_intensity", "proof_of_use_is_on_time"
    every = [period] * 3 + [cumulation, "measure_starts_after_application", share, proof, proof]
    return [
        Case("detail with every finding", faulty, who="lead", check=lambda body: failed(body) == every),
        Case("detail, findings in German", faulty + "&locale=de", who="lead", check=lambda b: failed(b) == every),
        Case("detail, findings in Chinese", faulty + "&locale=zh", who="lead", check=lambda b: failed(b) == every),
        Case("detail for a German browser", faulty, who="lead", headers={"Accept-Language": "de"}),
        Case("detail, no such language", faulty + "&locale=xx", who="lead", by="python"),
        Case("detail, a language too long", faulty + "&locale=abcdefghijk", who="lead", expect=422, by="python"),
        Case("detail on no day", API + "applications/" + FAULTY, who="lead", check=lambda b: proof not in failed(b)),
        Case(
            "detail of an early start that names no permission",
            early,
            who="lead",
            check=lambda body: failed(body) == [share, proof],
        ),
        Case("detail, no such day", f"{API}applications/{OPEN}?today=2026-02-30"),
        Case("detail, a day too long", f"{API}applications/{OPEN}?today={'1' * 41}", expect=422, by="python"),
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
APPLICATION = API + "applications/{application_id_shared}"
UNDER = API + "applications/{application_id_shared}/"
DRAW = API + "disbursements/{disbursement_id_shared}"
PROOF = API + "proofs/{proof_id_shared}"
DUTY = API + "obligations/{obligation_id_shared}"
SHARE = API + "allocations/{allocation_id_shared}"
PROGRAMMES, APPLICATIONS = "oe_funding_programme", "oe_funding_application"
DRAWS, PROOFS = "oe_funding_disbursement", "oe_funding_proof_of_use"
DUTIES, SHARES = "oe_funding_obligation", "oe_funding_cost_allocation"

#: A good body for every write that has one, for the cases every route gets.
BODY = {
    f"POST {API}programmes/": {"code": "N-1", "country": "de"},
    f"PATCH {API}programmes/{{programme_id}}": {"name": "Renamed"},
    f"POST {API}applications/": {"project_id": "{project_id}", "programme_id": GRANT, "code": "N-1"},
    f"PATCH {API}applications/{{application_id}}": {"title": "Renamed"},
    f"POST {API}applications/{{application_id}}/award": {"approved": True, "award_period_end": "2027-06-30"},
    f"POST {API}applications/{{application_id}}/disbursements/": {"amount_requested": "10.50"},
    f"PATCH {API}disbursements/{{disbursement_id}}": {"notes": "n"},
    f"POST {API}disbursements/{{disbursement_id}}/receipt": {"received_on": "2026-06-01"},
    f"POST {API}applications/{{application_id}}/proofs/": {"kind": "interim"},
    f"PATCH {API}proofs/{{proof_id}}": {"findings": "none"},
    f"POST {API}applications/{{application_id}}/obligations/": {"title": "Report"},
    f"PATCH {API}obligations/{{obligation_id}}": {"status": "done"},
    f"POST {API}applications/{{application_id}}/allocations/": {"amount": "12.00"},
    f"PATCH {API}allocations/{{allocation_id}}": {"reason": "checked"},
}
QUERY = {f"POST {API}proofs/{{proof_id}}/accept": "?accepted_on=2026-10-01"}
# Python writes the record, then once more what follows from it.
IN_STEPS = {f"POST {API}disbursements/{{disbursement_id}}/receipt", f"POST {API}proofs/{{proof_id}}/accept"}


def write(
    method: str, name: str, path: str, body: Any = None, expect: int = 200, leaves: Any = None, **how: Any
) -> Case:
    """One write. A refusal leaves nothing behind, whoever gives it."""
    if leaves is None and expect >= 400:
        leaves = {}
    return Case(name, path, method=method, body=body, expect=expect, leaves=leaves, **how)


def post(name: str, path: str, body: Any = None, expect: int = 201, **how: Any) -> Case:
    return write("POST", name, path, body, expect, **how)


def patch(name: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return write("PATCH", name, path, body, expect, **how)


def delete(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    return write("DELETE", name, path, None, expect, **how)


def outsiders(method: str, name: str, path: str, body: Any, who: str = "manager") -> list[Case]:
    """An unknown record, and a person outside the project of a record that exists."""
    unknown = re.sub(r"{\w+}", UNKNOWN, path)
    return [
        write(method, f"{name}: unknown", unknown, body, 404, who=who, by="python"),
        write(method, f"{name}: a person outside the project", path, body, 404, who="stranger"),
        write(
            method,
            f"{name}: a record of a foreign project",
            path.replace("_shared}", "_foreign}"),
            body,
            404,
            who=who,
        ),
    ]


def programme_writes() -> list[Case]:
    new, made = CATALOGUE, {f"INSERT {PROGRAMMES}": 1}
    one, changed = CATALOGUE + SPARE, {f"UPDATE {PROGRAMMES}": 1}
    every = {
        "code": " N-2 ",
        "name": " Heat pumps \u00e4 ",
        "summary": "s",
        "authority_name": "A",
        "authority_level": "regional",
        "country": "at",
        "region_code": "AT-9",
        "instrument": "loan",
        "funding_rate_percent": "33.33",
        "own_share_percent": 12.5,
        "aid_intensity_cap_percent": 100,
        "min_amount": "0.001",
        "max_amount": "250000.555",
        "currency": "CHF",
        "de_minimis": True,
        "cumulative": False,
        "requires_application_before_start": False,
        "application_window_start": "2026-01-01",
        "application_window_end": "2026-12-31",
        "rolling": False,
        "proof_of_use_due_days": 30,
        "disbursement_spend_days": 60,
        "retention_years": 5,
        "eligible_applicant_types": [" company "],
        "eligible_cost_categories": ["300"],
        "excluded_cost_categories": [],
        "status": "draft",
        "source_url": "https://example.org",
        "last_verified_on": "2026-05-01",
        "notes": "n",
    }
    who = {"who": "manager"}
    return [
        post("programme: the defaults", new, {"code": "N-1", "country": "de"}, leaves=made, **who),
        post("programme: every field", new, every, leaves=made, **who),
        post("programme: more digits than the column", new, {"code": "N-3", "funding_rate_percent": "0.0005"}, **who),
        post("programme: a taken code", new, {"code": "B-10", "country": "de"}, 409, by="python", **who),
        post(
            "programme: a taken code, German",
            new,
            {"code": "B-10", "country": "DE"},
            409,
            by="python",
            headers={"Accept-Language": "de"},
            **who,
        ),
        post("programme: no code", new, {"name": "x"}, 422, by="python", **who),
        post(
            "programme: a rate above 100", new, {"code": "N-4", "own_share_percent": "100.01"}, 422, by="python", **who
        ),
        post("programme: by an editor", new, {"code": "N-1"}, 403),
        post("programme: again", new, {"code": "N-5"}, again=409, **who),
        patch("programme changed", one, {"name": "Renamed", "max_amount": "1.005"}, leaves=changed, **who),
        patch(
            "programme: every kind of value",
            one,
            {"rolling": False, "retention_years": 7, "eligible_cost_categories": ["400"], "status": "open"},
            leaves=changed,
            **who,
        ),
        patch("programme: no change", one, {}, leaves={}, **who),
        patch("programme: the same amount", CATALOGUE + GRANT, {"max_amount": "250000.5"}, leaves={}, **who),
        patch("programme: a null", one, {"name": None}, 500, by="python", **who),
        patch("programme: unknown", CATALOGUE + UNKNOWN, {"name": "x"}, 404, by="python", **who),
        patch("programme: changed by an editor", one, {"name": "x"}, 403),
        patch("programme: changed at once", one, {"name": "Together"}, together=4, **who),
        delete("programme deleted", one, leaves={f"DELETE {PROGRAMMES}": 1}, **who),
        delete("programme with applications", CATALOGUE + GRANT, 409, by="python", **who),
        delete("programme: deleted, unknown", CATALOGUE + UNKNOWN, 404, by="python", **who),
        delete("programme: deleted by an editor", one, 403),
        delete("programme: deleted twice", one, again=404, **who),
    ]


def application_writes() -> list[Case]:
    new, made = API + "applications/", {f"INSERT {APPLICATIONS}": 1}
    base = {"project_id": "{shared}", "programme_id": GRANT, "code": "N-1"}
    every = base | {
        "title": " Roof ",
        "applicant_name": "Owner",
        "applicant_type": "company",
        "eligible_cost_base": "1000.005",
        "requested_amount": 500,
        "own_share_amount": "0.1",
        "currency": "CHF",
        "submitted_on": "2026-05-01",
        "decision_expected_on": "2026-07-01",
        "measure_start_on": "2026-08-01",
        "early_start_approved": True,
        "early_start_reference": "R-1",
        "responsible_user_id": "{me}",
        "linked_estimate_id": UNKNOWN,
        "linked_schedule_id": None,
    }
    changed = {f"UPDATE {APPLICATIONS}": 1}
    gone = {f"DELETE {APPLICATIONS}": 1}
    draft = API + "applications/{draft}"
    return [
        post("application: the defaults", new, base, leaves=made),
        post("application: every field", new, every, leaves=made),
        post("application: no currency given", new, base | {"currency": ""}, leaves=made),
        post("application: a taken code", new, base | {"code": "W-shared"}, 409, by="python"),
        post("application: an unknown programme", new, base | {"programme_id": UNKNOWN}, 404, by="python"),
        post("application: a negative amount", new, base | {"requested_amount": "-1"}, 422, by="python"),
        post("application: in a foreign project", new, base | {"project_id": "{foreign}"}, 404, who="stranger"),
        post("application: by a viewer", new, base, 403, who="viewer"),
        post("application: again", new, base, again=409),
        patch(
            "application changed",
            APPLICATION,
            {"title": "Renamed", "status": "submitted", "requested_amount": "7.005", "linked_estimate_id": None},
            leaves=changed,
        ),
        patch("application: no change", APPLICATION, {}, leaves={}),
        patch("application: approved by a change", APPLICATION, {"status": "approved"}, 400),
        patch("application: a null", APPLICATION, {"title": None}, 500, by="python"),
        patch("application: changed at once", APPLICATION, {"title": "Together"}, together=4),
        *outsiders("PATCH", "application", APPLICATION, {"title": "x"}),
        delete("application deleted", draft, leaves=gone, who="manager"),
        delete("application: approved, kept", APPLICATION, 409, by="python", who="manager"),
        delete(
            "application: rejected, with its records",
            API + f"applications/{DROPPED}",
            leaves=gone | {f"DELETE {DUTIES}": 1},
            who="manager",
        ),
        delete("application: deleted by an editor", draft, 403),
        delete("application: deleted twice", draft, again=404, who="manager"),
        *outsiders("DELETE", "application deleted", APPLICATION, None),
    ]


def award_writes() -> list[Case]:
    path, rejected = UNDER + "award", {"approved": False, "rejection_reason": " no funds "}
    who = {"who": "manager"}
    every = {
        "approved": True,
        "decided_on": "2026-06-01T10:00:00",
        "award_reference": "A-1",
        "approved_amount": "1000.005",
        "award_period_start": "2026-07-01",
        "award_period_end": "2028-02-29",
        "conditions": "keep",
    }
    drawn = {f"UPDATE {APPLICATIONS}": 1, f"DELETE {DUTIES}": 1}
    return [
        post("award", path, every, 200, leaves=drawn | {f"INSERT {DUTIES}": 2}, **who),
        post("award: a period that is no day", path, {"approved": True, "award_period_end": "soon"}, 200, **who),
        post("award refused", path, rejected, 200, leaves=drawn, **who),
        post("award: no end", path, {"approved": True}, 400, by="python", **who),
        post(
            "award: no end, German",
            path,
            {"approved": True},
            400,
            by="python",
            headers={"Accept-Language": "de"},
            **who,
        ),
        post("award: no decision", path, {}, 422, by="python", **who),
        post("award: by an editor", path, rejected, 403),
        post("award: again", path, every, 200, again=200, **who),
        *outsiders("POST", "award", path, rejected),
    ]


def draw_writes() -> list[Case]:
    new, made = UNDER + "disbursements/", {f"INSERT {DRAWS}": 1}
    changed = {f"UPDATE {DRAWS}": 1}
    receipt = DRAW + "/receipt"
    received = {"received_on": "2026-06-01", "amount_received": "9.995"}
    who = {"who": "manager"}
    every = {
        "code": "D-9",
        "period_from": "2026-01-01",
        "period_to": "2026-02-01",
        "requested_on": "2026-02-02",
        "amount_requested": "1000.005",
        "invoice_ids": [UNKNOWN, GRANT],
        "notes": " n ",
    }
    return [
        post("draw: the defaults", new, {}, leaves=made),
        post("draw: every field", new, every, leaves=made),
        post("draw: not approved", API + "applications/{draft}/disbursements/", {}, 409, by="python"),
        post("draw: a negative amount", new, {"amount_requested": -1}, 422, by="python"),
        post("draw: by a viewer", new, {}, 403, who="viewer"),
        post("draw: again", new, {}, again=201),
        *outsiders("POST", "draw", new, {}),
        patch(
            "draw changed",
            DRAW,
            {"status": "approved", "amount_approved": "8.005", "approved_on": "2026-03-01", "invoice_ids": [UNKNOWN]},
            leaves=changed,
        ),
        patch("draw: no change", DRAW, {}, leaves={}),
        patch("draw: the same amount", DRAW, {"amount_requested": "10.00"}, leaves={}),
        patch("draw: paid by a change", DRAW, {"status": "paid"}, 400),
        patch("draw: a null", DRAW, {"notes": None}, 500, by="python"),
        patch("draw: changed at once", DRAW, {"notes": "together"}, together=4),
        *outsiders("PATCH", "draw changed", DRAW, {"notes": "x"}),
        post("receipt", receipt, received, 200, leaves=changed | {f"INSERT {DUTIES}": 1}, **who),
        post("receipt: no amount", receipt, {"received_on": "2026-06-01", "amount_received": None}, 200, **who),
        post("receipt: no day", receipt, {"received_on": "2026-13-01"}, 400, **who),
        post("receipt: a short day", receipt, {"received_on": "June"}, 422, by="python", **who),
        post("receipt: by an editor", receipt, received, 403),
        post("receipt: again", receipt, received, 200, again=200, **who),
        *outsiders("POST", "receipt", receipt, received),
        delete("draw deleted", DRAW, leaves={f"DELETE {DRAWS}": 1}, **who),
        delete("draw: paid, kept", API + "disbursements/{paid_draw}", 409, by="python", **who),
        delete("draw: deleted by an editor", DRAW, 403),
        delete("draw: deleted twice", DRAW, again=404, **who),
        *outsiders("DELETE", "draw deleted", DRAW, None),
    ]


def proof_writes() -> list[Case]:
    new, made = UNDER + "proofs/", {f"INSERT {PROOFS}": 1}
    changed = {f"UPDATE {PROOFS}": 1}
    accept = PROOF + "/accept"
    day = accept + "?accepted_on=2026-10-01"
    who = {"who": "manager"}
    every = {
        "kind": "interim",
        "due_on": "2027-01-01",
        "narrative_report": "done",
        "total_eligible_spent": "1000.005",
        "total_funding_used": 4,
        "total_own_share": "0.1",
        "voucher_count": 3,
    }
    return [
        post("proof: the defaults", new, {}, leaves=made),
        post("proof: every field", new, every, leaves=made),
        post(
            "proof: the day the award implies",
            f"{API}applications/{OPEN}/proofs/",
            {},
            leaves=made,
            check=lambda body: body["due_on"] == "2026-08-01",
        ),
        post("proof: a negative count", new, {"voucher_count": -1}, 422, by="python"),
        post("proof: by a viewer", new, {}, 403, who="viewer"),
        post("proof: at once", new, {}, together=4),
        *outsiders("POST", "proof", new, {}),
        patch("proof changed", PROOF, {"status": "submitted", "submitted_on": "2026-09-01"}, leaves=changed),
        patch("proof: no change", PROOF, {}, leaves={}),
        patch("proof: accepted by a change", PROOF, {"status": "accepted"}, 400),
        patch("proof: a null", PROOF, {"findings": None}, 500, by="python"),
        patch("proof: changed at once", PROOF, {"findings": "together"}, together=4),
        *outsiders("PATCH", "proof changed", PROOF, {"findings": "x"}),
        post("acceptance", day, None, 200, leaves=changed | {f"INSERT {DUTIES}": 1}, **who),
        post("acceptance: no day", accept, None, 422, by="python", **who),
        post("acceptance: a day that is none", accept + "?accepted_on=2026-02-30", None, 400, **who),
        post("acceptance: by an editor", day, None, 403),
        post("acceptance: again", day, None, 200, again=200, **who),
        *outsiders("POST", "acceptance", day, None),
    ]


def duty_writes() -> list[Case]:
    new, made = UNDER + "obligations/", {f"INSERT {DUTIES}": 1}
    changed = {f"UPDATE {DUTIES}": 1}
    derived = API + "obligations/{derived}"
    every = {
        "kind": "interim_report",
        "title": " Report ",
        "detail": "d",
        "due_on": "2027-05-01",
        "source": "programme_rule",
        "source_reference": "R",
        "responsible_user_id": "{me}",
    }
    return [
        post("obligation: the defaults", new, {}, leaves=made),
        post("obligation: every field", new, every, leaves=made),
        post("obligation: no such kind", new, {"kind": "party"}, 422, by="python"),
        post("obligation: by a viewer", new, {}, 403, who="viewer"),
        post("obligation: at once", new, {}, together=4),
        *outsiders("POST", "obligation", new, {}),
        patch("obligation changed", DUTY + DAY, {"status": "done", "completed_on": "2026-10-01"}, leaves=changed),
        patch("obligation: overdue on a day", DUTY + "?today=2028-01-01", {"title": "Sign"}, leaves=changed),
        patch("obligation: no change", DUTY, {}, leaves={}),
        patch("obligation: derived, its day", derived, {"due_on": "2027-04-01"}, leaves=changed),
        patch("obligation: derived, the same words", derived, {"title": " Keep the sign up "}, leaves={}),
        patch("obligation: derived, other words", derived, {"title": "Mine", "detail": "Mine"}, 409),
        patch(
            "obligation: derived, other words, German",
            derived,
            {"detail": "Mine"},
            409,
            headers={"Accept-Language": "de"},
        ),
        patch("obligation: a null", DUTY, {"status": None}, 500, by="python"),
        patch("obligation: changed at once", DUTY, {"status": "waived"}, together=4),
        *outsiders("PATCH", "obligation changed", DUTY, {"status": "done"}),
    ]


def allocation_writes() -> list[Case]:
    new, made = UNDER + "allocations/", {f"INSERT {SHARES}": 1}
    changed = {f"UPDATE {SHARES}": 1}
    every = {
        "cost_group": "400",
        "description": " Works ",
        "amount": "1000.005",
        "eligible_amount": "900",
        "eligibility": "partially_eligible",
        "reason": "r",
        "source_kind": "boq",
        "source_ref_id": UNKNOWN,
    }
    return [
        post("allocation: the defaults", new, {}, leaves=made),
        post("allocation: every field", new, every, leaves=made),
        post("allocation: more eligible than spent", new, {"amount": 1, "eligible_amount": 2}, 400, by="python"),
        post("allocation: a negative amount", new, {"amount": -1}, 422, by="python"),
        post("allocation: by a viewer", new, {}, 403, who="viewer"),
        post("allocation: at once", new, {}, together=4),
        *outsiders("POST", "allocation", new, {}),
        patch("allocation changed", SHARE, {"amount": "200.005", "source_ref_id": None}, leaves=changed),
        patch("allocation: no change", SHARE, {}, leaves={}),
        patch("allocation: the same amount", SHARE, {"amount": "100.00"}, leaves={}),
        patch("allocation: more eligible than spent", SHARE, {"eligible_amount": "100.01"}, 400, by="python"),
        patch("allocation: a null", SHARE, {"amount": None}, 500, by="python"),
        patch("allocation: changed at once", SHARE, {"reason": "together"}, together=4),
        *outsiders("PATCH", "allocation changed", SHARE, {"reason": "x"}),
        delete("allocation deleted", SHARE, leaves={f"DELETE {SHARES}": 1}, who="manager"),
        delete("allocation: deleted by an editor", SHARE, 403),
        delete("allocation: deleted twice", SHARE, again=404, who="manager"),
        *outsiders("DELETE", "allocation deleted", SHARE, None),
    ]


WRITES = [
    *programme_writes(),
    *application_writes(),
    *award_writes(),
    *draw_writes(),
    *proof_writes(),
    *duty_writes(),
    *allocation_writes(),
]
CASES = [
    Case(
        "programmes",
        CATALOGUE,
        check=lambda body: [row["code"] for row in body["items"]] == ["C-30", "A-20", "B-10", "Z-99"],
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
    *of_application("detail", ""),
    *details(),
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
    *WRITES,
]
EMPTY = [Case("no programmes", CATALOGUE, check=lambda body: body["total"] == 0)]

# Python changes the row once for what was sent and once for what follows from it.
IN_STEPS = {
    "POST /api/v1/funding/disbursements/{disbursement_id}/receipt",
    "POST /api/v1/funding/proofs/{proof_id}/accept",
}
