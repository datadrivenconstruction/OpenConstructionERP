"""Contracts: the register, one contract and what hangs on it, the claims and two summaries."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import shipped
from frozen import freeze
from kit import Case, World

TABLES = [
    "oe_contracts_certificate_line",
    "oe_tax_withholding_statutory_line",
    "oe_tax_withholding_statutory_calc",
    "oe_contracts_progress_claim_line",
    "oe_contracts_progress_claim",
    "oe_contracts_party",
    "oe_contracts_document",
    "oe_contracts_milestone",
    "oe_contracts_eot_claim",
    "oe_contracts_security",
    "oe_contracts_final_account",
    "oe_contracts_retention_schedule",
    "oe_contracts_fee_structure",
    "oe_contracts_gainshare_configuration",
    "oe_contracts_ld_clause",
    "oe_contracts_type_configuration",
    "oe_contracts_contract_line",
    "oe_contracts_contract",
    "oe_contracts_template_clause",
    "oe_contracts_template",
    "oe_subcontractors_subcontractor",
    "oe_contacts_contact",
    "oe_schedule_schedule",
    "oe_schedule_activity",
    "oe_contracts_retention_release",
    "oe_changeorders_order",
    "oe_variations_order",
    "oe_contracts_sov_allocation",
    "oe_price_index_point",
    "oe_price_index_series",
    "oe_contracts_template",
    "oe_contracts_template_clause",
]
ROOT = "/api/v1/contracts"
CONTRACTS = ROOT + "/contracts"
START = datetime(2026, 4, 5, 6, 7, 8, tzinfo=UTC)
ID = "c0417ac7-0000-4000-8000-0000000000{:02}"
FULL, BARE, FOREIGN, ARCHIVED, LEGACY, SPELLED, UNNAMED = (ID.format(i) for i in range(7))
CLAIM, DISPUTED, FOREIGN_CLAIM = (ID.format(i) for i in range(10, 13))
PARTY, DOCUMENT, MILESTONE, EXTENSION, ACCOUNT, SCHEDULE, FEE, GAINSHARE, DAMAGES = (
    ID.format(i) for i in range(20, 29)
)
COMPANY, PERSON, REGISTERED, TRADE = (ID.format(i) for i in range(30, 34))
UNKNOWN = ID.format(99)

#: The record each route with an id reads in the general cases.
_OF_FULL = ("", "/lines", "/counterparty", "/parties", "/documents", "/milestones", "/milestone-schedule")
BASE = {
    **{f"{CONTRACTS}/{{contract_id}}{tail}": f"{CONTRACTS}/{FULL}{tail}" for tail in _OF_FULL},
    f"{CONTRACTS}/{{contract_id}}/eot-claims": f"{CONTRACTS}/{FULL}/eot-claims",
    f"{CONTRACTS}/{{contract_id}}/eot-summary": f"{CONTRACTS}/{FULL}/eot-summary",
    f"{CONTRACTS}/parties/{{party_id}}": f"{CONTRACTS}/parties/{PARTY}",
    f"{CONTRACTS}/documents/{{document_id}}": f"{CONTRACTS}/documents/{DOCUMENT}",
    f"{CONTRACTS}/milestones/{{milestone_id}}": f"{CONTRACTS}/milestones/{MILESTONE}",
    f"{CONTRACTS}/eot-claims/{{eot_id}}": f"{CONTRACTS}/eot-claims/{EXTENSION}",
    f"GET {CONTRACTS}/securities/{{security_id}}": f"{CONTRACTS}/securities/{ID.format(50)}",
    f"{ROOT}/progress-claims/": f"{ROOT}/progress-claims/?contract_id={FULL}",
    f"{ROOT}/progress-claims/{{claim_id}}": f"{ROOT}/progress-claims/{CLAIM}",
    f"{ROOT}/progress-claims/{{claim_id}}/lines": f"{ROOT}/progress-claims/{CLAIM}/lines",
    f"{ROOT}/final-accounts/{{account_id}}": f"{ROOT}/final-accounts/{ACCOUNT}",
    f"{ROOT}/retention-schedules/{{schedule_id}}": f"{ROOT}/retention-schedules/{SCHEDULE}",
    f"{ROOT}/fee-structures/{{fee_id}}": f"{ROOT}/fee-structures/{FEE}",
    f"{ROOT}/gainshare-configurations/{{config_id}}": f"{ROOT}/gainshare-configurations/{GAINSHARE}",
    f"{ROOT}/ld-clauses/{{ld_id}}": f"{ROOT}/ld-clauses/{DAMAGES}",
}

_MANY = """
    INSERT INTO oe_contracts_contract (id, created_at, updated_at, project_id, code, title, contract_type,
        counterparty_type, total_value, currency, retention_percent, retention_release_event, status)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2,
           'C-' || lpad(i::text, 6, '0'), 'contract ' || i, CASE WHEN i % 3 = 0 THEN 'lump_sum' ELSE 'gmp' END,
           CASE WHEN i % 2 = 0 THEN 'client' ELSE 'subcontractor' END, i / 7.0, 'EUR', i % 11,
           'substantial_completion', CASE i % 3 WHEN 0 THEN 'draft' ELSE 'active' END
      FROM generate_series(1, $3::int) AS i"""


def when(minutes: int) -> dict[str, datetime]:
    return {"created_at": START + timedelta(days=1, minutes=minutes), "updated_at": START}


async def contract(world: World, id: str, project: str, code: str, at: int, **values: Any) -> None:
    row = {
        "id": id,
        "project_id": world.projects[project],
        "code": code,
        "title": code,
        "contract_type": "lump_sum",
        "counterparty_type": "client",
        "total_value": Decimal("0"),
        "currency": "EUR",
        "retention_percent": Decimal("0"),
        "retention_release_event": "substantial_completion",
        "status": "draft",
        **when(at),
        **values,
    }
    await world.add("oe_contracts_contract", **row)


async def people(world: World) -> None:
    contact = {"contact_type": "client", "is_platform_user": False, "is_active": True}
    await world.add("oe_contacts_contact", id=COMPANY, company_name="Müller Bau GmbH ", first_name="Jo", **contact)
    await world.add("oe_contacts_contact", id=PERSON, company_name="", first_name="Zoë", last_name=None, **contact)
    await world.add("oe_contacts_contact", id=REGISTERED, legal_name="Ελληνική ΑΕ", **contact)
    await world.add(
        "oe_subcontractors_subcontractor",
        id=TRADE,
        legal_name="Dach & Fach KG",
        trade_name="",
        prequalification_status="approved",
        is_active=True,
    )


async def claims(world: World, lines: list[str]) -> None:
    head = {
        "contract_id": FULL,
        "gross_amount": Decimal("1000.5"),
        "retention_amount": Decimal("50.025"),
        "prior_claims_total": Decimal("0"),
        "net_due": Decimal("950.4750"),
        "currency": "EUR",
    }
    await world.add(
        "oe_contracts_progress_claim",
        id=CLAIM,
        claim_number="AR-01",
        status="approved",
        period_start="2026-03-01",
        period_end="2026-03-31",
        claim_date="2026-04-01",
        submitted_at="2026-04-02T03:04:05+00:00",
        period_from=date(2026, 3, 1),
        period_to=date(2026, 3, 31),
        application_date=date(2026, 4, 1),
        completed_stored_to_date=Decimal("1000.5"),
        retention_held_to_date=Decimal("-0.0001"),
        submitted_gross_amount=Decimal("1100"),
        metadata='{"b": [1, 2.50], "a": "Ü"}',
        **head,
        **when(1),
    )
    await world.add("oe_contracts_progress_claim", id=DISPUTED, claim_number="AR-02", status="draft", **head, **when(2))
    figures = {
        "period_completed_qty": Decimal("10"),
        "period_completed_value": Decimal("1234.5678"),
        "period_completed_pct": Decimal("12.5"),
        "cumulative_completed_value": Decimal("1234.5678"),
    }
    for at, line in enumerate(lines):
        extra: dict[str, Any] = {}
        if at == 0:
            extra = {"assessed_qty": Decimal("9.5"), "certified_qty": Decimal("9.5"), "submitted_qty": Decimal("10")}
        if at == 1:
            extra = {"assessed_recorded_at": START, "prior_completed_value": Decimal("0")}
        await world.add(
            "oe_contracts_progress_claim_line", progress_claim_id=CLAIM, contract_line_id=line, **figures, **extra
        )
    # Certified above what was assessed: the finding Python words.
    await world.add(
        "oe_contracts_progress_claim_line",
        progress_claim_id=DISPUTED,
        contract_line_id=lines[0],
        assessed_qty=Decimal("5"),
        certified_qty=Decimal("6"),
        **figures,
    )
    await world.add(
        "oe_contracts_progress_claim",
        id=FOREIGN_CLAIM,
        claim_number="F-1",
        status="draft",
        **{**head, "contract_id": FOREIGN},
        **when(3),
    )


async def children(world: World) -> None:
    for at, (role, kind, party, shown) in enumerate(
        (
            ("client", "contact", COMPANY, "as written"),
            ("architect", "contact", PERSON, ""),
            ("engineer", "contact", REGISTERED, ""),
            ("contractor", "subcontractor", TRADE, "Dach"),
            ("manager", "user", world.people["ben"], ""),
            ("notary", "external", None, "Dr. Süß"),
            ("witness", "none", None, ""),
            ("guarantor", "contact", UNKNOWN, ""),
        )
    ):
        await world.add(
            "oe_contracts_party",
            **({"id": PARTY} if at == 0 else {}),
            contract_id=FULL,
            party_role=role,
            party_type=kind,
            party_id=party,
            display_name=shown,
            is_primary=at in (3, 4),
            contact_details='{"phone": "+49 1", "n": 1.50}',
            **when(at),
        )
    for at, role in enumerate(("signed", "annex", "annex")):
        await world.add(
            "oe_contracts_document",
            **({"id": DOCUMENT} if at == 0 else {}),
            contract_id=FULL,
            document_id=UNKNOWN if at == 1 else None,
            doc_role=role,
            title=f"Anlage {at}",
            version="1.0",
            **when(at),
        )
    for at, (value, share) in enumerate(
        ((Decimal("0"), None), (Decimal("2500.5"), Decimal("10")), (None, Decimal("12.5")), (None, None))
    ):
        await world.add(
            "oe_contracts_milestone",
            **({"id": MILESTONE} if at == 1 else {}),
            contract_id=FULL,
            code=f"M-{at}",
            name=f"Abnahme {at}",
            planned_date=None if at == 3 else f"2026-0{at + 5}-01",
            value=value,
            percent_of_contract=share,
            trigger="date",
            status="planned",
            lag_days=-at,
            payment_terms_days=30 if at else None,
            **when(at),
        )
    for at, (status, claimed, granted, revised) in enumerate(
        (
            ("draft", 5, 0, None),
            ("granted", 10, 8, "2026-09-01"),
            ("partially_granted", 7, 3, "2026-08-15"),
            ("rejected", 4, 4, ""),
            ("under_review", 0, 0, None),
            ("withdrawn", 2, 0, "2026-07-01"),
        )
    ):
        await world.add(
            "oe_contracts_eot_claim",
            **({"id": EXTENSION} if at == 1 else {}),
            contract_id=FULL,
            eot_number=f"EOT-{at}",
            cause_category="weather",
            description="Regen",
            days_claimed=claimed,
            days_granted=granted,
            status=status,
            revised_completion_date=revised,
            **when(at),
        )


async def singles(world: World) -> None:
    await world.add(
        "oe_contracts_final_account",
        id=ACCOUNT,
        contract_id=FULL,
        final_contract_value=Decimal("100000.1"),
        total_paid=Decimal("0"),
        retention_held=Decimal("5000.005"),
        retention_released=Decimal("0"),
        final_balance=Decimal("-12.34"),
        status="draft",
        notes="Schluss",
    )
    await world.add(
        "oe_contracts_retention_schedule",
        id=SCHEDULE,
        contract_id=FULL,
        accrual_rule='{"percent": 5.0, "cap": "10.00"}',
        release_rule="{}",
    )
    await world.add(
        "oe_contracts_fee_structure",
        id=FEE,
        contract_id=FULL,
        fee_type="percentage",
        fee_percent=Decimal("7.5"),
        sliding_scale='[{"upto": 1000000, "percent": 8.0}]',
        max_fee=Decimal("0"),
    )
    await world.add(
        "oe_contracts_gainshare_configuration",
        id=GAINSHARE,
        contract_id=FULL,
        target_cost=Decimal("1000000"),
        gmp_cap=Decimal("1100000.55"),
        savings_split_owner_pct=Decimal("60"),
        savings_split_contractor_pct=Decimal("40"),
        overrun_responsibility="contractor",
    )
    await world.add(
        "oe_contracts_ld_clause",
        id=DAMAGES,
        contract_id=FULL,
        per_day_amount=Decimal("250"),
        currency="EUR",
        enforcement_status="active",
    )
    for kind, name in (("gmp", "GMP"), ("lump_sum", "Pauschal")):
        await world.add(
            "oe_contracts_type_configuration",
            contract_type=kind,
            display_name=name,
            allowed_fields='["a", "b"]',
            default_fee_structure='{"percent": 5}',
            schema_version="1",
        )


async def add_spelled(world: World) -> None:
    """A spelling only Python folds, added after the general cases of the routes have run."""
    await contract(world, SPELLED, "company", "S-1", 1, retention_release_event=" Handover")


#: A contract per project for the writes, so that the lists of the reads stay as they are.
WRITTEN_IN = ("shared", "own", "company", "foreign", "archived")
WC = {name: ID.format(40 + at) for at, name in enumerate(WRITTEN_IN)}
FEES, GAINS, CLAUSES = "fee-structures", "gainshare-configurations", "ld-clauses"
#: Records in the contract of "shared" that the writes refuse or treat apart.
REGISTERED_BOND, GRANTED, SUBMITTED = (ID.format(i) for i in range(50, 53))
SENT, WAIVED, RULED, AGREED, AGREED_IN, FRAMEWORK = (ID.format(i) for i in range(53, 59))
# Further states, each a record of the shared project.
DISPUTED_FINAL, DISPUTED_IN, CLOSED_FINAL, CLOSED_IN = (ID.format(i) for i in range(60, 64))
EOT_PART, EOT_NO, EOT_GONE, EOT_REVIEW, REJECTED = (ID.format(i) for i in range(64, 69))
BILLED_IN, BILLED_LINE, BILLED_CLAIM = (ID.format(i) for i in range(69, 72))


PAY_IN, DUE, TO_APPROVE, TO_REJECT, TO_PAY = (ID.format(i) for i in range(70, 75))


PLANNED, BARE_PLAN, PLAN_SCHEDULE, DONE_ACTIVITY = (ID.format(i) for i in range(75, 79))
PLANNED_RATE = ID.format(95)


async def to_payment_plan(world: World) -> None:
    """A draft whose plan breaks every rule that needs no law, and one without instalments."""
    terms = '{"payment_terms": {"payment_period_days": 14}}'
    # A project of its own: other cases count the schedules of "shared". Its subdivision has a deposit limit.
    project = str(uuid.uuid5(uuid.NAMESPACE_URL, "plan_case"))
    await world.db.execute(
        "INSERT INTO oe_projects_project SELECT (json_populate_record(p, json_build_object('id', $1::text, "
        "'name', 'plan_case', 'subdivision_code', 'US-CA'))).* FROM oe_projects_project p WHERE p.id = $2",
        project,
        world.projects["shared"],
    )
    world.projects["plan_case"] = project
    await contract(world, PLANNED, "plan_case", "W-plan", 115, total_value=Decimal("1000"), terms=terms)
    await contract(world, BARE_PLAN, "plan_case", "W-noplan", 116)
    await world.add(
        "oe_schedule_schedule", id=PLAN_SCHEDULE, project_id=project, name="plan", description="", status="draft"
    )
    await world.add(
        "oe_schedule_activity",
        id=DONE_ACTIVITY,
        schedule_id=PLAN_SCHEDULE,
        name="Rohbau fertig",
        description="",
        wbs_code="1",
        start_date="2026-03-01",
        end_date="2026-03-02",
        duration_days=1,
        progress_pct="100",
        status="completed",
        activity_type="milestone",
        color="#000000",
        sort_order=1,
        bim_element_ids="[]",
    )
    for code, percent, more in (
        ("A", "20", {"trigger": "completion", "planned_date": "2026-01-10", "client_visible": True}),
        ("B", "30", {"trigger": "completion", "activity_id": DONE_ACTIVITY, "lag_days": 7}),
        ("C", "10.5", {"trigger": "date", "status": "reached", "reached_at": "2026-02-01T10:00:00+00:00"}),
        ("D", "15", {"trigger": "date", "kind": "deposit"}),
    ):
        values = {"code": code, "name": f"Rate {code}", "percent_of_contract": Decimal(percent), **more}
        if code == "A":
            values["id"] = PLANNED_RATE
        await world.add("oe_contracts_milestone", contract_id=PLANNED, **values)


OPEN_LINE, PAID_LINE, PAY_POSITION = (ID.format(i) for i in range(79, 82))
CERT_DUE, CERT_BARE, CERT_LINES, CERT_OPEN = (ID.format(i) for i in range(14, 18))


async def to_value(world: World) -> None:
    """A line of a submitted claim and one of a certified claim, neither valued yet."""
    money = {name: Decimal("100") for name in ("period_completed_value", "cumulative_completed_value")}
    await world.add(
        "oe_contracts_contract_line",
        id=PAY_POSITION,
        contract_id=PAY_IN,
        code="01",
        description="Dach",
        line_type="work",
        unit="m2",
        quantity=Decimal("10"),
        unit_rate=Decimal("10"),
        total_value=Decimal("100"),
        order_index=1,
    )
    figures = {"period_completed_qty": Decimal("10"), "period_completed_pct": Decimal("100"), **money}
    for line, claim in ((OPEN_LINE, TO_APPROVE), (PAID_LINE, TO_PAY)):
        await world.add(
            "oe_contracts_progress_claim_line",
            id=line,
            progress_claim_id=claim,
            contract_line_id=PAY_POSITION,
            **figures,
        )


async def to_write(world: World) -> None:
    security = {"security_type": "insurance_car", "provider_name": "Alte Leipziger", "amount": Decimal("5000.5")}
    extension = {"cause_category": "weather", "description": "Regen", "days_claimed": 9, "days_granted": 0}
    fee = {"fee_type": "fixed", "fee_percent": Decimal("1.5")}
    split = dict.fromkeys(("target_cost", "gmp_cap"), Decimal("100"))
    split |= dict.fromkeys(("savings_split_owner_pct", "savings_split_contractor_pct"), Decimal("50"))
    nothing = dict.fromkeys(("gross_amount", "retention_amount", "prior_claims_total", "net_due"), Decimal("0"))
    nothing |= {"currency": "EUR", "metadata": "{}"}
    amounts = ("final_contract_value", "total_paid", "retention_held", "retention_released", "final_balance")
    final = {name: Decimal("10.5") for name in amounts}
    for at, project in enumerate(WRITTEN_IN):
        of = {"contract_id": WC[project]}
        await contract(world, WC[project], project, f"W-{project}", 100 + at)
        rows = {
            "fee_id": ("fee_structure", {**fee, "sliding_scale": '[{"upto": 10, "percent": 8.0}]'}),
            "config_id": ("gainshare_configuration", {**split, "overrun_responsibility": "shared"}),
            "ld_id": ("ld_clause", {"currency": "EUR", "per_day_amount": Decimal("5"), "enforcement_status": "active"}),
            "document_id": ("document", {"doc_role": "annex", "title": "Anlage", "metadata": '{"a": 1, "b": "Ü"}'}),
            "security_id": ("security", {**security, "metadata": '{"a": 1}'}),
            "eot_id": ("eot_claim", {**extension, "eot_number": "EOT-0007", "status": "draft"}),
            "milestone_id": ("milestone", {"code": "W-1", "name": "Rohbau"}),
            "party_id": ("party", {"party_role": "other", "display_name": "Büro", "contact_details": '{"a": 1}'}),
            "claim_id": ("progress_claim", {**nothing, "claim_number": "PC-0004", "status": "draft"}),
            "account_id": ("final_account", {**final, "status": "draft", "notes": "offen"}),
            "schedule_id": ("retention_schedule", {"accrual_rule": "{}", "release_rule": '{"a": 1}'}),
        }
        for param, (table, values) in rows.items():
            world.objects[f"{param}_{project}"] = await world.add(f"oe_contracts_{table}", **of, **values)
    world.objects["contract_write"] = WC["shared"]
    shared = {"contract_id": WC["shared"]}
    await world.add(
        "oe_contracts_security", id=REGISTERED_BOND, guarantee_id=ID.format(98), **shared, **security, metadata="{}"
    )
    for id, status, number in ((GRANTED, "granted", "EOT-0012"), (SUBMITTED, "submitted", "EOT-x")):
        await world.add("oe_contracts_eot_claim", id=id, eot_number=number, status=status, **shared, **extension)
    waiver = (
        '{"lien_waivers": [{"waiver_type": "conditional_partial", "through_date": "2026-03-31", "amount": "100", '
        '"signed_by": "A. Maurer", "attached_at": "2026-04-01T08:00:00+00:00"}], "note": "Ü"}'
    )
    for id, number, metadata in ((SENT, "PC-0001", "{}"), (WAIVED, "PC-0002", waiver)):
        values = {**nothing, "claim_number": number, "status": "submitted", "metadata": metadata}
        await world.add("oe_contracts_progress_claim", id=id, **shared, **values)
    rule = '{"tiers": [{"from_percent_complete": 0, "rate": 5}]}'
    # A contract without a claim past draft, or the retention engine holds the rule as it is.
    await world.add(
        "oe_contracts_retention_schedule", id=RULED, contract_id=WC["own"], accrual_rule=rule, release_rule="{}"
    )
    await contract(world, AGREED_IN, "shared", "W-agreed", 110)
    await world.add("oe_contracts_final_account", id=AGREED, contract_id=AGREED_IN, status="agreed", **final)
    await contract(world, FRAMEWORK, "shared", "W-framework", 111, contract_type="framework")
    for id, within, status, at in (
        (DISPUTED_FINAL, DISPUTED_IN, "disputed", 112),
        (CLOSED_FINAL, CLOSED_IN, "closed", 113),
    ):
        await contract(world, within, "shared", f"W-{status}", at)
        await world.add("oe_contracts_final_account", id=id, contract_id=within, status=status, **final)
    for id, status in (
        (EOT_PART, "partially_granted"),
        (EOT_NO, "rejected"),
        (EOT_GONE, "withdrawn"),
        (EOT_REVIEW, "under_review"),
    ):
        number = f"EOT-{status}"
        await world.add("oe_contracts_eot_claim", id=id, eot_number=number, status=status, **shared, **extension)
    values = {**nothing, "claim_number": "PC-rejected", "status": "rejected"}
    await world.add("oe_contracts_progress_claim", id=REJECTED, **shared, **values)
    # Claims that only change status, on a contract of their own so that no other case counts them.
    await contract(world, PAY_IN, "shared", "W-pay", 114)
    await world.add("oe_contracts_milestone", id=DUE, contract_id=PAY_IN, code="W-due", name="Dach", status="reached")
    for id, number, status, milestone in (
        (TO_APPROVE, "PC-0001", "submitted", None),
        (TO_REJECT, "PC-0002", "approved", None),
        (TO_PAY, "PC-0003", "certified", DUE),
    ):
        values = {**nothing, "claim_number": number, "status": status, "milestone_id": milestone}
        await world.add("oe_contracts_progress_claim", id=id, contract_id=PAY_IN, **values)


async def to_plan(world: World) -> None:
    """A line of each contract written in, a billed one, and a schedule for the instalments of "own"."""
    line = {"code": "09", "description": "Putz", "line_type": "work", "unit": "m2", "order_index": 1}
    for project in WRITTEN_IN:
        world.objects[f"line_id_{project}"] = await world.fill(
            "oe_contracts_contract_line", contract_id=WC[project], **line
        )
    # The contract of "own" is in force further down, so the line that may change lies in a draft beside it.
    world.objects["line_in_force"] = world.objects["line_id_own"]
    await contract(world, OPEN_IN_OWN, "own", "W-open", 121)
    world.objects["line_id_own"] = await world.fill("oe_contracts_contract_line", contract_id=OPEN_IN_OWN, **line)
    await contract(world, BILLED_IN, "shared", "W-billed", 120)
    await world.fill("oe_contracts_contract_line", id=BILLED_LINE, contract_id=BILLED_IN, **line)
    await world.fill(
        "oe_contracts_progress_claim", id=BILLED_CLAIM, contract_id=BILLED_IN, claim_number="B-1", status="draft"
    )
    await world.fill("oe_contracts_progress_claim_line", progress_claim_id=BILLED_CLAIM, contract_line_id=BILLED_LINE)
    plan = await world.fill("oe_schedule_schedule", project_id=world.projects["own"], name="Bau")
    for key, kind, status, progress, told in (
        ("open", "milestone", "not_started", "0", "{}"),
        ("done", "finish_milestone", "completed", "100", '{"milestone_reached_at": "2026-05-04"}'),
        ("full", "start_milestone", "in_progress", "100.0", "{}"),
        ("task", "task", "completed", "100", "{}"),
    ):
        world.objects[f"activity_{key}"] = await world.fill(
            "oe_schedule_activity",
            schedule_id=plan,
            name=key,
            activity_type=kind,
            status=status,
            progress_pct=progress,
            start_date="2026-04-01",
            end_date="2026-04-30",
            metadata=told,
        )
    for key, trigger, status, contract_id in (
        ("due", "completion", "pending", WC["own"]),
        ("fixed", "date", "pending", WC["own"]),
        ("done", "completion", "reached", WC["own"]),
    ):
        world.objects[f"instalment_{key}"] = await world.fill(
            "oe_contracts_milestone",
            contract_id=contract_id,
            code=key,
            name=key,
            trigger=trigger,
            status=status,
            planned_date="2026-06-15",
            lag_days=3,
            reached_at="2026-03-01" if status == "reached" else None,
        )
    await world.db.execute(
        "UPDATE oe_contracts_contract SET status = 'active', terms = $2::json WHERE id = $1",
        WC["own"],
        '{"payment_terms": {"payment_period_days": "30"}}',
    )


GMP, MADE, VALUED, FELL, PRIOR, PRINTED = (ID.format(i) for i in range(80, 86))
TEMPLATE, DRAFTED, NEXT = (ID.format(i) for i in range(86, 89))


async def templates(world: World) -> None:
    """Authored paper in every state: published with a newer draft, a draft, archived, and one of odd spellings."""
    signed = "2026-04-05T06:07:08+00:00"
    for id, code, number, status, more in (
        (TEMPLATE, "HAUS-1", 1, "published", {"published_at": signed, "published_by": world.people["ann"]}),
        (None, "HAUS-1", 2, "archived", {"published_at": "2026-04-05T06:07:08.000120+00:00"}),
        (NEXT, "HAUS-1", 3, "draft", {}),
        (DRAFTED, "Ü-Entwurf", 1, "draft", {"retention_release_event": "handover"}),
        (None, "alt", 1, "archived", {}),
        (None, "zwei", 1, "draft", {}),
        (None, "zwei", 2, "draft", {}),
        (None, "fremd", 1, "published", {"published_at": "2026-04-05 06:07"}),
    ):
        await world.add(
            "oe_contracts_template",
            **({"id": id} if id else {}),
            code=code,
            version=number,
            lineage_id=ID.format(89),
            status=status,
            name=f'Vertrag "{code}" {number}',
            family="haus",
            description="Straße\n",
            derived_from_builtin="fidic-red" if number == 1 else None,
            metadata='{"b": 1.50, "a": "Ü"}',
            **{"retention_release_event": "substantial_completion", **more},
            **when(number),
        )
    for template, at, number, risk in (
        (TEMPLATE, 1, "14.3", "high"),
        (TEMPLATE, 0, "X7", "none"),
        (TEMPLATE, 1, "2.32", "low"),
        (NEXT, 0, "1", "none"),
    ):
        await world.add(
            "oe_contracts_template_clause",
            template_id=template,
            number=number,
            title=f"Klausel {number}",
            body="Der Auftragnehmer …",
            sort_order=at,
            risk_level=risk,
            risk_note="",
            is_optional=risk == "low",
        )


async def valued(world: World) -> None:
    """A guaranteed maximum price with a schedule of three lines, claimed three times."""
    await contract(world, GMP, "shared", "G-1", 120, contract_type="gmp", total_value=Decimal("1000000"))
    await world.add(
        "oe_contracts_gainshare_configuration",
        contract_id=GMP,
        target_cost=Decimal("1000000"),
        gmp_cap=Decimal("1100000.55"),
        savings_split_owner_pct=Decimal("62.5"),
        savings_split_contractor_pct=Decimal("37.5"),
        overrun_responsibility="contractor",
    )
    security = {"provider_name": "Bank", "currency": "EUR", "contract_id": GMP}
    for at, (kind, status, amount) in enumerate(
        (
            ("performance_bond", "active", "1000.5"),
            ("advance_payment_bond", "expired", "99"),
            ("insurance_car", "active", "0"),
            ("performance_bond", "active", "0.0001"),
        )
    ):
        await world.add(
            "oe_contracts_security", security_type=kind, status=status, amount=Decimal(amount), **security, **when(at)
        )
    lines = [
        await world.add(
            "oe_contracts_contract_line",
            contract_id=GMP,
            code=code,
            description=text,
            line_type="work",
            unit=unit,
            quantity=Decimal("10"),
            unit_rate=Decimal(rate),
            total_value=Decimal("0"),
            order_index=0,
        )
        for code, text, unit, rate in (("01", "Aushub", "m³", "12.345"), ("", "", None, "0"), ("02", "", "t", "3"))
    ]
    money = dict.fromkeys(("gross_amount", "retention_amount", "prior_claims_total", "net_due"), Decimal("0"))
    waivers = '{"lien_waivers": [{"amount": "100", "waiver_type": "conditional_partial"}, {}], "valuation_note": ""}'
    for at, (id, status, metadata) in enumerate(
        (
            (PRIOR, "paid", "{}"),
            (MADE, "rejected", '{"lien_waivers": null}'),
            (VALUED, "submitted", waivers),
            (FELL, "draft", '{"valuation_note": "Aufmaß berichtigt", "lien_waivers": "none"}'),
            (PRINTED, "draft", '{"valuation_note": " "}'),
        )
    ):
        await world.add(
            "oe_contracts_progress_claim",
            id=id,
            contract_id=GMP,
            claim_number=f"V-{at}",
            status=status,
            currency="EUR",
            metadata=metadata,
            **money,
            **when(at),
        )
    for claim, line, cumulative, more in (
        (PRIOR, 0, "100", {"certified_qty": Decimal("2.5"), "assessed_qty": Decimal("3")}),
        (MADE, 0, "999999", {"certified_qty": Decimal("7"), "assessed_qty": Decimal("7")}),
        (VALUED, 0, "250.5", {"certified_qty": Decimal("3.3333"), "assessed_qty": Decimal("4")}),
        (VALUED, 1, "50", {"assessed_qty": Decimal(1), "submitted_qty": Decimal(2), "submitted_value": Decimal(20)}),
        (VALUED, 2, "0", {"certified_recorded_at": START}),
        (FELL, 0, "200", {}),
        (PRINTED, 0, "150", {}),
    ):
        await world.add(
            "oe_contracts_progress_claim_line",
            progress_claim_id=claim,
            contract_line_id=lines[line],
            period_completed_qty=Decimal("5"),
            period_completed_value=Decimal("61.7250"),
            period_completed_pct=Decimal("0"),
            cumulative_completed_value=Decimal(cumulative),
            **more,
        )


async def to_certify(world: World) -> None:
    """Approved claims: one without lines, one whose line is valued as billed, one the engine has not worked out."""
    await world.add("oe_contracts_milestone", id=CERT_DUE, contract_id=PAY_IN, code="W-cert", name="First")
    zero = dict.fromkeys(("retention_amount", "prior_claims_total"), Decimal("0"))
    money = dict.fromkeys(("gross_amount", "net_due"), Decimal("100"))
    frozen = {"completed_stored_to_date": Decimal("100"), "retention_held_to_date": Decimal("0")}
    head = {**zero, **money, "contract_id": PAY_IN, "status": "approved", "currency": "EUR"}
    for id, number, more in (
        (CERT_BARE, "PC-0011", {**frozen, "milestone_id": CERT_DUE, "metadata": '{"note": "Ü"}'}),
        (CERT_LINES, "PC-0012", {**frozen, "metadata": "{}"}),
        (CERT_OPEN, "PC-0013", {"metadata": "{}"}),
    ):
        await world.add("oe_contracts_progress_claim", id=id, claim_number=number, **head, **more)
    value = dict.fromkeys(("period_completed_value", "cumulative_completed_value"), Decimal("100"))
    quantity = dict.fromkeys(("period_completed_qty", "certified_qty"), Decimal("10"))
    await world.add(
        "oe_contracts_progress_claim_line",
        progress_claim_id=CERT_LINES,
        contract_line_id=PAY_POSITION,
        period_completed_pct=Decimal("100"),
        **value,
        **quantity,
    )


# ── The payment breakdown ────────────────────────────────────────────────

SOV, BILL, SECTION, P_SPLIT, P_LINKED, P_FREE = (ID.format(i) for i in range(83, 89))
L_HALF, L_REST, L_LINK, L_OPEN, L_ADJUSTS = (ID.format(i) for i in range(89, 94))


async def to_break(world: World) -> None:
    """A bill and a contract that covers it in every way a line can: shares, one link, none, an adjustment."""
    project = world.projects["shared"]
    await world.add(
        "oe_boq_boq", id=BILL, project_id=project, name="LV Süd", description="", status="draft",
        is_locked=False, metadata="{}",
    )  # fmt: skip
    rows = (
        (SECTION, None, "01", "Rohbau", "section", "0", "0", "0"),
        (P_SPLIT, SECTION, "01.010", "Beton", "m3", "10", "100.005", "1000.05"),
        (P_LINKED, SECTION, "01.020", "Schalung", "m2", "20", "5", "100"),
        (P_FREE, SECTION, "01.030", "Stahl", "kg", "3", "7", "21"),
    )
    for at, (id, parent, ordinal, text, unit, quantity, rate, total) in enumerate(rows):
        await world.add(
            "oe_boq_position", id=id, boq_id=BILL, parent_id=parent, ordinal=ordinal, description=text,
            unit=unit, quantity=quantity, unit_rate=rate, total=total, classification="{}", source="manual",
            cad_element_ids="[]", validation_status="pending", metadata="{}", sort_order=at, version=1,
        )  # fmt: skip
    await contract(world, SOV, "shared", "W-sov", 130, total_value=Decimal("2000"))
    lines = (
        (L_HALF, "L1", "600.0000", {}),
        (L_REST, "L2", "400.0000", {}),
        (L_LINK, "L3", "100.0000", {"boq_position_id": P_LINKED}),
        (L_OPEN, "L4", "50.0000", {"sov_basis": "manual"}),
        (L_ADJUSTS, "L5", "-5.0000", {"adjusts_line_id": L_OPEN}),
    )
    for at, (id, code, value, meta) in enumerate(lines):
        await world.add(
            "oe_contracts_contract_line", id=id, contract_id=SOV, code=code, description=f"Los {code}",
            line_type="work", unit="ls", quantity=Decimal("1"), unit_rate=Decimal(value),
            total_value=Decimal(value), order_index=at, metadata=json.dumps(meta), **when(at),
        )  # fmt: skip
    for line, basis, percent, amount in ((L_HALF, "percent", "60", "600.03"), (L_REST, "rest", "40", "400.02")):
        await world.add(
            "oe_contracts_sov_allocation", contract_id=SOV, contract_line_id=line, boq_position_id=P_SPLIT,
            basis=basis, share_percent=Decimal(percent), amount=Decimal(amount), source_total=Decimal("1000.05"),
            source_currency="EUR", source_quantity="10", source_unit="m3", source_ordinal="01.010",
        )  # fmt: skip
    await world.add(
        "oe_contracts_progress_claim_line", progress_claim_id=CLAIM, contract_line_id=L_LINK,
        period_completed_qty=Decimal("0"), period_completed_pct=Decimal("0"),
        period_completed_value=Decimal("0"), cumulative_completed_value=Decimal("0"),
    )  # fmt: skip


_BREAKDOWN = f"{CONTRACTS}/{SOV}/sov/breakdown"
_PREVIEW = _BREAKDOWN + "/preview"


def share(line: str, position: str, basis: str = "rest", value: Any = None) -> dict[str, Any]:
    return {"line": line, "boq_position_id": position, "basis": basis, "value": value}


_KEPT = [share(L_HALF, P_SPLIT, "percent", "60"), share(L_REST, P_SPLIT), share(L_LINK, P_LINKED)]


def preview(name: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    return Case(name, _PREVIEW, method="POST", body=body, expect=expect, **{"leaves": {}, **how})


def fresh(key: str, **values: Any) -> dict[str, Any]:
    return {"key": key, "code": "N1", **values}


BREAKDOWN_CASES = [
    Case("the breakdown", _BREAKDOWN, check=lambda body: body["line_count"] == 5 and len(body["positions"]) == 3),
    Case("the breakdown without positions", _BREAKDOWN + "?positions=false", check=lambda b: "positions" not in b),
    Case("the breakdown with a bill named", _BREAKDOWN + f"?boq_id={BILL}"),
    Case("the breakdown of a contract without a bill", f"{CONTRACTS}/{BARE}/sov/breakdown"),
    Case("the breakdown with an unknown bill", f"{CONTRACTS}/{BARE}/sov/breakdown?boq_id={UNKNOWN}"),
    Case("the breakdown of an unknown contract", f"{CONTRACTS}/{UNKNOWN}/sov/breakdown", expect=404, by="python"),
    Case("the breakdown for a stranger", _BREAKDOWN, expect=404, who="stranger"),
    Case("positions asked in another word", _BREAKDOWN + "?positions=perhaps", expect=422, by="python"),
    preview("the mapping as it is", {"rows": _KEPT, "manual_lines": [L_OPEN]}),
    preview("nothing mapped", {"boq_ids": [BILL]}),
    preview(
        "thirds by amount and rest",
        {
            "rows": [
                share(L_HALF, P_FREE, "amount", "7"),
                share(L_REST, P_FREE, "percent", "33.333333333"),
                share(L_OPEN, P_FREE),
            ]
        },
    ),
    preview(
        "more than the whole", {"rows": [share(L_HALF, P_SPLIT, "percent", 90), share(L_REST, P_SPLIT, "percent", 20)]}
    ),
    preview("two whole shares", {"rows": [share(L_HALF, P_FREE), share(L_REST, P_FREE, "percent", 100)]}),
    preview("an unknown line and a section", {"rows": [share(UNKNOWN, P_FREE), share(L_HALF, SECTION)]}),
    preview("a share said twice", {"rows": [share(L_HALF, P_FREE), share(L_HALF, P_FREE)]}),
    preview(
        "a new line from a position",
        {"rows": [share("new:1", P_FREE)], "new_lines": [fresh("new:1", description=" Stahl ", scope_section=" A ")]},
    ),
    preview(
        "new lines over the contract sum",
        {
            "rows": [share("new:1", P_FREE), share("new:2", P_LINKED)],
            "new_lines": [fresh("new:1"), fresh("new:2")],
            "new_line_values": "contract_sum",
        },
    ),
    preview("a new line with a stated value", {"new_lines": [fresh("new:1", value="12.345650")]}),
    preview("a new line without a value", {"new_lines": [fresh("new:1", value=0)]}),
    preview("a key that is not new", {"new_lines": [fresh("1")]}, 422, by="python"),
    preview("rows that are null", {"rows": None}, 422, by="python"),
    preview("a basis that is none", {"rows": [share(L_HALF, P_FREE, "half")]}, 422, by="python"),
    preview("a preview for a stranger", {}, 404, who="stranger"),
]
# States a contract moves through, one to copy from, and clause templates.
STATE_ID = "c0417ac7-0000-4000-8000-0000000001{:02}"
SUSPENDED, RUNNING, ENDED, WHOLE, WHOLE_LINE, PART_LINE, SHARED_LINE = (STATE_ID.format(i) for i in range(7))
TAKEN_OVER, WRITTEN, PUBLISHED, RETIRED, OPEN_IN_OWN, PAUSED = (STATE_ID.format(i) for i in range(7, 13))


async def to_move(world: World) -> None:
    await contract(world, SUSPENDED, "own", "W-suspended", 130, status="suspended")
    await contract(world, PAUSED, "plan_case", "W-paused", 134, status="suspended")
    await contract(world, RUNNING, "shared", "W-running", 131, status="active", total_value=Decimal("1000.5"))
    await contract(world, ENDED, "shared", "W-ended", 132, status="terminated")
    for key, activity in (("a", "done"), ("b", "full"), ("c", "open")):
        await world.fill(
            "oe_contracts_milestone",
            contract_id=SUSPENDED,
            code=key,
            name=key,
            trigger="completion",
            status="pending",
            activity_id=world.objects[f"activity_{activity}"],
            lag_days=3,
            reached_at=None,
        )
    await world.fill(
        "oe_contracts_progress_claim",
        contract_id=RUNNING,
        claim_number="R-1",
        status="paid",
        net_due=Decimal("400.25"),
    )
    await contract(
        world,
        WHOLE,
        "shared",
        "W-whole",
        133,
        title="Rohbau",
        counterparty_id=COMPANY,
        start_date="2026-01-01",
        total_value=Decimal("300"),
        retention_percent=Decimal("5"),
        retention_release_event="handover",
        pay_when_paid=True,
        status="active",
        signed_at="2026-01-02T00:00:00+00:00",
        terms='{"z": 1, "a": {"n": 0.10}}',
        tax_components='[{"code": "VAT", "rate": "19"}]',
        template_code="VOB",
        template_version=2,
        metadata='{"lien_waivers": [1], "note": "Ü", "retention_releases": []}',
    )
    whole = {"contract_id": WHOLE}
    for id, parent, code, worth in (
        (WHOLE_LINE, None, "01", "100"),
        (PART_LINE, WHOLE_LINE, "02", "120.5"),
        (SHARED_LINE, None, "03", "79.5"),
    ):
        await world.fill(
            "oe_contracts_contract_line",
            id=id,
            parent_line_id=parent,
            code=code,
            description=f"Putz {code}",
            quantity=Decimal("2"),
            total_value=Decimal(worth),
            order_index=1,
            cost_line_id=None,
            metadata='{"k": "Ü"}',
            **whole,
        )
    for line, position, share in ((WHOLE_LINE, 90, "100"), (PART_LINE, 91, "60"), (SHARED_LINE, 91, "40")):
        await world.fill(
            "oe_contracts_sov_allocation",
            contract_line_id=line,
            boq_position_id=ID.format(position),
            basis="percent",
            share_percent=Decimal(share),
            amount=Decimal(share),
            source_total=Decimal("100"),
            source_ordinal=f"0{position}",
            **whole,
        )
    await world.fill(
        "oe_contracts_retention_schedule", accrual_rule='{"tiers": []}', release_rule='{"a": 1.0}', **whole
    )
    await world.fill("oe_contracts_fee_structure", sliding_scale='[{"upto": 10}]', fee_type="fixed", **whole)
    await world.fill("oe_contracts_gainshare_configuration", overrun_responsibility="shared", **whole)
    for _ in range(2):
        await world.fill("oe_contracts_ld_clause", currency="EUR", enforcement_status="active", **whole)
    for id, code, version, status in (
        (RETIRED, "eigen", 1, "archived"),
        (PUBLISHED, "eigen", 2, "published"),
        (WRITTEN, "entwurf", 1, "draft"),
        (TAKEN_OVER, "leer", 1, "draft"),
    ):
        await world.fill(
            "oe_contracts_template",
            id=id,
            code=code,
            version=version,
            lineage_id=RETIRED if code == "eigen" else id,
            name=f"Vertrag {code}",
            family="vob",
            description="Süd",
            retention_release_event="handover" if status == "draft" else "final_completion",
            status=status,
            published_at="2026-05-01T08:09:10.120000+00:00" if status == "published" else None,
            published_by=None,
            derived_from_builtin=None,
            metadata='{"n": 1}',
        )
    for of in (PUBLISHED, WRITTEN):
        for at, number in ((2, "1.10"), (1, "7"), (2, "1.2")):
            await world.fill(
                "oe_contracts_template_clause",
                template_id=of,
                number=number,
                title=f"§ {number}",
                body="Text",
                sort_order=at,
                risk_level="high",
                risk_note="",
                is_optional=at == 1,
            )


R_BARE, R_PARTIED, R_CLAIMED, R_SENT_ON, R_BILLED, R_RUNNING = (
    f"c0417ac7-0000-4000-8000-0000000009{i:02}" for i in range(1, 7)
)


async def to_remove(world: World) -> None:
    """Drafts that may go and ones that may not, in the project of lead and ann."""
    for at, (id, status) in enumerate(
        (
            (R_BARE, "draft"),
            (R_PARTIED, "draft"),
            (R_CLAIMED, "draft"),
            (R_SENT_ON, "draft"),
            (R_BILLED, "draft"),
            (R_RUNNING, "active"),
        )
    ):
        await contract(world, id, "shared", f"R-{at}", 200 + at, status=status)
    await world.add("oe_contracts_party", contract_id=R_PARTIED, party_role="other", display_name="Weg")
    money = dict.fromkeys(("gross_amount", "retention_amount", "prior_claims_total", "net_due"), Decimal("0"))
    for of, status in ((R_CLAIMED, "draft"), (R_SENT_ON, "rejected")):
        await world.add(
            "oe_contracts_progress_claim", contract_id=of, claim_number="R-1", status=status, currency="EUR", **money
        )
    figures = dict.fromkeys(("quantity", "unit_rate", "total_value"), Decimal("1"))
    line = await world.add(
        "oe_contracts_contract_line",
        contract_id=R_BILLED,
        code="1",
        description="x",
        line_type="work",
        order_index=0,
        **figures,
    )
    claim = await world.add(
        "oe_contracts_progress_claim", contract_id=R_BILLED, claim_number="R-2", status="draft", currency="EUR", **money
    )
    columns = ("period_completed_qty", "period_completed_value", "period_completed_pct", "cumulative_completed_value")
    billed = dict.fromkeys(columns, Decimal("1"))
    await world.add("oe_contracts_progress_claim_line", progress_claim_id=claim, contract_line_id=line, **billed)


async def arrive(world: World) -> None:
    """A team for the project of the payment plans, the same people as in that of "shared"."""
    project = world.projects["plan_case"]
    team = await world.add("oe_teams_team", project_id=project, name="plan", metadata="{}")
    members = await world.db.fetch(
        "SELECT DISTINCT m.user_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id "
        "WHERE t.project_id = $1",
        world.projects["shared"],
    )
    for member in members:
        await world.add("oe_teams_membership", team_id=team, user_id=member["user_id"], role="member")


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_teams_team WHERE project_id = $1", world.projects["plan_case"])


async def seed(world: World) -> None:
    await to_write(world)
    await to_payment_plan(world)
    await to_plan(world)
    await to_value(world)
    await to_certify(world)
    await to_move(world)
    await people(world)
    many = min(world.scale, 5000)
    await world.db.execute(_MANY, START, world.projects["shared"], many)
    await contract(
        world,
        FULL,
        "shared",
        "A-1",
        1,
        title='Rohbau "Süd"\n',
        counterparty_id=COMPANY,
        start_date="2026-01-01",
        end_date="2026-12-31",
        total_value=Decimal("1234567.8900"),
        original_contract_value=Decimal("1000000"),
        retention_percent=Decimal("5"),
        pay_when_paid=True,
        status="active",
        signed_at="2026-01-02T00:00:00+00:00",
        terms='{"z": 1, "a": {"n": 0.10}}',
        tax_components='[{"code": "VAT", "rate": "19"}]',
        template_code="VOB",
        template_version=2,
        metadata='{"note": "Ü"}',
    )
    await contract(world, BARE, "shared", "A-2", 2, counterparty_type="subcontractor", counterparty_id=TRADE)
    await contract(world, LEGACY, "shared", "A-3", 3, retention_release_event="handover", counterparty_id=PERSON)
    await contract(world, UNNAMED, "shared", "A-4", 4, counterparty_id=UNKNOWN)
    await contract(world, FOREIGN, "foreign", "F-1", 1)
    await contract(world, ARCHIVED, "archived", "X-1", 1)

    lines = []
    for at, code in enumerate(("02.010", "01.010", "01.020")):
        lines.append(
            await world.add(
                "oe_contracts_contract_line",
                contract_id=FULL,
                code=code,
                description=f"Beton {code}",
                line_type="work",
                unit="m³",
                quantity=Decimal("12.5"),
                unit_rate=Decimal("98.7654"),
                total_value=Decimal("1234.5675"),
                order_index=1 if at else 2,
                **when(at),
            )
        )
    await claims(world, lines[:2])
    await children(world)
    await singles(world)
    await templates(world)
    await valued(world)
    await to_break(world)
    await to_remove(world)
    await releases(world)
    await hakedis(world)
    await applications(world)
    await retained(world)
    await priced(world)
    await lined(world)
    await billable(world)
    await release_ruled(world)
    for table in TABLES:
        await world.db.execute(f"ANALYZE {table}")


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


def items(wanted: int):  # noqa: ANN201
    return lambda body: len(body["items"]) == wanted


LIST = CONTRACTS + "/?project_id="
CLAIMS = ROOT + "/progress-claims/?contract_id="
ONE = f"{CONTRACTS}/{FULL}"
EMPTY = [
    Case("no contracts", LIST + "{shared}", check=lambda body: body["total"] == 0 and body["limit"] == 50),
    Case("no types", ROOT + "/type-configurations/", check=size(0)),
]

#: Every route that reads one contract by its id, and the tail of its path.
_TAILS = (*_OF_FULL, "/eot-claims", "/eot-summary")
_SINGLE = (
    ("party", f"{CONTRACTS}/parties", PARTY),
    ("document", f"{CONTRACTS}/documents", DOCUMENT),
    ("milestone", f"{CONTRACTS}/milestones", MILESTONE),
    ("extension", f"{CONTRACTS}/eot-claims", EXTENSION),
    ("final account", f"{ROOT}/final-accounts", ACCOUNT),
    ("security", f"{CONTRACTS}/securities", ID.format(50)),
    ("retention schedule", f"{ROOT}/retention-schedules", SCHEDULE),
    ("fee structure", f"{ROOT}/fee-structures", FEE),
    ("gainshare", f"{ROOT}/gainshare-configurations", GAINSHARE),
    ("damages clause", f"{ROOT}/ld-clauses", DAMAGES),
    ("claim", f"{ROOT}/progress-claims", CLAIM),
)

CASES = [
    Case("the register", LIST + "{shared}", check=items(50)),
    Case("the register, German", LIST + "{shared}", headers={"Accept-Language": "de"}),
    Case("the largest page", LIST + "{shared}&limit=200", check=items(200)),
    Case("a page", LIST + "{shared}&limit=6&offset=2", check=items(6)),
    Case("a page after the end", LIST + "{shared}&offset=1000000", check=items(0)),
    Case("by status", LIST + "{shared}&status=active&limit=200"),
    Case("by counterparty and type", LIST + "{shared}&counterparty_type=subcontractor&contract_type=lump_sum"),
    Case("by an empty status", LIST + "{shared}&status=", check=items(0)),
    *(
        Case(f"the register with {query}", f"{LIST}{{shared}}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=201", "offset=-1", "limit=x")
    ),
    Case("contracts of no project", CONTRACTS + "/", expect=422, by="python"),
    Case(
        "a spelled release event",
        f"{CONTRACTS}/{SPELLED}",
        who="lead",
        before=add_spelled,
        check=lambda body: body["retention_release_event"] == "substantial_completion",
    ),
    Case(
        "a legacy release event",
        f"{CONTRACTS}/{LEGACY}",
        check=lambda body: body["retention_release_event"] == "substantial_completion",
    ),
    Case("a full contract", ONE, check=lambda body: body["retention_percent"] == "5.00"),
    Case("a bare contract", f"{CONTRACTS}/{BARE}", check=lambda body: body["tax_components"] is None),
    Case("contract of an archived project", f"{CONTRACTS}/{ARCHIVED}", who="lead"),
    Case("contract id that is none", f"{CONTRACTS}/nothing", expect=0, by="python"),
    Case("contract id in capitals", f"{CONTRACTS}/{FULL.upper()}", expect=0, by="python"),
    *(Case(f"unknown contract{tail}", f"{CONTRACTS}/{UNKNOWN}{tail}", expect=404, by="python") for tail in _TAILS),
    *(Case(f"foreign contract{tail}", f"{CONTRACTS}/{FOREIGN}{tail}", who="stranger", expect=404) for tail in _TAILS),
    *(Case(f"contract without anything{tail}", f"{CONTRACTS}/{BARE}{tail}") for tail in _TAILS),
    Case("foreign contract, administrator", f"{CONTRACTS}/{FOREIGN}", who="admin"),
    Case("lines", ONE + "/lines", check=lambda body: [row["billed"] for row in body] == [True, False, True]),
    Case("counterparty", ONE + "/counterparty", check=lambda body: body["resolved_name"] == "Müller Bau GmbH "),
    Case(
        "counterparty, a subcontractor",
        f"{CONTRACTS}/{BARE}/counterparty",
        check=lambda body: body["resolved_name"] == "Dach & Fach KG",
    ),
    Case("counterparty, a person", f"{CONTRACTS}/{LEGACY}/counterparty"),
    Case("counterparty not on file", f"{CONTRACTS}/{UNNAMED}/counterparty"),
    Case("parties", ONE + "/parties", check=size(8)),
    Case("documents", ONE + "/documents", check=size(3)),
    Case("documents of one role", ONE + "/documents?doc_role=annex", check=size(2)),
    Case("documents of an empty role", ONE + "/documents?doc_role=", check=size(0)),
    Case("milestones", ONE + "/milestones", check=size(4)),
    Case(
        "milestone schedule",
        ONE + "/milestone-schedule",
        check=lambda body: (
            [row["value"] for row in body["milestones"]] == ["0", "2500.5000", "154320.9862", "0"]
            and body["scheduled_value"] == "156821.4862"
        ),
    ),
    Case("extensions", ONE + "/eot-claims", check=size(6)),
    Case("extensions by status", ONE + "/eot-claims?status=granted", check=size(1)),
    Case(
        "extension summary",
        ONE + "/eot-summary",
        check=lambda body: body["total_days_granted"] == 11 and body["latest_revised_completion_date"] == "2026-09-01",
    ),
    *(Case(name, f"{root}/{id}") for name, root, id in _SINGLE),
    *(Case(f"unknown {name}", f"{root}/{UNKNOWN}", expect=404, by="python") for name, root, _ in _SINGLE),
    *(Case(f"foreign {name}", f"{root}/{id}", who="stranger", expect=404) for name, root, id in _SINGLE),
    Case("claims", CLAIMS + FULL, check=lambda body: body["total"] == 2),
    Case("claims, a page", CLAIMS + FULL + "&limit=1&offset=1", check=items(1)),
    Case("claims by status", CLAIMS + FULL + "&status=approved", check=items(1)),
    Case("claims of a bare contract", CLAIMS + BARE, check=items(0)),
    Case("claims of an unknown contract", CLAIMS + UNKNOWN, expect=404, by="python"),
    Case("claims of a foreign contract", CLAIMS + FOREIGN, who="stranger", expect=404),
    Case("claims of no contract", ROOT + "/progress-claims/", expect=422, by="python"),
    Case("claims of an id that is none", CLAIMS + "nothing", expect=422, by="python"),
    Case("claims with a bad page", CLAIMS + FULL + "&limit=201", expect=422, by="python"),
    Case("claim lines", f"{ROOT}/progress-claims/{CLAIM}/lines", check=size(3)),
    Case("claim lines with a finding", f"{ROOT}/progress-claims/{DISPUTED}/lines", by="python"),
    Case("claim lines of an unknown claim", f"{ROOT}/progress-claims/{UNKNOWN}/lines", expect=404, by="python"),
    Case(
        "claim lines of a foreign claim",
        f"{ROOT}/progress-claims/{FOREIGN_CLAIM}/lines",
        who="stranger",
        expect=404,
    ),
    Case("types", ROOT + "/type-configurations/", check=size(2)),
]
CASES += shipped.cases(
    "/api/v1/contracts/compliance-rule-packs/",
    "/api/v1/contracts/price-adjustment/regimes/",
)

# ── Writes ───────────────────────────────────────────────────────────────

#: Records of every project: the general cases run on these, too.
_RECORDS = {
    f"{ROOT}/{FEES}/{{fee_id}}": "PD",
    f"{ROOT}/{GAINS}/{{config_id}}": "PD",
    f"{ROOT}/{CLAUSES}/{{ld_id}}": "PD",
    f"{CONTRACTS}/documents/{{document_id}}": "PD",
    f"{CONTRACTS}/securities/{{security_id}}": "PD",
    f"{CONTRACTS}/eot-claims/{{eot_id}}": "PD",
    f"{CONTRACTS}/milestones/{{milestone_id}}": "PD",
    f"{CONTRACTS}/lines/{{line_id}}": "D",
    f"{ROOT}/progress-claims/{{claim_id}}": "P",
}
_METHODS = {"P": "PATCH", "D": "DELETE"}
RECORDS = {f"{_METHODS[letter]} {path}": True for path, letters in _RECORDS.items() for letter in letters}
FORWARDS_MISSING = True
_WC = "{contract_write}"
_NESTED = f"{CONTRACTS}/{_WC}"
BASE |= {
    f"{CONTRACTS}/{{contract_id}}/sov/breakdown": f"{CONTRACTS}/{FULL}/sov/breakdown",
    f"POST {CONTRACTS}/{{contract_id}}/sov/breakdown/preview": f"{_NESTED}/sov/breakdown/preview",
    f"POST {CONTRACTS}/{{contract_id}}/documents": f"{_NESTED}/documents",
    f"POST {CONTRACTS}/{{contract_id}}/eot-claims": f"{_NESTED}/eot-claims",
    # The claim the reads take is granted, which takes no change.
    f"PATCH {CONTRACTS}/eot-claims/{{eot_id}}": f"{CONTRACTS}/eot-claims/{{eot_id_shared}}",
    f"DELETE {CONTRACTS}/eot-claims/{{eot_id}}": f"{CONTRACTS}/eot-claims/{{eot_id_shared}}",
    f"POST {CONTRACTS}/{{contract_id}}/milestones": f"{_NESTED}/milestones",
    f"PATCH {CONTRACTS}/milestones/{{milestone_id}}": f"{CONTRACTS}/milestones/{{milestone_id_shared}}",
    f"PUT {CONTRACTS}/milestones/{{milestone_id}}/activity": f"{CONTRACTS}/milestones/{PLANNED_RATE}/activity",
    f"DELETE {CONTRACTS}/lines/{{line_id}}": f"{CONTRACTS}/lines/{{line_id_shared}}",
    f"PATCH {ROOT}/progress-claims/{{claim_id}}": f"{ROOT}/progress-claims/{{claim_id_shared}}",
}
BODY = {
    f"POST {CONTRACTS}/{{contract_id}}/sov/breakdown/preview": {},
    f"POST {ROOT}/{FEES}/": {"contract_id": _WC, "fee_percent": "2.5"},
    f"POST {ROOT}/{GAINS}/": {"contract_id": _WC, "target_cost": "1000"},
    f"POST {ROOT}/{CLAUSES}/": {"contract_id": _WC, "per_day_amount": "250"},
    f"POST {CONTRACTS}/{{contract_id}}/documents": {"contract_id": _WC, "title": "Vertrag"},
    f"POST {CONTRACTS}/{{contract_id}}/eot-claims": {"contract_id": _WC, "eot_number": "N-1"},
    f"PATCH {ROOT}/{FEES}/{{fee_id}}": {"fee_percent": "3"},
    f"PATCH {ROOT}/{GAINS}/{{config_id}}": {"gmp_cap": "2000"},
    f"PATCH {ROOT}/{CLAUSES}/{{ld_id}}": {"per_day_amount": "10"},
    f"PATCH {CONTRACTS}/documents/{{document_id}}": {"title": "neu"},
    f"PATCH {CONTRACTS}/securities/{{security_id}}": {"notes": "neu"},
    f"PATCH {CONTRACTS}/eot-claims/{{eot_id}}": {"days_claimed": 3},
    f"POST {CONTRACTS}/{{contract_id}}/milestones": {"contract_id": _WC, "name": "Abschlag"},
    f"PATCH {CONTRACTS}/milestones/{{milestone_id}}": {"name": "neu"},
    f"PUT {CONTRACTS}/milestones/{{milestone_id}}/activity": {"activity_id": DONE_ACTIVITY},
    f"PATCH {ROOT}/progress-claims/{{claim_id}}": {"currency": "CHF"},
}
GERMAN = {"Accept-Language": "de"}


def post(name: str, path: str, body: dict[str, Any], table: str, expect: int = 201, **how: Any) -> Case:
    leaves = {f"INSERT oe_contracts_{table}": 1} if expect == 201 else {}
    return Case(name, path, method="POST", body=body, expect=expect, **{"leaves": leaves, **how})


def patch(name: str, path: str, body: dict[str, Any], table: str, expect: int = 200, **how: Any) -> Case:
    leaves = {f"UPDATE oe_contracts_{table}": 1} if expect == 200 else {}
    return Case(name, path, method="PATCH", body=body, expect=expect, **{"leaves": leaves, **how})


def delete(name: str, path: str, table: str, expect: int = 204, **how: Any) -> Case:
    leaves = {f"DELETE oe_contracts_{table}": 1} if expect == 204 else {}
    how.setdefault("who", "manager")
    return Case(name, path, method="DELETE", expect=expect, **{"leaves": leaves, **how})


def shows(**values: Any):  # noqa: ANN201
    def check(body: Any) -> bool:
        wrong = {name: body[name] for name, value in values.items() if body[name] != value}
        if wrong:
            # The harness cuts a long body short.
            print("      shows", wrong)
        return not wrong

    return check


def created(root: str, table: str, full: dict[str, Any], bad: dict[str, Any], **how: Any) -> list[Case]:
    """What every new record of a contract is asked. `full` names every field."""
    least = {"contract_id": _WC}
    there = {**least, **full}
    return [
        post("every field", root, there, table),
        post("defaults", root, least, table, **how),
        post("twice", root, there, table, again=201, leaves={f"INSERT oe_contracts_{table}": 2}),
        post("three at once", root, there, table, together=3, leaves={f"INSERT oe_contracts_{table}": 3}),
        post("bad value", root, {**least, **bad}, table, 422, by="python"),
        post("no contract in the body", root, {}, table, 422, by="python"),
    ]


def outside(root: str, table: str, more: dict[str, Any]) -> list[Case]:
    """A new record where the person may not be. `root` has "{of}" where the contract is in the path."""
    cases = []
    for name, contract_id, who, expect, by in (
        ("a contract of a project of someone else", WC["shared"], "stranger", 404, "rust"),
        ("an unknown contract", UNKNOWN, "ann", 404, "python"),
    ):
        path = root.replace("{of}", contract_id)
        body = {"contract_id": contract_id, **more}
        cases.append(post(name, path, body, table, expect, who=who, by=by))
        cases.append(post(f"{name}, German", path, body, table, expect, who=who, by=by, headers=GERMAN))
    return cases


def removed(root: str, param: str, table: str) -> list[Case]:
    one = f"{root}/{{{param}_shared}}"
    return [
        delete("deleted", one, table),
        delete("deleted twice", one, table, again=404),
        delete("deleted at once", one, table, together=3, statuses=(204, 404)),
        delete("unknown", f"{root}/{UNKNOWN}", table, 404, by="python"),
        delete("unknown, German", f"{root}/{UNKNOWN}", table, 404, by="python", headers=GERMAN),
        delete("not an id", f"{root}/nothing", table, 0, by="python", leaves={}),
    ]


def altered(root: str, param: str, table: str, full: dict[str, Any], bad: dict[str, Any]) -> list[Case]:
    """What every change of a record is asked. `full` names every field."""
    one = f"{root}/{{{param}_shared}}"
    return [
        patch("every field", one, full, table),
        patch("the same twice", one, full, table, again=200, leaves={f"UPDATE oe_contracts_{table}": 2}),
        patch("the same at once", one, full, table, together=3),
        patch("nothing sent", one, {}, table, leaves={}),
        patch("nulls only", one, {name: None for name in full if name != "metadata"}, table, leaves={}),
        patch("bad value", one, bad, table, 422, by="python"),
        patch("unknown", f"{root}/{UNKNOWN}", full, table, 404, by="python"),
        patch("unknown, German", f"{root}/{UNKNOWN}", full, table, 404, by="python", headers=GERMAN),
    ]


_FEE = {
    "fee_type": "sliding_scale",
    "fee_percent": "7.123456",
    "fee_fixed_amount": "1234567.89",
    "sliding_scale": [{"upto": 1000000, "percent": 8.5, "name": "Stufe Ü"}],
    "max_fee": 2500000.5,
}
_GAIN = {
    "target_cost": "1000000.123456",
    "gmp_cap": 1100000.55,
    "savings_split_owner_pct": "62.505",
    "savings_split_contractor_pct": 37.5,
    "overrun_responsibility": "owner",
}
_CLAUSE = {
    "per_day_amount": "250.00005",
    "currency": "CHF",
    "max_amount": "99999999999999.9999",
    "milestone_id": ID.format(22),
    "enforcement_status": "waived",
}
_DOC = {
    "document_id": ID.format(97),
    "doc_role": " specification ",
    "title": " Leistungsverzeichnis Süd ",
    "version": "2.0",
    "metadata": {"b": "neu", "c": [1, 2.5]},
}
_SECURITY = {
    "security_type": "insurance_pl",
    "reference": " P-17 ",
    "provider_name": "Müller Versicherung",
    "amount": "12500.00005",
    "currency": "EUR",
    "percent_of_contract": "5.123456",
    "valid_from": "2026-01-01",
    "valid_to": "2027-12-31",
    "status": "active",
    "document_id": ID.format(97),
    "notes": " Police liegt vor ",
    "metadata": {"b": 2},
}
_EOT = {
    "eot_number": " EOT-A ",
    "cause_category": "design",
    "description": "Planänderung",
    "days_claimed": 14,
    "claim_date": "2026-05-04",
    "linked_delay_event_id": ID.format(96),
    "metadata": {"quelle": "Bautagebuch"},
}
_F, _G, _L = f"{ROOT}/{FEES}", f"{ROOT}/{GAINS}", f"{ROOT}/{CLAUSES}"
_D, _S = f"{CONTRACTS}/documents", f"{CONTRACTS}/securities"
_E, _M = f"{CONTRACTS}/eot-claims", f"{CONTRACTS}/milestones"
_DOCS, _EOTS = f"{_NESTED}/documents", f"{_NESTED}/eot-claims"
_OTHER = f"{CONTRACTS}/{WC['own']}"

WRITES = [
    *created(f"{_F}/", "fee_structure", _FEE, {"fee_percent": "100.00001"}),
    *created(f"{_G}/", "gainshare_configuration", _GAIN, {"savings_split_owner_pct": "-1"}),
    *created(f"{_L}/", "ld_clause", _CLAUSE, {"per_day_amount": "100000000000000"}),
    *created(_DOCS, "document", _DOC, {"doc_role": "poem"}),
    *created(
        _EOTS,
        "eot_claim",
        {**_EOT, "eot_number": "N-2"},
        {"days_claimed": -1},
        check=shows(eot_number="EOT-0013", status="draft", days_granted=0),
    ),
    *outside(f"{_F}/", "fee_structure", {}),
    *outside(f"{_G}/", "gainshare_configuration", {}),
    *outside(f"{_L}/", "ld_clause", {}),
    *outside(f"{CONTRACTS}/{{of}}/documents", "document", {}),
    *outside(f"{CONTRACTS}/{{of}}/eot-claims", "eot_claim", {}),
    post(
        "a fee with nulls", f"{_F}/", {"contract_id": _WC, "fee_fixed_amount": None, "max_fee": None}, "fee_structure"
    ),
    post(
        "a fee of null percent", f"{_F}/", {"contract_id": _WC, "fee_percent": None}, "fee_structure", 422, by="python"
    ),
    post("a clause with nulls", f"{_L}/", {"contract_id": _WC, "max_amount": None, "milestone_id": None}, "ld_clause"),
    post("another contract in the path", f"{_OTHER}/documents", {"contract_id": _WC}, "document", 400, by="python"),
    post("another contract in the path", f"{_OTHER}/eot-claims", {"contract_id": _WC}, "eot_claim", 400, by="python"),
    post("an empty number", _EOTS, {"contract_id": _WC, "eot_number": " "}, "eot_claim"),
    post("metadata of null", _DOCS, {"contract_id": _WC, "metadata": None}, "document", 422, by="python"),
    *altered(_F, "fee_id", "fee_structure", _FEE, {"fee_type": "gift"}),
    *altered(_G, "config_id", "gainshare_configuration", _GAIN, {"gmp_cap": "a lot"}),
    *altered(_L, "ld_id", "ld_clause", _CLAUSE, {"currency": "EURO"}),
    *altered(_D, "document_id", "document", _DOC, {"title": "x" * 501}),
    *altered(_S, "security_id", "security", _SECURITY, {"valid_from": "1.1.2026"}),
    *altered(_E, "eot_id", "eot_claim", _EOT, {"days_claimed": 1.5}),
    patch("zeroes", f"{_F}/{{fee_id_shared}}", {"fee_percent": 0, "max_fee": "0.00"}, "fee_structure"),
    patch("metadata alone", f"{_D}/{{document_id_shared}}", {"metadata": {"a": 2}}, "document"),
    patch("a registered bond, its amount", f"{_S}/{REGISTERED_BOND}", {"amount": "1"}, "security", 409, by="python"),
    patch("a registered bond, a null", f"{_S}/{REGISTERED_BOND}", {"status": None}, "security", 409, by="python"),
    patch(
        "a registered bond, German",
        f"{_S}/{REGISTERED_BOND}",
        {"amount": "1"},
        "security",
        409,
        by="python",
        headers=GERMAN,
    ),
    patch("a registered bond, its notes", f"{_S}/{REGISTERED_BOND}", {"notes": "ok"}, "security"),
    patch("a decided claim", f"{_E}/{GRANTED}", {"days_claimed": 1}, "eot_claim", 409, by="python"),
    patch("a decided claim, German", f"{_E}/{GRANTED}", {}, "eot_claim", 409, by="python", headers=GERMAN),
    patch("a submitted claim", f"{_E}/{SUBMITTED}", {"days_claimed": 1}, "eot_claim"),
    *removed(_F, "fee_id", "fee_structure"),
    *removed(_G, "config_id", "gainshare_configuration"),
    *removed(_L, "ld_id", "ld_clause"),
    *removed(_D, "document_id", "document"),
    *removed(_S, "security_id", "security"),
    *removed(_E, "eot_id", "eot_claim"),
    *removed(_M, "milestone_id", "milestone"),
    delete("a registered bond", f"{_S}/{REGISTERED_BOND}", "security", 409, by="python"),
    delete("a registered bond, German", f"{_S}/{REGISTERED_BOND}", "security", 409, by="python", headers=GERMAN),
    delete("a granted claim", f"{_E}/{GRANTED}", "eot_claim", 409, by="python"),
    delete("a submitted claim", f"{_E}/{SUBMITTED}", "eot_claim", 409, by="python"),
]
CASES += WRITES

# ── Writes that settle a contract ────────────────────────────────────────

_C, _R, _A = f"{ROOT}/progress-claims", f"{ROOT}/retention-schedules", f"{ROOT}/final-accounts"
_DECIDE = f"{_E}/{{eot_id}}/decide"
_WAIVERS = f"{_C}/{{claim_id}}/lien-waivers"
_SECURITIES = f"{CONTRACTS}/{{contract_id}}/securities"
RECORDS |= {
    f"DELETE {_C}/{{claim_id}}": True,
    f"PATCH {_R}/{{schedule_id}}": True,
    f"DELETE {_R}/{{schedule_id}}": True,
    f"PATCH {_A}/{{account_id}}": True,
    f"DELETE {_A}/{{account_id}}": True,
}
_WAIVER = {
    "waiver_type": "unconditional_partial",
    "through_date": "2026-04-30",
    "amount": "25000.50",
    "signed_by": "J. Müller",
}
BASE |= {
    # The records the reads take are past draft or carry a rule.
    f"DELETE {_C}/{{claim_id}}": f"{_C}/{{claim_id_shared}}",
    f"DELETE {_R}/{{schedule_id}}": f"{_R}/{{schedule_id_shared}}",
    f"POST {_DECIDE}": f"{_E}/{SUBMITTED}/decide",
    f"POST {_WAIVERS}": f"{_C}/{SENT}/lien-waivers",
    f"POST {_SECURITIES}": f"{_NESTED}/securities",
}
BODY |= {
    f"POST {_C}/": {"contract_id": _WC},
    f"POST {_R}/": {"contract_id": _WC},
    f"POST {_DECIDE}": {"decision": "granted"},
    f"POST {_WAIVERS}": _WAIVER,
    f"POST {_SECURITIES}": {"contract_id": _WC},
    f"PATCH {_R}/{{schedule_id}}": {"notes": "neu"},
    f"PATCH {_A}/{{account_id}}": {"notes": "neu"},
}

_CLAIM = {
    "claim_number": " AZ-7 ",
    "period_start": "2026-03-01",
    "period_end": "2026-02-30",
    "claim_date": "2026-04-02",
    "currency": "CHF",
    "milestone_id": ID.format(22),
    "metadata": {"note": "März"},
}
_SCHEDULE = {"release_rule": {"bei": "Abnahme", "anteil": 50}, "notes": "Sicherheitseinbehalt "}
_ACCOUNT = {
    "final_contract_value": "1250000.5",
    "total_paid": 1100000.25,
    "retention_held": "62500",
    "retention_released": 0,
    "final_balance": "-150000.2500",
    "sign_off_date": "2026-12-01",
    "sign_off_by": "M. Weber",
    "status": "agreed",
    "notes": " geprüft ",
}
_NEW_SECURITY = {**_SECURITY, "security_type": "insurance_pi"}


def refused(name: str, method: str, path: str, expect: int, body: dict[str, Any] | None = None) -> list[Case]:
    """A refusal Python words, in two languages."""
    how: dict[str, Any] = {"method": method, "expect": expect, "by": "python", "leaves": {}, "who": "manager"}
    if body is not None:
        how["body"] = body
    return [Case(name, path, **how), Case(f"{name}, German", path, headers=GERMAN, **how)]


#: An event on its way to the webhook of the comparison.
_TOLD = {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}


def decide(name: str, body: dict[str, Any], expect: int = 200, claim: str = SUBMITTED, **how: Any) -> Case:
    leaves = {"UPDATE oe_contracts_eot_claim": 1, **_TOLD} if expect == 200 else {}
    how = {"who": "manager", "leaves": leaves, **how}
    return Case(name, f"{_E}/{claim}/decide", method="POST", body=body, expect=expect, **how)


def waive(name: str, body: dict[str, Any], claim: str = SENT, expect: int = 200, **how: Any) -> Case:
    leaves = {"UPDATE oe_contracts_progress_claim": 1, **_TOLD} if expect == 200 else {}
    how = {"leaves": leaves, **how}
    return Case(name, f"{_C}/{claim}/lien-waivers", method="POST", body=body, expect=expect, **how)


_GRANT = {"decision": "granted", "days_granted": 5}
_ON_FILE = {
    "waiver_type": "conditional_partial",
    "through_date": "2026-03-31",
    "amount": 100,
    "signed_by": "A. Maurer",
}
_SEC = f"{_NESTED}/securities"

SETTLING = [
    # Progress claims.
    post("every field", f"{_C}/", {"contract_id": _WC, **_CLAIM}, "progress_claim"),
    post(
        "defaults",
        f"{_C}/",
        {"contract_id": _WC},
        "progress_claim",
        check=shows(claim_number="PC-0005", currency="EUR", gross_amount="0", status="draft"),
    ),
    post(
        "twice",
        f"{_C}/",
        {"contract_id": _WC},
        "progress_claim",
        again=201,
        leaves={"INSERT oe_contracts_progress_claim": 2},
    ),
    post("a number not in ASCII", f"{_C}/", {"contract_id": _WC, "claim_number": "Ü-1"}, "progress_claim", by="python"),
    post("a bad day", f"{_C}/", {"contract_id": _WC, "period_start": "1.3.2026"}, "progress_claim", 422, by="python"),
    *refused("a number taken", "POST", f"{_C}/", 409, {"contract_id": _WC, "claim_number": "pc-0004"}),
    *refused("a framework agreement", "POST", f"{_C}/", 422, {"contract_id": FRAMEWORK}),
    *outside(f"{_C}/", "progress_claim", {}),
    *removed(_C, "claim_id", "progress_claim"),
    *refused("a submitted claim", "DELETE", f"{_C}/{SENT}", 422),
    # Retention schedules.
    post("every field", f"{_R}/", {"contract_id": _WC, "accrual_rule": {}, **_SCHEDULE}, "retention_schedule"),
    post("defaults", f"{_R}/", {"contract_id": _WC}, "retention_schedule"),
    post(
        "with an accrual rule",
        f"{_R}/",
        {"contract_id": WC["own"], "accrual_rule": {"tiers": [{"from_percent_complete": 0, "rate": 10}]}},
        "retention_schedule",
        by="python",
        who="lead",
    ),
    *outside(f"{_R}/", "retention_schedule", {}),
    *altered(_R, "schedule_id", "retention_schedule", _SCHEDULE, {"release_rule": "half"}),
    *removed(_R, "schedule_id", "retention_schedule"),
    patch("the notes beside a rule", f"{_R}/{RULED}", {"notes": "ok"}, "retention_schedule", who="lead"),
    patch("a rule taken away", f"{_R}/{RULED}", {"accrual_rule": {}}, "retention_schedule", by="python", who="lead"),
    delete("with a rule", f"{_R}/{RULED}", "retention_schedule", by="python", who="lead"),
    # Final accounts.
    *altered(_A, "account_id", "final_account", _ACCOUNT, {"status": "paid"}),
    patch("rounded to the column", f"{_A}/{{account_id_shared}}", {"total_paid": "0.00005"}, "final_account"),
    patch(
        "a day with space around it",
        f"{_A}/{{account_id_shared}}",
        {"sign_off_date": " 2026-12-01"},
        "final_account",
        422,
        by="python",
    ),
    patch("agreed, the same amount", f"{_A}/{AGREED}", {"total_paid": "10.50000"}, "final_account"),
    patch("agreed, closed", f"{_A}/{AGREED}", {"status": "closed", "notes": "Ende"}, "final_account"),
    patch(
        "agreed, disputed with new figures",
        f"{_A}/{AGREED}",
        {"status": "disputed", "total_paid": 1},
        "final_account",
        409,
        by="python",
    ),
    *refused("agreed, another amount", "PATCH", f"{_A}/{AGREED}", 409, {"total_paid": "10.5001"}),
    *refused("agreed, back to draft", "PATCH", f"{_A}/{AGREED}", 409, {"status": "draft"}),
    *refused("agreed, deleted", "DELETE", f"{_A}/{AGREED}", 409),
    patch("disputed, agreed", f"{_A}/{DISPUTED_FINAL}", {"status": "agreed"}, "final_account"),
    patch("disputed, closed", f"{_A}/{DISPUTED_FINAL}", {"status": "closed"}, "final_account"),
    *refused("a draft, closed", "PATCH", f"{_A}/{{account_id_shared}}", 409, {"status": "closed"}),
    *refused("closed, disputed", "PATCH", f"{_A}/{CLOSED_FINAL}", 409, {"status": "disputed"}),
    *refused("closed, another amount", "PATCH", f"{_A}/{CLOSED_FINAL}", 409, {"total_paid": "1"}),
    *refused("closed, deleted", "DELETE", f"{_A}/{CLOSED_FINAL}", 409),
    patch("closed, a note", f"{_A}/{CLOSED_FINAL}", {"notes": "Ablage"}, "final_account"),
    *removed(_A, "account_id", "final_account"),
    # Claims and extensions in the states that take nothing more.
    *refused("a rejected claim", "DELETE", f"{_C}/{REJECTED}", 422),
    *refused("a rejected claim, a waiver", "POST", f"{_C}/{REJECTED}/lien-waivers", 409, _WAIVER),
    *[
        case
        for name, id in (("partly granted", EOT_PART), ("rejected", EOT_NO), ("withdrawn", EOT_GONE))
        for case in (
            *refused(f"{name}, changed", "PATCH", f"{_E}/{id}", 409, {"days_claimed": 1}),
            *refused(f"{name}, deleted", "DELETE", f"{_E}/{id}", 409),
            *refused(f"{name}, decided", "POST", f"{_E}/{id}/decide", 400, _GRANT),
        )
    ],
    # Decisions.
    decide("under review", _GRANT, claim=EOT_REVIEW),
    decide("granted", {**_GRANT, "decision_date": "2026-05-01", "revised_completion_date": "2027-03-31"}),
    decide("defaults", {"decision": " granted "}, check=shows(days_granted=0)),
    decide("more than claimed", {"decision": "partially_granted", "days_granted": 400}, check=shows(days_granted=9)),
    decide("rejected", {"decision": "rejected", "days_granted": 4}, check=shows(days_granted=0)),
    decide("twice", _GRANT, again=400),
    decide("no such decision", {"decision": "maybe"}, 422, by="python"),
    decide("negative days", {"decision": "granted", "days_granted": -1}, 422, by="python"),
    decide("of a project of someone else", _GRANT, 404, who="stranger"),
    decide("unknown", _GRANT, 404, UNKNOWN, by="python"),
    *refused("decided before", "POST", f"{_E}/{GRANTED}/decide", 400, _GRANT),
    *refused("a draft", "POST", f"{_E}/{{eot_id_shared}}/decide", 400, _GRANT),
    # Securities.
    post("every field", _SEC, {"contract_id": _WC, **_NEW_SECURITY}, "security"),
    post("defaults", _SEC, {"contract_id": _WC}, "security"),
    post("twice", _SEC, {"contract_id": _WC}, "security", again=201, leaves={"INSERT oe_contracts_security": 2}),
    post("negative", _SEC, {"contract_id": _WC, "amount": "-1"}, "security", 422, by="python"),
    Case(
        "a bond for the register",
        _SEC,
        method="POST",
        body={"contract_id": _WC, "security_type": "performance_bond", "amount": "500"},
        expect=201,
        by="python",
    ),
    *refused("another contract in the path", "POST", f"{_OTHER}/securities", 400, {"contract_id": _WC}),
    *outside(f"{CONTRACTS}/{{of}}/securities", "security", {}),
    # Lien waivers.
    waive("every field", {**_WAIVER, "jurisdiction": "CA", "document_url": "https://example.org/w", "notes": "ok"}),
    waive("a whole number", {**_WAIVER, "amount": 25000}),
    waive("a number with places", {**_WAIVER, "amount": 25000.5, "notes": None}),
    waive("another on the same claim", _WAIVER, WAIVED),
    waive("the one on file", _ON_FILE, WAIVED, leaves={}),
    waive("twice", _WAIVER, again=200),
    waive("of a project of someone else", _WAIVER, expect=404, who="stranger"),
    waive("unknown", _WAIVER, UNKNOWN, 404, by="python"),
    *refused("no signer", "POST", f"{_C}/{SENT}/lien-waivers", 400, {**_WAIVER, "signed_by": ""}),
    *refused("a negative amount", "POST", f"{_C}/{SENT}/lien-waivers", 400, {**_WAIVER, "amount": "-1"}),
    *refused("a draft claim", "POST", f"{_C}/{{claim_id_shared}}/lien-waivers", 409, _WAIVER),
]
CASES += SETTLING

_LINES = f"{CONTRACTS}/lines"
_MILESTONES = f"{CONTRACTS}/milestones"
_INSTALMENT = {
    "code": " M-9 ",
    "name": "Rohbau fertig",
    "planned_date": "2026-09-30",
    "value": "12500.5",
    "percent_of_contract": "12.5",
    "trigger": "completion",
    "status": "reached",
    "kind": "final",
    "lag_days": 7,
    "payment_terms_days": 14,
    "client_visible": True,
    "metadata": {"z": 1, "a": "Ü"},
}


def instalment(name: str, key: str, body: dict[str, Any], rows: int = 2, expect: int = 200, **how: Any) -> Case:
    """A change of an instalment of "own": the fields, what a status dates, and the forecast."""
    how.setdefault("who", "lead")
    how.setdefault("leaves", {"UPDATE oe_contracts_milestone": rows} if expect == 200 else {})
    return Case(f"instalment: {name}", f"{_MILESTONES}/{key}", method="PATCH", body=body, expect=expect, **how)


def linked(name: str, key: str, activity: str | None, rows: int = 2, expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "lead")
    how.setdefault("leaves", {"UPDATE oe_contracts_milestone": rows} if expect == 200 else {})
    path = f"{_MILESTONES}/{key}/activity"
    return Case(f"link: {name}", path, method="PUT", body={"activity_id": activity}, expect=expect, **how)


def claimed(name: str, body: dict[str, Any], claim: str = "{claim_id_shared}", expect: int = 200, **how: Any) -> Case:
    leaves = {"UPDATE oe_contracts_progress_claim": 1} if expect == 200 else {}
    how = {"leaves": leaves, **how}
    return Case(f"claim: {name}", f"{_C}/{claim}", method="PATCH", body=body, expect=expect, **how)


_NEW_PLAN = f"{_NESTED}/milestones"
_PLANNED = {"INSERT oe_contracts_milestone": 1, "UPDATE oe_contracts_milestone": 1}
_LEAST = {"contract_id": _WC}
_FULL_PLAN = {**_LEAST, **_INSTALMENT}

PLAN_WRITES = [
    # Lines of the schedule of values.
    delete("line: deleted", f"{_LINES}/{{line_id_shared}}", "contract_line"),
    delete("line: deleted twice", f"{_LINES}/{{line_id_shared}}", "contract_line", again=404),
    delete(
        "line: of a contract in force", f"{_LINES}/{{line_in_force}}", "contract_line", 409, who="lead", by="python"
    ),
    delete("line: billed", f"{_LINES}/{BILLED_LINE}", "contract_line", 409, by="python"),
    delete("line: unknown", f"{_LINES}/{UNKNOWN}", "contract_line", 404, by="python"),
    delete("line: unknown, German", f"{_LINES}/{UNKNOWN}", "contract_line", 404, by="python", headers=GERMAN),
    delete("line: of someone else", f"{_LINES}/{{line_id_shared}}", "contract_line", 404, who="stranger"),
    delete("line: by a viewer", f"{_LINES}/{{line_id_shared}}", "contract_line", 403, who="viewer", by="python"),
    # A new instalment.
    post("instalment: every field", _NEW_PLAN, _FULL_PLAN, "milestone", leaves=_PLANNED),
    post("instalment: defaults", _NEW_PLAN, _LEAST, "milestone", leaves=_PLANNED),
    post(
        "instalment: on a contract with payment terms",
        f"{CONTRACTS}/{WC['own']}/milestones",
        {"contract_id": WC["own"], "planned_date": "2026-12-20"},
        "milestone",
        leaves=_PLANNED,
        who="lead",
        check=shows(forecast_due_date="2027-01-19"),
    ),
    post("instalment: twice", _NEW_PLAN, _LEAST, "milestone", again=201, leaves=dict.fromkeys(_PLANNED, 2)),
    post(
        "instalment: three at once",
        _NEW_PLAN,
        _LEAST,
        "milestone",
        together=3,
        leaves={"INSERT oe_contracts_milestone": 3},
    ),
    *(
        post(f"instalment: bad {name}", _NEW_PLAN, {**_LEAST, **bad}, "milestone", 422, by="python")
        for name, bad in {
            "share": {"percent_of_contract": "100.0001"},
            "value": {"value": "100000000000000"},
            "trigger": {"trigger": "never"},
            "status": {"status": "lost"},
            "lag": {"lag_days": 366},
            "terms": {"payment_terms_days": -1},
            "day": {"planned_date": "1.9.2026"},
            "metadata": {"metadata": None},
        }.items()
    ),
    *refused("instalment: another contract in the path", "POST", f"{_OTHER}/milestones", 400, _LEAST),
    *outside(f"{CONTRACTS}/{{of}}/milestones", "milestone", {}),
    # Changes of an instalment.
    instalment("every field", "{instalment_fixed}", _INSTALMENT, 3),
    instalment("another name", "{instalment_due}", {"name": "neu"}),
    instalment("nothing sent", "{instalment_due}", {}, 1),
    instalment("nulls that are dropped", "{instalment_due}", {"code": None, "status": None, "lag_days": None}, 1),
    instalment(
        "nulls that clear",
        "{instalment_due}",
        {"value": None, "percent_of_contract": None, "payment_terms_days": None, "planned_date": None},
        check=shows(forecast_due_date=None, planned_date=None),
    ),
    instalment("reached", "{instalment_due}", {"status": "reached"}, 3),
    instalment("moved back", "{instalment_done}", {"status": "pending"}, 3, check=shows(reached_at=None)),
    instalment("invoiced", "{instalment_done}", {"status": "invoiced"}),
    instalment("merged metadata", "{instalment_due}", {"metadata": {"b": 2}}),
    instalment(
        "changed twice", "{instalment_due}", {"name": "x"}, again=200, leaves={"UPDATE oe_contracts_milestone": 4}
    ),
    instalment("a bad share", "{instalment_due}", {"percent_of_contract": 101}, expect=422, by="python"),
    instalment("unknown", UNKNOWN, {"name": "x"}, expect=404, by="python"),
    instalment("of someone else", "{instalment_due}", {"name": "x"}, expect=404, who="stranger"),
    instalment("by a viewer", "{instalment_due}", {"name": "x"}, expect=403, who="viewer", by="python"),
    # The link to the schedule.
    linked("an open milestone", "{instalment_due}", "{activity_open}", check=shows(warnings=[], status="pending")),
    linked("a finished one", "{instalment_due}", "{activity_done}", 3, check=shows(reached_at="2026-05-04")),
    linked("full progress", "{instalment_due}", "{activity_full}", 3, check=shows(reached_at="2026-04-30")),
    linked(
        "a fixed date",
        "{instalment_fixed}",
        "{activity_done}",
        check=shows(warnings=["date_trigger_ignores_schedule"], status="pending"),
    ),
    linked("already reached", "{instalment_done}", "{activity_open}"),
    linked("taken away", "{instalment_due}", None),
    linked("twice", "{instalment_due}", "{activity_open}", again=200, leaves={"UPDATE oe_contracts_milestone": 4}),
    linked("a task", "{instalment_due}", "{activity_task}", expect=422, by="python"),
    linked("an unknown activity", "{instalment_due}", UNKNOWN, expect=404, by="python"),
    linked("of another project", "{milestone_id_shared}", "{activity_open}", expect=404, by="python", who="manager"),
    linked("unknown instalment", UNKNOWN, None, expect=404, by="python"),
    linked("of someone else", "{instalment_due}", None, expect=404, who="stranger"),
    Case(
        "link: nothing sent",
        f"{_MILESTONES}/{{instalment_due}}/activity",
        method="PUT",
        body={},
        who="lead",
        expect=422,
        by="python",
        leaves={},
    ),
    # A claim.
    claimed("every field", _CLAIM),
    claimed("nothing sent", {}, leaves={}),
    claimed("the same status", {"status": "draft"}, leaves={}),
    claimed("another status", {"status": "paid"}, expect=400, by="python"),
    claimed("its own number", {"claim_number": " PC-0004 "}),
    claimed("an empty number", {"claim_number": ""}),
    claimed("a taken number", {"claim_number": "pc-0001"}, expect=409, by="python"),
    claimed("dates taken away", {"period_start": None, "period_end": None, "claim_date": None, "milestone_id": None}),
    claimed(
        "keys of certification",
        {"metadata": {"certified_by": "x", "line_sources": {}, "outside_sov_retention_version": 9, "note": "a"}},
    ),
    claimed("a note on a sent claim", {"claim_date": "2026-05-05", "metadata": {"note": "Ü"}}, SENT),
    claimed("the same number on a sent claim", {"claim_number": "PC-0001"}, SENT),
    claimed("a period on a sent claim", {"period_start": "2026-01-01"}, SENT, 409, by="python"),
    claimed("a currency on a sent claim, German", {"currency": "USD"}, SENT, 409, by="python", headers=GERMAN),
    claimed("changed twice", {"currency": "CHF"}, again=200, leaves={"UPDATE oe_contracts_progress_claim": 2}),
    claimed("changed at once", {"currency": "CHF"}, together=3),
    claimed("a long currency", {"currency": "EURO"}, expect=422, by="python"),
    claimed("unknown", {"currency": "CHF"}, UNKNOWN, 404, by="python"),
    claimed("of someone else", {"currency": "CHF"}, expect=404, who="stranger"),
    claimed("by a viewer", {"currency": "CHF"}, expect=403, who="viewer", by="python"),
]
CASES += PLAN_WRITES
# ── Templates, shared savings, securities and what hangs on a claim ──────

_T = f"{ROOT}/contract-templates"
_P = f"{ROOT}/progress-claims"
_HELD_BY = f"{CONTRACTS}/{GMP}/securities"
BASE[f"{CONTRACTS}/{{contract_id}}/securities"] = _HELD_BY
CASES += [
    Case("securities", _HELD_BY, check=size(4)),
    Case("securities in force", f"{_HELD_BY}?status=active", check=size(3)),
    Case("securities of a kind", f"{_HELD_BY}?security_type=performance_bond", check=size(2)),
    Case(
        "securities of a kind that ran out",
        f"{_HELD_BY}?security_type=advance_payment_bond&status=active",
        check=size(0),
    ),
    Case("securities of an empty status", f"{_HELD_BY}?status=", check=size(0)),
    Case("securities, German", _HELD_BY, headers={"Accept-Language": "de"}, check=size(4)),
]
_SHARE = f"{CONTRACTS}/{GMP}/gainshare-preview?actual_cost="
BASE |= {
    f"{_T}/{{template_code}}": f"{_T}/HAUS-1",
    f"{_T}/{{template_code}}/versions": f"{_T}/HAUS-1/versions",
    f"{CONTRACTS}/{{contract_id}}/gainshare-preview": f"{_SHARE}900000",
    f"{CONTRACTS}/{{contract_id}}/security-coverage": f"{CONTRACTS}/{GMP}/security-coverage",
    f"{_P}/{{claim_id}}/lien-waivers": f"{_P}/{VALUED}/lien-waivers",
    f"{_P}/{{claim_id}}/payment-forms": f"{_P}/{VALUED}/payment-forms",
    f"{_P}/{{claim_id}}/valuation-grid": f"{_P}/{VALUED}/valuation-grid",
}

#: Where the shared project stood before the cases of the payment forms.
_STOOD: dict[str, Any] = {}


def stands(country: str | None, address: str | None):  # noqa: ANN201
    async def move(world: World) -> None:
        project = world.projects["shared"]
        row = await world.db.fetchrow("SELECT country_code, address FROM oe_projects_project WHERE id = $1", project)
        _STOOD.setdefault("place", tuple(row or (None, None)))
        await world.db.execute(
            "UPDATE oe_projects_project SET country_code = $2, address = $3 WHERE id = $1", project, country, address
        )

    return move


async def moved_back(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_projects_project SET country_code = $2, address = $3 WHERE id = $1",
        world.projects["shared"],
        *_STOOD["place"],
    )


_AUTHORED = ["HAUS-1", "eigen", "entwurf", "fremd", "leer", "zwei", "Ü-Entwurf"]


def codes(body: Any) -> list[str]:
    return [entry["code"] for entry in body if entry["source"] == "authored"]


CASES += [
    Case("templates", f"{_T}/", check=lambda body: codes(body) == _AUTHORED),
    Case("templates, viewer", f"{_T}/", who="viewer"),
    Case("a template, published", f"{_T}/HAUS-1", check=shows(version=1, clause_count=3)),
    Case("a template, its draft", f"{_T}/HAUS-1?version=3", check=shows(editable=True, clause_count=1)),
    Case("a template, archived", f"{_T}/HAUS-1?version=2", check=shows(status="archived")),
    Case("a legacy event", f"{_T}/Ü-Entwurf", check=shows(retention_release_event="substantial_completion")),
    Case("a standard form", f"{_T}/fidic_red_2017", check=shows(id=None, version=0, clause_count=10)),
    Case("a standard form, an authored version", f"{_T}/fidic_red_2017?version=0", expect=404, by="python"),
    Case("a template of an odd moment", f"{_T}/fremd", expect=0, by="python"),
    Case("a template, archived only", f"{_T}/alt", expect=404, by="python"),
    Case("a template, unknown", f"{_T}/nichts", expect=404, by="python"),
    Case("a template, no such version", f"{_T}/HAUS-1?version=9", expect=404, by="python"),
    *(Case(f"a template, version {v}", f"{_T}/HAUS-1?version={v}", expect=422, by="python") for v in ("-1", "x")),
    Case("versions", f"{_T}/HAUS-1/versions", check=lambda body: [row["version"] for row in body] == [1, 2, 3]),
    Case("versions of a standard form", f"{_T}/fidic_red_2017/versions", expect=500, by="python"),
    Case("versions of nothing", f"{_T}/nichts/versions", check=size(0)),
    Case("shares of a saving", f"{_SHARE}900000.01", check=shows(savings="99999.9900", owner_share="62499.9938")),
    Case("shares of nothing spent", f"{_SHARE}0", check=shows(savings="1000000.0000")),
    Case("shares of nothing spent, two places", f"{_SHARE}0.00", check=shows(actual_cost="0.00")),
    Case("shares between target and cap", f"{_SHARE}1050000", check=shows(savings="0", overrun="0")),
    Case("shares of an overrun", f"{_SHARE}1200000.5", check=shows(overrun="99999.9500")),
    Case("shares of a credit", f"{_SHARE}-5"),
    Case("shares of a number with an exponent", f"{_SHARE}1e5", expect=0, by="python"),
    *(Case(f"shares of {text!r}", f"{_SHARE}{text}", expect=422, by="python") for text in ("", "viel", "NaN")),
    Case("shares of no cost", _SHARE.partition("?")[0], expect=422, by="python"),
    Case("shares of a lump sum", f"{ONE}/gainshare-preview?actual_cost=1", expect=400, by="python"),
    Case("shares without a split", f"{CONTRACTS}/{BARE}/gainshare-preview?actual_cost=1", expect=400, by="python"),
    Case("shares, unknown", f"{CONTRACTS}/{UNKNOWN}/gainshare-preview?actual_cost=1", expect=404, by="python"),
    Case("shares, foreign", f"{CONTRACTS}/{FOREIGN}/gainshare-preview?actual_cost=1", who="stranger", expect=404),
    Case(
        "securities held",
        f"{CONTRACTS}/{GMP}/security-coverage",
        check=shows(count=4, active_count=3, total_active_amount="1000.5001", by_status={"active": 3, "expired": 1}),
    ),
    Case("no securities", f"{CONTRACTS}/{BARE}/security-coverage", check=shows(total_active_amount="0")),
    Case("securities, unknown", f"{CONTRACTS}/{UNKNOWN}/security-coverage", expect=404, by="python"),
    Case("securities, foreign", f"{CONTRACTS}/{FOREIGN}/security-coverage", who="stranger", expect=404),
    Case("waivers", f"{_P}/{VALUED}/lien-waivers", check=size(2)),
    Case("waivers of null", f"{_P}/{MADE}/lien-waivers", check=size(0)),
    Case("waivers, none", f"{_P}/{PRIOR}/lien-waivers", check=size(0)),
    Case(
        "a grid",
        f"{_P}/{VALUED}/valuation-grid",
        check=lambda body: (
            {row["cumulative_certified_qty"] for row in body["rows"]} == {"5.8333", "0.0000"}
            and body["totals"] == {"submitted": "143.4500", "assessed": "49.38", "certified": "41.15"}
        ),
    ),
    Case("a grid of the first claim", f"{_P}/{PRIOR}/valuation-grid", check=lambda body: len(body["rows"]) == 1),
    Case("a grid that fell, with a note", f"{_P}/{FELL}/valuation-grid", check=shows(note="Aufmaß berichtigt")),
    Case("a grid that fell, without one", f"{_P}/{PRINTED}/valuation-grid", by="python"),
    Case("a grid with a finding", f"{_P}/{DISPUTED}/valuation-grid", by="python"),
    *(
        case
        for tail in ("lien-waivers", "payment-forms", "valuation-grid")
        for case in (
            Case(f"unknown claim, {tail}", f"{_P}/{UNKNOWN}/{tail}", expect=404, by="python"),
            Case(f"foreign claim, {tail}", f"{_P}/{FOREIGN_CLAIM}/{tail}", who="stranger", expect=404),
        )
    ),
    Case("forms in the States", f"{_P}/{VALUED}/payment-forms", check=size(1), before=stands("us", "{}")),
    Case("forms in Germany", f"{_P}/{VALUED}/payment-forms", check=size(0), before=stands("DE", '{"country": "USA"}')),
    Case(
        "forms by the address",
        f"{_P}/{VALUED}/payment-forms",
        check=size(1),
        before=stands(None, '{"country": " Canada "}'),
    ),
    Case(
        "forms by three letters", f"{_P}/{VALUED}/payment-forms", check=size(1), before=stands("", '{"country": "AUS"}')
    ),
    Case("forms, no country", f"{_P}/{VALUED}/payment-forms", check=size(0), before=stands("", '{"country": ""}')),
    Case("forms as the project stands", f"{_P}/{VALUED}/payment-forms", before=moved_back),
]

# ── VAT regimes ─────────────────────────────────────────────────────────

_VAT = f"{ROOT}/vat-regimes/?project_id={{shared}}"
BASE[f"{ROOT}/vat-regimes/"] = _VAT
_RATES = "oe_i18n_tax_config"
_WAITS = '{"local_confirmation": {"required": true, "status": "%s"}}'


def taxed(country: str | None, *rates: tuple[str, str | None, str | None, str]):  # noqa: ANN201
    """The project moves to a country whose tax table holds these rates: percent, first day, last day, notes."""

    async def move(world: World) -> None:
        await stands(country, "{}")(world)
        await world.db.execute(f"DELETE FROM {_RATES} WHERE tax_name LIKE 'compare %'")
        # The shipped rates of the same code would count beside these.
        await world.db.execute(f"UPDATE {_RATES} SET tax_code = 'ASIDE' WHERE tax_code = 'VAT_CONSTR'")
        for at, (rate, starts, ends, metadata) in enumerate(rates):
            await world.add(
                _RATES,
                country_code="EG",
                tax_name=f"compare {at}",
                tax_code="VAT_CONSTR",
                rate_pct=rate,
                tax_type="vat",
                combination="national",
                effective_from=starts,
                effective_to=ends,
                is_default=False,
                metadata=metadata,
            )

    return move


async def untaxed(world: World) -> None:
    await world.db.execute(f"DELETE FROM {_RATES} WHERE tax_name LIKE 'compare %'")
    await world.db.execute(f"UPDATE {_RATES} SET tax_code = 'VAT_CONSTR' WHERE tax_code = 'ASIDE'")
    await moved_back(world)


def offers(**rates: str | None):  # noqa: ANN201
    """The regimes in their order, each with its rate on the whole price."""
    return lambda body: (
        [(row["code"].removeprefix("EG_CONSTR_"), row["effective_rate_pct"]) for row in body["regimes"]]
        == [*rates.items()]
    )


_EGYPT = (("5.0", None, "2025-07-17", "{}"), ("14", "2025-07-18", None, "{}"))
CASES += [
    Case(
        "regimes",
        f"{_VAT}&on=2026-01-01",
        check=offers(STANDARD="14", TRANSITIONAL_36="5.04"),
        before=taxed("EG", *_EGYPT),
    ),
    Case("regimes, viewer", f"{_VAT}&on=2026-01-01", who="viewer"),
    Case("regimes, German", f"{_VAT}&on=2026-01-01", headers={"Accept-Language": "de"}),
    Case("regimes of today", _VAT, check=size(4)),
    Case("regimes on the last day", f"{_VAT}&on=2025-07-17", check=offers(SCHEDULE_5="5.0")),
    Case("regimes on the first day", f"{_VAT}&on=2025-07-18", check=offers(STANDARD="14", TRANSITIONAL_36="5.04")),
    Case("regimes before all of them", f"{_VAT}&on=2016-09-07", check=offers()),
    *(Case(f"regimes on {day!r}", f"{_VAT}&on={day}", expect=422, by="python") for day in ("", "2026-02-30", "x")),
    Case("regimes of no project", f"{ROOT}/vat-regimes/", expect=422, by="python"),
    Case("regimes of a foreign project", f"{ROOT}/vat-regimes/?project_id={{foreign}}", who="stranger", expect=404),
    Case("regimes, a role without the permission", _VAT, who="nobody", expect=403),
    Case(
        "regimes with two rates",
        f"{_VAT}&on=2026-01-01",
        check=offers(STANDARD=None, TRANSITIONAL_36=None),
        before=taxed("eg", *_EGYPT, ("15", None, None, "{}")),
    ),
    Case(
        "regimes with a rate to be confirmed",
        f"{_VAT}&on=2026-01-01",
        check=offers(STANDARD="14.00", TRANSITIONAL_36="5.0400"),
        before=taxed("EG", ("14.00", None, None, _WAITS % "confirmed"), ("15", None, None, _WAITS % "open")),
    ),
    Case(
        "regimes with a rate that is no number",
        f"{_VAT}&on=2026-01-01",
        check=offers(STANDARD=None, TRANSITIONAL_36=None),
        by="python",
        before=taxed("EG", ("14 %", None, None, "{}")),
    ),
    Case("regimes of a country without any", _VAT, check=shows(country_code="GB", regimes=[]), before=taxed("UK")),
    Case("regimes of no country", _VAT, check=shows(country_code=None, regimes=[]), before=taxed(None)),
    Case("regimes as the project stands", _VAT, before=untaxed),
]


_PAID = dict.fromkeys(_TOLD, 2)
#: A certified claim is invoiced, and both are told.
_INVOICED = {
    "UPDATE oe_contracts_progress_claim": 1,
    "INSERT oe_finance_invoice": 1,
    "INSERT oe_activity_log": 2,
    **dict.fromkeys(_TOLD, 3),
}
_INVOICED_DUE = {**_INVOICED, "UPDATE oe_contracts_milestone": 1}


def move(name: str, verb: str, claim: str, expect: int = 200, told: bool = True, **how: Any) -> Case:
    leaves: dict[str, int] = {}
    if expect == 200:
        leaves = {"UPDATE oe_contracts_progress_claim": 1, **(_TOLD if told else {})}
    how = {"who": "manager", "leaves": leaves, **how}
    return Case(name, f"{_C}/{claim}/{verb}", method="POST", expect=expect, **how)


def plan(name: str, contract_id: str, **how: Any) -> Case:
    return Case(name, f"{CONTRACTS}/{contract_id}/payment-plan", **how)


CASES += BREAKDOWN_CASES
CASES += [
    plan("a plan with findings", PLANNED, check=lambda body: len(body["findings"]) == 5),
    plan("a plan with findings, German", PLANNED, headers=GERMAN),
    plan("a contract without instalments", BARE_PLAN, check=lambda body: body["lines"] == []),
    plan("the plan of an unknown contract", UNKNOWN, expect=404, by="python"),
    plan("the plan of a foreign contract", FOREIGN, who="stranger", expect=404),
]

_VALUED = {"UPDATE oe_contracts_progress_claim_line": 1, "INSERT oe_activity_log": 1}


def value(name: str, body: dict[str, Any], line: str = OPEN_LINE, expect: int = 200, **how: Any) -> Case:
    how = {"who": "manager", "leaves": _VALUED if expect == 200 else {}, **how}
    path = f"{ROOT}/progress-claim-lines/{line}/quantities"
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


CASES += [
    value("assessed", {"assessed_qty": "9.5"}),
    value("assessed and certified", {"assessed_qty": 9, "certified_qty": 8.5}),
    value("a zero is written down", {"certified_qty": 0}),
    value("more places than the column", {"assessed_qty": "9.123456"}),
    value("assessed twice", {"assessed_qty": 9}, again=200, leaves=dict.fromkeys(_VALUED, 2)),
    value("nothing sent", {}, leaves={}),
    value("nulls", {"assessed_qty": None, "certified_qty": None}, leaves={}),
    value("assessed above submitted", {"assessed_qty": 11}, by="python"),
    value("certified above assessed", {"assessed_qty": 5, "certified_qty": 6}, by="python"),
    value("a negative quantity", {"assessed_qty": -1}, expect=422, by="python"),
    value("a quantity on a certified claim", {"certified_qty": 1}, PAID_LINE, 409, by="python"),
    value("a quantity on a certified claim, German", {"certified_qty": 1}, PAID_LINE, 409, by="python", headers=GERMAN),
    value("an unknown claim line", {"assessed_qty": 1}, UNKNOWN, 404, by="python"),
    value("a line of a project of someone else", {"assessed_qty": 1}, expect=404, who="stranger"),
]

CASES += [
    move("a submitted claim approved", "approve", TO_APPROVE),
    move("approved twice", "approve", TO_APPROVE, again=400),
    move("a submitted claim rejected", "reject", TO_APPROVE, told=False),
    move("an approved claim rejected", "reject", TO_REJECT, told=False),
    move(
        "a certified claim paid with its instalment",
        "mark-paid",
        TO_PAY,
        leaves={"UPDATE oe_contracts_progress_claim": 1, "UPDATE oe_contracts_milestone": 1, **_PAID},
    ),
    move("approve an unknown claim", "approve", UNKNOWN, 404, by="python"),
    move("approve for a stranger", "approve", TO_APPROVE, 404, who="stranger"),
    move("approve a rejected claim", "approve", REJECTED, 400, by="python"),
    move("reject a certified claim", "reject", TO_PAY, 409, by="python"),
    move("reject a certified claim, German", "reject", TO_PAY, 409, by="python", headers=GERMAN),
    move("pay a claim that is not certified", "mark-paid", TO_APPROVE, 400, by="python"),
    move(
        "a claim without lines certified with its instalment",
        "certify",
        CERT_BARE,
        body={},
        again=400,
        leaves=_INVOICED_DUE,
    ),
    move(
        "a claim certified by amount",
        "certify",
        CERT_BARE,
        body={"valuation_basis": "amount"},
        leaves=_INVOICED_DUE,
    ),
    move(
        "a claim certified on its lines",
        "certify",
        CERT_LINES,
        body={"reduction_reason": None},
        leaves={**_INVOICED, "INSERT oe_finance_invoice_item": 1},
    ),
    move("certify without a body", "certify", CERT_BARE, by="python", leaves=_INVOICED_DUE),
    move("certify a claim the engine has not worked out", "certify", CERT_OPEN, body={}, by="python", leaves=_INVOICED),
    move("certify a submitted claim", "certify", TO_APPROVE, 400, body={}, by="python"),
    move("certify a claim twice over", "certify", TO_PAY, 400, body={}, by="python"),
    move("certify an unknown claim", "certify", UNKNOWN, 404, body={}, by="python"),
    move("certify for a stranger", "certify", CERT_BARE, 404, body={}, who="stranger"),
    move("certify on an unknown basis", "certify", CERT_BARE, 422, body={"valuation_basis": "all"}, by="python"),
]

# ── Moves, copies and clause templates ───────────────────────────────────

_T = f"{ROOT}/contract-templates"
_VERSION = f"{_T}/{{template_code}}/versions/{{version}}"
_DRAFT = f"{_T}/entwurf/versions/1"
_AT = f"{CONTRACTS}/{{contract_id}}"
BASE |= {
    f"POST {_E}/{{eot_id}}/submit": f"{_E}/{{eot_id_shared}}/submit",
    f"POST {_E}/{{eot_id}}/review": f"{_E}/{SUBMITTED}/review",
    f"POST {_E}/{{eot_id}}/withdraw": f"{_E}/{SUBMITTED}/withdraw",
    f"POST {_AT}/suspend": f"{CONTRACTS}/{RUNNING}/suspend",
    f"POST {_AT}/resume": f"{CONTRACTS}/{PAUSED}/resume",
    f"POST {_AT}/terminate": f"{CONTRACTS}/{RUNNING}/terminate",
    f"POST {_AT}/close": f"{CONTRACTS}/{AGREED_IN}/close",
    f"POST {_AT}/clone": f"{CONTRACTS}/{WHOLE}/clone",
    f"POST {_AT}/split": f"{CONTRACTS}/{WHOLE}/split",
    f"POST {_T}/{{template_code}}/fork": f"{_T}/nec4_ecc_option_a/fork",
    f"POST {_T}/{{template_code}}/versions": f"{_T}/eigen/versions",
    f"PATCH {_VERSION}": _DRAFT,
    f"PUT {_VERSION}/clauses": f"{_DRAFT}/clauses",
    f"POST {_VERSION}/publish": f"{_DRAFT}/publish",
    f"POST {_VERSION}/archive": f"{_DRAFT}/archive",
}
_PART = {"new_code": "TV-1", "line_ids": [WHOLE_LINE]}
_NEW_TEMPLATE = {"code": "haus-1", "name": "Hausvertrag"}
BODY |= {
    f"POST {_AT}/close": {"contract_id": AGREED_IN, "status": "agreed"},
    f"POST {_AT}/clone": {"new_code": "K-1"},
    f"POST {_AT}/split": _PART,
    f"POST {_T}/": _NEW_TEMPLATE,
    f"POST {_T}/{{template_code}}/fork": {"new_code": "haus-2"},
    f"PATCH {_VERSION}": {"family": "eigen"},
    f"PUT {_VERSION}/clauses": {"clauses": [{"number": "1"}]},
}


def step(name: str, path: str, table: str, expect: int = 200, rows: int = 1, **how: Any) -> Case:
    leaves = {f"UPDATE oe_contracts_{table}": rows} if expect == 200 else {}
    how = {"who": "manager", "leaves": leaves, **how}
    return Case(name, path, method="POST", expect=expect, **how)


def close(name: str, within: str, body: dict[str, Any], leaves: dict[str, int], expect: int = 200, **how: Any) -> Case:
    sent = {"contract_id": within, **body}
    how = {"who": "manager", "leaves": leaves, **how}
    return Case(name, f"{CONTRACTS}/{within}/close", method="POST", body=sent, expect=expect, **how)


def copy(name: str, what: str, body: dict[str, Any], leaves: dict[str, int] | None, **how: Any) -> Case:
    how = {"who": "manager", "expect": 201, "leaves": leaves, **how}
    return Case(name, f"{CONTRACTS}/{WHOLE}/{what}", method="POST", body=body, **how)


def paper(name: str, method: str, path: str, body: Any, leaves: dict[str, int], expect: int = 200, **how: Any) -> Case:
    how = {"who": "manager", "leaves": leaves, **how}
    if body is not None:
        how["body"] = body
    return Case(name, path, method=method, expect=expect, **how)


_ACCOUNTED = {"retention_held": "50", "retention_released": 0}
_MADE = {"INSERT oe_contracts_final_account": 1, **_TOLD}
_RESTATED = {"UPDATE oe_contracts_final_account": 1, **_TOLD}
_COMPLETED = {"UPDATE oe_contracts_contract": 1}
_NEW = {"INSERT oe_contracts_contract": 1, **_TOLD}
_SETTINGS = {
    "INSERT oe_contracts_retention_schedule": 1,
    "INSERT oe_contracts_fee_structure": 1,
    "INSERT oe_contracts_gainshare_configuration": 1,
    "INSERT oe_contracts_ld_clause": 2,
}
_COPIED = {"INSERT oe_contracts_contract_line": 3}
#: The parent of one line and the plain link of another.
_COVERED = {"INSERT oe_contracts_sov_allocation": 3, "UPDATE oe_contracts_contract_line": 2}
_SECTION = "INSERT oe_contracts_template_clause"
_HEAD = "INSERT oe_contracts_template"
_CLAUSES_SENT = [
    {"number": " 2.1 ", "title": "Vergütung ", "body": "Text", "sort_order": 5, "risk_level": "high"},
    {"number": "2", "risk_note": "prüfen", "is_optional": True},
    {"number": "1.9", "sort_order": 1},
]
_NEVER = {"clauses": [{"number": "1"}, {"number": " 1 "}]}

MOVES = [
    # Claims for more time.
    step(
        "submitted", f"{_E}/{{eot_id_shared}}/submit", "eot_claim", leaves={"UPDATE oe_contracts_eot_claim": 1, **_TOLD}
    ),
    step("submitted twice", f"{_E}/{{eot_id_shared}}/submit", "eot_claim", again=400, leaves=None),
    step("reviewed", f"{_E}/{SUBMITTED}/review", "eot_claim"),
    step("a draft withdrawn", f"{_E}/{{eot_id_shared}}/withdraw", "eot_claim"),
    step("withdrawn under review", f"{_E}/{EOT_REVIEW}/withdraw", "eot_claim"),
    step("of someone else", f"{_E}/{{eot_id_shared}}/withdraw", "eot_claim", 404, who="stranger"),
    *refused("a draft reviewed", "POST", f"{_E}/{{eot_id_shared}}/review", 400),
    *refused("a granted claim withdrawn", "POST", f"{_E}/{GRANTED}/withdraw", 400),
    *refused("an unknown claim", "POST", f"{_E}/{UNKNOWN}/submit", 404),
    # The state of a contract.
    step("suspended", f"{CONTRACTS}/{RUNNING}/suspend", "contract"),
    step("terminated", f"{CONTRACTS}/{RUNNING}/terminate", "contract"),
    step("a draft terminated", f"{_NESTED}/terminate", "contract"),
    step("terminated twice", f"{CONTRACTS}/{RUNNING}/terminate", "contract", again=400),
    step(
        "resumed with what the schedule reached",
        f"{CONTRACTS}/{SUSPENDED}/resume",
        "contract",
        who="lead",
        leaves={"UPDATE oe_contracts_contract": 1, "UPDATE oe_contracts_milestone": 4},
    ),
    step("suspended by a stranger", f"{CONTRACTS}/{RUNNING}/suspend", "contract", 404, who="stranger"),
    step("suspended by a viewer", f"{CONTRACTS}/{RUNNING}/suspend", "contract", 403, who="viewer", by="python"),
    *refused("a draft suspended", "POST", f"{_NESTED}/suspend", 400),
    *refused("an ended contract resumed", "POST", f"{CONTRACTS}/{ENDED}/resume", 400),
    Case("a draft resumed", f"{_NESTED}/resume", method="POST", expect=0, who="manager", by="python", leaves=None),
    # The final account.
    close(
        "figures from the claims", RUNNING, _ACCOUNTED, {**_MADE, **_COMPLETED}, check=shows(final_balance="600.2500")
    ),
    close(
        "every figure stated",
        RUNNING,
        {
            "final_contract_value": "1000",
            "total_paid": "900.123456",
            "retention_held": 5,
            "retention_released": "1.5",
            "final_balance": "-0.5",
            "sign_off_date": "2026-12-01",
            "sign_off_by": " M. Weber ",
            "status": "agreed",
            "notes": " geprüft ",
        },
        {**_MADE, **_COMPLETED},
    ),
    close("closed twice", RUNNING, _ACCOUNTED, None, again=200),
    close("retention from the ledger", RUNNING, {}, None, by="python"),
    close("a draft contract stays a draft", FRAMEWORK, _ACCOUNTED, _MADE),
    close("agreed as it stands", AGREED_IN, {"status": "agreed", "total_paid": "10.5000"}, _RESTATED),
    close("agreed, now closed with a note", AGREED_IN, {"status": "closed", "notes": "Ende"}, _RESTATED),
    close("closed, agreed again", CLOSED_IN, {"status": "agreed"}, _RESTATED),
    close("disputed with new figures", DISPUTED_IN, {"status": "agreed", "total_paid": "9"}, _RESTATED),
    close("of someone else", RUNNING, _ACCOUNTED, {}, 404, who="stranger"),
    *refused(
        "agreed, another figure",
        "POST",
        f"{CONTRACTS}/{AGREED_IN}/close",
        409,
        {"contract_id": AGREED_IN, "status": "agreed", "total_paid": "11"},
    ),
    *refused("closed, a draft", "POST", f"{CONTRACTS}/{CLOSED_IN}/close", 409, {"contract_id": CLOSED_IN}),
    *refused(
        "a new account closed",
        "POST",
        f"{CONTRACTS}/{RUNNING}/close",
        409,
        {"contract_id": RUNNING, "status": "closed", **_ACCOUNTED},
    ),
    *refused("another contract in the body", "POST", f"{CONTRACTS}/{RUNNING}/close", 400, {"contract_id": _WC}),
    # Copies.
    copy(
        "a copy in the project",
        "clone",
        {"new_code": " K-1 "},
        {**_NEW, **_SETTINGS, **_COPIED, **_COVERED},
        check=shows(status="draft", title="Rohbau (clone)", signed_at=None, pay_when_paid=False),
    ),
    copy(
        "a copy in another project",
        "clone",
        {"new_code": "K-2", "new_title": "Süd", "target_project_id": "{plan_case}"},
        {**_NEW, **_SETTINGS, **_COPIED, "UPDATE oe_contracts_contract_line": 1},
    ),
    copy("the head alone", "clone", {"new_code": "K-3", "include_lines": False, "copy_subconfigs": False}, _NEW),
    copy("a code used twice", "clone", {"new_code": "K-4"}, None, again=409),
    copy("the same code at once", "clone", {"new_code": "K-5"}, None, together=2, statuses=(201, 409)),
    copy("to a project of someone else", "clone", {"new_code": "K-6", "target_project_id": "{foreign}"}, {}, expect=0),
    copy("without a code", "clone", {"new_code": " "}, {}, expect=422, by="python"),
    *refused("a code in use", "POST", f"{CONTRACTS}/{WHOLE}/clone", 409, {"new_code": "W-running"}),
    copy(
        "one line",
        "split",
        {**_PART, "counterparty_id": TRADE},
        {
            **_NEW,
            "INSERT oe_contracts_contract_line": 1,
            "INSERT oe_contracts_sov_allocation": 1,
            "UPDATE oe_contracts_contract_line": 1,
        },
        check=shows(total_value="100.0000", counterparty_type="subcontractor", title="Rohbau (subcontract)"),
    ),
    copy(
        "every line, one of them twice",
        "split",
        {"new_code": "TV-2", "line_ids": [SHARED_LINE, PART_LINE, WHOLE_LINE, PART_LINE]},
        {**_NEW, **_COPIED, **_COVERED},
    ),
    copy("a line that shares its position", "split", {"new_code": "TV-3", "line_ids": [PART_LINE]}, None, by="python"),
    copy("no lines", "split", {"new_code": "TV-4", "line_ids": []}, {}, expect=422, by="python"),
    copy("split by a stranger", "split", _PART, {}, expect=404, who="stranger"),
    *refused(
        "a line of another contract", "POST", f"{CONTRACTS}/{WHOLE}/split", 400, {**_PART, "line_ids": [BILLED_LINE]}
    ),
    *refused("an ended contract split", "POST", f"{CONTRACTS}/{ENDED}/split", 409, _PART),
    *refused("a subcontract split", "POST", f"{CONTRACTS}/{BARE}/split", 409, _PART),
    # Clause templates.
    paper("the least", "POST", f"{_T}/", _NEW_TEMPLATE, {_HEAD: 1}, 201),
    paper(
        "every field",
        "POST",
        f"{_T}/",
        {
            "code": " haus-3 ",
            "name": " Hausvertrag Süd ",
            "family": "eigen",
            "description": "Für Umbauten",
            "retention_release_event": "taking_over",
            "clauses": _CLAUSES_SENT,
        },
        {_HEAD: 1, _SECTION: 3},
        201,
        check=shows(retention_release_event="substantial_completion", clause_count=3),
    ),
    paper("a code twice", "POST", f"{_T}/", _NEW_TEMPLATE, {_HEAD: 1}, 201, again=409),
    paper("by a viewer", "POST", f"{_T}/", _NEW_TEMPLATE, {}, 403, who="viewer", by="python"),
    *refused("the code of a standard form", "POST", f"{_T}/", 409, {**_NEW_TEMPLATE, "code": "nec4_ecc_option_a"}),
    *refused("a number twice", "POST", f"{_T}/", 400, {**_NEW_TEMPLATE, **_NEVER}),
    *refused("no such risk", "POST", f"{_T}/", 422, {**_NEW_TEMPLATE, "clauses": [{"number": "1", "risk_level": "x"}]}),
    paper("a fork", "POST", f"{_T}/nec4_ecc_option_a/fork", {"new_code": "haus-4"}, None, 201),
    paper("a named fork", "POST", f"{_T}/aia_a201_2017/fork", {"new_code": "h", "new_name": "Haus"}, None, 201),
    *refused("a fork of no form", "POST", f"{_T}/eigen/fork", 404, {"new_code": "haus-5"}),
    *refused("a fork to a code in use", "POST", f"{_T}/nec4_ecc_option_a/fork", 409, {"new_code": "eigen"}),
    paper(
        "the next version", "POST", f"{_T}/eigen/versions", None, {_HEAD: 1, _SECTION: 3}, 201, check=shows(version=3)
    ),
    paper("the next version twice", "POST", f"{_T}/eigen/versions", None, {_HEAD: 1, _SECTION: 3}, 201, again=409),
    *refused("a draft is open", "POST", f"{_T}/entwurf/versions", 409),
    *refused("no such template", "POST", f"{_T}/nichts/versions", 404),
    paper(
        "the head changed",
        "PATCH",
        _DRAFT,
        {"name": " Neu ", "description": "", "retention_release_event": "final_account"},
        {"UPDATE oe_contracts_template": 1},
    ),
    paper("nothing changed", "PATCH", _DRAFT, {"name": None}, {}),
    paper("an empty name", "PATCH", _DRAFT, {"name": " "}, {}, 422, by="python"),
    *refused("a published head changed", "PATCH", f"{_T}/eigen/versions/2", 409, {"name": "x"}),
    *refused("a version that is not there", "PATCH", f"{_T}/eigen/versions/9", 404, {"name": "x"}),
    paper(
        "other clauses",
        "PUT",
        f"{_DRAFT}/clauses",
        {"clauses": _CLAUSES_SENT},
        {"DELETE oe_contracts_template_clause": 3, _SECTION: 3},
    ),
    paper("no clauses", "PUT", f"{_DRAFT}/clauses", {}, {"DELETE oe_contracts_template_clause": 3}),
    *refused("clauses with a number twice", "PUT", f"{_DRAFT}/clauses", 400, _NEVER),
    paper("published", "POST", f"{_DRAFT}/publish", None, {"UPDATE oe_contracts_template": 1}),
    paper("published twice", "POST", f"{_DRAFT}/publish", None, {"UPDATE oe_contracts_template": 1}, again=409),
    *refused("published without clauses", "POST", f"{_T}/leer/versions/1/publish", 400),
    paper("archived", "POST", f"{_T}/eigen/versions/2/archive", None, {"UPDATE oe_contracts_template": 1}),
    paper("archived twice", "POST", f"{_DRAFT}/archive", None, {"UPDATE oe_contracts_template": 2}, again=200),
]
CASES += MOVES

# ── The note on a valuation ──────────────────────────────────────────────

_NOTE = f"{_C}/{{claim_id}}/valuation-note"
_NOTED = f"{_C}/{VALUED}/valuation-note"
BASE |= {f"PUT {_NOTE}": _NOTED}
BODY |= {f"PUT {_NOTE}": {"note": "Aufmaß berichtigt"}}
_LEFT = {"UPDATE oe_contracts_progress_claim": 1, "INSERT oe_activity_log": 1}


def note(name: str, body: Any, expect: int = 200, path: str = _NOTED, **how: Any) -> Case:
    how = {"who": "manager", "leaves": _LEFT if expect == 200 else {}, **how}
    return Case(name, path, method="PUT", body=body, expect=expect, **how)


async def noted(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_contracts_progress_claim SET metadata = jsonb_set(metadata::jsonb, '{valuation_note}', '\"neu\"') "
        "WHERE id = $1",
        VALUED,
    )


CASES += [
    note(
        "note a valuation",
        {"note": "  Aufmaß berichtigt \n"},
        check=shows(note="Aufmaß berichtigt"),
    ),
    note("clear a note", {"note": ""}, check=shows(note="")),
    note("a note left out", {}, check=shows(note="")),
    note("the longest note", {"note": "x" * 2000}),
    note("note a claim that had one", {"note": "neu"}, path=f"{_C}/{FELL}/valuation-note"),
    note("note the first claim", {"note": "erste"}, path=f"{_C}/{PRIOR}/valuation-note"),
    note("note twice", {"note": "neu"}, again=200, leaves=dict.fromkeys(_LEFT, 2)),
    # The note is there before, so every one of the three logs the same change whoever comes first.
    note(
        "note at once",
        {"note": "neu"},
        together=3,
        before=noted,
        leaves={"UPDATE oe_contracts_progress_claim": 1, "INSERT oe_activity_log": 3},
    ),
    note(
        "a note taken from a total that fell",
        {"note": " "},
        path=f"{_C}/{FELL}/valuation-note",
        by="python",
    ),
    note(
        "note a claim with a finding",
        {"note": "neu"},
        path=f"{_C}/{DISPUTED}/valuation-note",
        by="python",
    ),
    note("a note too long", {"note": "x" * 2001}, 422, by="python"),
    note("a note of null", {"note": None}, 422, by="python"),
    note("a note that is a number", {"note": 7}, 422, by="python"),
    note(
        "note an unknown claim",
        {"note": "neu"},
        404,
        path=f"{_C}/{UNKNOWN}/valuation-note",
        by="python",
    ),
    note("note without the right", {"note": "neu"}, 403, who="viewer"),
]

# ── The party register ───────────────────────────────────────────────────

_PARTIES = f"{CONTRACTS}/{{contract_id}}/parties"
_PARTY_ONE = f"{CONTRACTS}/parties/{{party_id}}"
_NEW_PARTIES = f"{_NESTED}/parties"
_PARTY = {
    "contract_id": _WC,
    "party_role": " guarantor ",
    "party_type": "external",
    "party_id": None,
    "display_name": " Bürgschaft & Söhne ",
    "is_primary": True,
    "contact_details": {"z": 1, "a": "ü"},
    "metadata": {"zz": 2, "a": None},
}
_PARTY_CHANGE = {name: value for name, value in _PARTY.items() if name not in ("contract_id", "party_id")}
RECORDS |= {f"PATCH {_PARTY_ONE}": True, f"DELETE {_PARTY_ONE}": True}
BASE |= {
    f"POST {_PARTIES}": _NEW_PARTIES,
    f"PATCH {_PARTY_ONE}": f"{CONTRACTS}/parties/{{party_id_shared}}",
    f"DELETE {_PARTY_ONE}": f"{CONTRACTS}/parties/{{party_id_shared}}",
}
BODY |= {f"POST {_PARTIES}": {"contract_id": _WC}, f"PATCH {_PARTY_ONE}": {"display_name": "neu"}}

WRITES_OF_PARTIES = [
    *created(_PARTIES.replace("{contract_id}", _WC), "party", _PARTY, {"party_role": "owner"}),
    *outside(f"{CONTRACTS}/{{of}}/parties", "party", {}),
    post("another contract in the path", f"{_OTHER}/parties", {"contract_id": _WC}, "party", 400, by="python"),
    post("a name too long", _NEW_PARTIES, {"contract_id": _WC, "display_name": "x" * 501}, "party", 422, by="python"),
    post("details of null", _NEW_PARTIES, {"contract_id": _WC, "contact_details": None}, "party", 422, by="python"),
    post("without the right", _NEW_PARTIES, {"contract_id": _WC}, "party", 403, who="viewer"),
    *altered(f"{CONTRACTS}/parties", "party_id", "party", _PARTY_CHANGE, {"party_type": "company"}),
    patch(
        "a party linked",
        f"{CONTRACTS}/parties/{{party_id_shared}}",
        {"party_type": "contact", "party_id": UNKNOWN},
        "party",
    ),
    patch(
        "metadata of null",
        f"{CONTRACTS}/parties/{{party_id_shared}}",
        {"metadata": None},
        "party",
        500,
        by="python",
    ),
    *removed(f"{CONTRACTS}/parties", "party_id", "party"),
]
CASES += WRITES_OF_PARTIES

# ── A contract removed ───────────────────────────────────────────────────

_ONE_OF = f"{CONTRACTS}/{{contract_id}}"
BASE |= {f"DELETE {_ONE_OF}": f"{CONTRACTS}/{R_BARE}"}
_GONE = {"DELETE oe_contracts_contract": 1}


def remove(name: str, id: str, expect: int = 204, **how: Any) -> Case:
    how = {"who": "manager", "leaves": _GONE if expect == 204 else {}, **how}
    return Case(name, f"{CONTRACTS}/{id}", method="DELETE", expect=expect, **how)


CASES += [
    remove("remove a bare draft", R_BARE),
    remove("remove a draft with a party", R_PARTIED, leaves={**_GONE, "DELETE oe_contracts_party": 1}),
    remove("remove a draft with a draft claim", R_CLAIMED, leaves={**_GONE, "DELETE oe_contracts_progress_claim": 1}),
    remove("remove twice", R_BARE, again=404),
    remove("remove at once", R_BARE, together=3, statuses=(204, 404)),
    remove("remove a draft with a claim past draft", R_SENT_ON, 409, by="python"),
    remove("remove a draft with a billed line", R_BILLED, 409, by="python"),
    remove("remove a running contract", R_RUNNING, 400, by="python"),
    remove("remove a running contract, German", R_RUNNING, 400, by="python", headers=GERMAN),
    remove("remove an unknown contract", UNKNOWN, 404, by="python"),
    remove("remove a contract of someone else", R_BARE, 404, who="stranger"),
    remove("remove without the right", R_BARE, 403, who="viewer"),
]


async def sign_up(world: World) -> None:
    await unsigned(world)
    await world.fill(
        "oe_signing_session",
        project_id=world.projects["shared"],
        document_ref=f"contract:{WC['shared']}",
        document_content_hash="x",
    )


async def unsigned(world: World) -> None:
    """Without the session of `sign_up`."""
    await world.db.execute("DELETE FROM oe_signing_session WHERE document_ref = $1", f"contract:{WC['shared']}")


CASES += [
    # Python first moves the session to the new hash and then sets its status.
    post(
        "a party of a contract to be signed",
        _NEW_PARTIES,
        {"contract_id": _WC},
        "party",
        by="python",
        before=sign_up,
        leaves={"INSERT oe_contracts_party": 1, "UPDATE oe_signing_session": 2},
    ),
]

# -- changing a line --------------------------------------------------------------------------------------------------

_LINE_ONE = f"{CONTRACTS}/lines/{{line_id_shared}}"
_LINE = {
    "parent_line_id": None,
    "code": "  01.02 ",
    "description": "Mauerwerk",
    "scope_section": "Rohbau",
    "line_type": "material",
    "unit": "m2",
    "quantity": "12.34567",
    "unit_rate": "7.891",
    "order_index": 3,
}
RECORDS |= {f"PATCH {CONTRACTS}/lines/{{line_id}}": True}
BASE |= {f"PATCH {CONTRACTS}/lines/{{line_id}}": _LINE_ONE}
BODY |= {f"PATCH {CONTRACTS}/lines/{{line_id}}": {"description": "neu"}}


async def put_in_force(world: World) -> None:
    await world.db.execute("UPDATE oe_contracts_contract SET status = 'active' WHERE id = $1", WC["shared"])


async def link_line(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_contracts_contract_line SET metadata = $2::text::json, cost_line_id = NULL WHERE id = $1",
        world.objects["line_id_shared"],
        f'{{"boq_position_id": "{UNKNOWN}"}}',
    )
    await world.db.execute("UPDATE oe_contracts_contract SET status = 'draft' WHERE id = $1", WC["shared"])


CASES += [
    patch("line: every field", _LINE_ONE, _LINE, "contract_line"),
    patch("line: the quantity alone", _LINE_ONE, {"quantity": -2}, "contract_line"),
    patch(
        "line: the same twice",
        _LINE_ONE,
        _LINE,
        "contract_line",
        again=200,
        leaves={"UPDATE oe_contracts_contract_line": 2},
    ),
    patch("line: at once", _LINE_ONE, _LINE, "contract_line", together=3),
    patch("line: nothing sent", _LINE_ONE, {}, "contract_line", 0, by="python", leaves=None),
    patch("line: a code of null", _LINE_ONE, {"code": None}, "contract_line", 0, by="python", leaves={}),
    patch("line: metadata", _LINE_ONE, {"metadata": {"a": 1}}, "contract_line", 0, by="python", leaves=None),
    patch("line: an unknown kind", _LINE_ONE, {"line_type": "x"}, "contract_line", 422, by="python"),
    patch("line: too much", _LINE_ONE, {"quantity": "1e16"}, "contract_line", 422, by="python"),
    patch("line: unknown", f"{CONTRACTS}/lines/{UNKNOWN}", _LINE, "contract_line", 404, by="python"),
    patch("line: of someone else", _LINE_ONE, _LINE, "contract_line", 404, who="stranger"),
    patch("line: by a viewer", _LINE_ONE, _LINE, "contract_line", 403, who="viewer", by="python"),
    patch("line: of a contract in force", _LINE_ONE, _LINE, "contract_line", 409, by="python", before=put_in_force),
    patch(
        "line: linked and without a cost line",
        _LINE_ONE,
        _LINE,
        "contract_line",
        by="python",
        leaves=None,
        before=link_line,
    ),
]

_ADDED = f"{_NESTED}/lines"
_BULK = f"{_ADDED}/bulk"
_NEW_LINE = {**{name: value for name, value in _LINE.items() if name != "parent_line_id"}, "contract_id": _WC}
_LINE_META = {"z": 1, "a": "Ü", "n": {"b": [1.5, None]}}
BASE |= {
    f"POST {CONTRACTS}/{{contract_id}}/lines": _ADDED,
    f"POST {CONTRACTS}/{{contract_id}}/lines/bulk": _BULK,
}
BODY |= {
    f"POST {CONTRACTS}/{{contract_id}}/lines": {"contract_id": _WC, "code": "N-1"},
    f"POST {CONTRACTS}/{{contract_id}}/lines/bulk": {"lines": [{"contract_id": _WC, "code": "N-1"}]},
}


async def give_account(world: World) -> None:
    await world.db.execute("UPDATE oe_contracts_contract SET cost_line_id = $2 WHERE id = $1", WC["shared"], UNKNOWN)


def line(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    return post(f"new line: {name}", _ADDED, {"contract_id": _WC, **body}, "contract_line", expect, **how)


def bulk(name: str, lines: list[dict[str, Any]], expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {"INSERT oe_contracts_contract_line": len(lines)} if expect == 201 and lines else {})
    rows = [{"contract_id": _WC, **row} for row in lines]
    return post(f"lines: {name}", _BULK, {"lines": rows}, "contract_line", expect, **how)


CASES += [
    line("every field", _NEW_LINE),
    line("defaults", {}, check=shows(quantity="0", unit_rate="0", total_value="0", line_type="work", billed=False)),
    line("under another", {"parent_line_id": "{line_id_shared}", "code": "1.1"}),
    line("zeros with places", {"quantity": "0.000", "unit_rate": "1.50"}),
    line("the product has more places", {"quantity": "1.2345", "unit_rate": "6.7891"}),
    line("less work", {"quantity": "-3", "unit_rate": "12.5"}),
    line("numbers", {"quantity": 2.5, "unit_rate": 3}),
    line("metadata", {"metadata": _LINE_META}),
    line("nulls", {"parent_line_id": None, "scope_section": None, "unit": None}),
    line("twice", _NEW_LINE, again=201, leaves={"INSERT oe_contracts_contract_line": 2}),
    line("three at once", _NEW_LINE, together=3, leaves={"INSERT oe_contracts_contract_line": 3}),
    *(
        line(f"bad {name}", bad, 422, by="python")
        for name, bad in {
            "kind": {"line_type": "x"},
            "quantity": {"quantity": "1e16"},
            "code": {"code": "x" * 81},
            "place": {"order_index": -1},
            "metadata": {"metadata": None},
        }.items()
    ),
    *refused("new line: another contract in the path", "POST", f"{_OTHER}/lines", 400, {"contract_id": _WC}),
    *outside(f"{CONTRACTS}/{{of}}/lines", "contract_line", {}),
    line("by a viewer", {}, 403, who="viewer", by="python"),
    line("on a contract in force", {}, 409, by="python", before=put_in_force, borrowed=True),
    line("on a contract with an account", {}, 0, by="python", leaves=None, before=give_account, borrowed=True),
    # `link_line` has put this position on a line of the contract.
    line("linked to what another line bills", {"metadata": {"boq_position_id": UNKNOWN}}, 409, by="python"),
    bulk("two", [_NEW_LINE, {"code": "B", "quantity": "2", "unit_rate": "1.005", "metadata": _LINE_META}]),
    bulk("none", []),
    bulk("twice", [{"code": "A"}, {"code": "A"}], again=201, leaves={"INSERT oe_contracts_contract_line": 4}),
    bulk("one of them bad", [{"code": "A"}, {"line_type": "x"}], 422, by="python"),
    bulk("one of another contract", [{"code": "A"}, {"contract_id": WC["own"]}], 400, by="python"),
    bulk("one of another contract, German", [{"contract_id": WC["own"]}], 400, by="python", headers=GERMAN),
    bulk("by a stranger", [{"code": "A"}], 404, who="stranger"),
    bulk("by a viewer", [{"code": "A"}], 403, who="viewer", by="python"),
    bulk("on a contract in force", [{"code": "A"}], 409, by="python", before=put_in_force, borrowed=True),
    bulk("one of them linked", [{"code": "A"}, {"metadata": {"boq_position_id": UNKNOWN}}], 409, by="python"),
]


# -- what was billed on the schedule of values ------------------------------------------------------------------------

CASES += [
    Case("sov status", ONE + "/sov-status"),
    Case("sov status of a bare contract", f"{CONTRACTS}/{BARE}/sov-status", check=lambda body: body["by_line"] == {}),
    Case("sov status of a draft", f"{_NESTED}/sov-status"),
    Case("sov status of an unknown contract", f"{CONTRACTS}/{UNKNOWN}/sov-status", expect=404, by="python"),
    Case("sov status of someone else", f"{CONTRACTS}/{FOREIGN}/sov-status", who="stranger", expect=404),
]

# -- closing out ------------------------------------------------------------------------------------------------------

R_PROPOSED, R_APPROVED, R_ON_CLAIM, R_VOIDED = (f"c0417ac7-0000-4000-8000-0000000008{i:02}" for i in range(1, 5))


async def releases(world: World) -> None:
    """Releases of retention on a draft, one in each state."""
    figures = {"event": "manual", "withheld_for_open_items": Decimal("0"), "amount": Decimal("12.50")}
    for id, status in ((R_PROPOSED, "proposed"), (R_APPROVED, "approved"), (R_ON_CLAIM, "billed"), (R_VOIDED, "void")):
        await world.add(
            "oe_contracts_retention_release",
            id=id,
            contract_id=WC["shared"],
            status=status,
            document_ids="[]",
            metadata='{"z": "ü", "aa": 1}',
            **figures,
        )


_ACCOUNTS = f"{ROOT}/final-accounts/"
_VOID = f"{ROOT}/retention-releases/{{release_id}}/void"
_FRESH = {"contract_id": R_PARTIED}
_STATED = {
    **_FRESH,
    "final_contract_value": "1000.123456",
    "total_paid": 400,
    "retention_held": "50",
    "retention_released": 0,
    "final_balance": "600.5",
    "sign_off_date": "2026-03-31",
    "sign_off_by": "  A. Maurer ",
    "status": "agreed",
    "notes": " offen ",
}
BASE |= {f"POST {_ACCOUNTS}": _ACCOUNTS, f"POST {_VOID}": _VOID.replace("{release_id}", R_PROPOSED)}
BODY |= {f"POST {_ACCOUNTS}": _FRESH}


def account(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    return post(name, _ACCOUNTS, body, "final_account", expect, **{"who": "manager", **how})


def void(name: str, id: str, expect: int = 200, **how: Any) -> Case:
    how = {"who": "manager", "leaves": {"UPDATE oe_contracts_retention_release": 1} if expect == 200 else {}, **how}
    return Case(name, _VOID.replace("{release_id}", id), method="POST", expect=expect, **how)


CASES += [
    *[
        Case(f"{what} of {name}", f"{CONTRACTS}/{id}/{what}", **how)
        for what in ("dashboard", "final-account-checklist", "signing-sessions")
        for name, id, how in (
            ("a full contract", FULL, {}),
            ("a bare contract", BARE, {}),
            ("a draft", WC["shared"], {"before": unsigned}),
            ("an unknown contract", UNKNOWN, {"expect": 404, "by": "python"}),
            ("someone else", FOREIGN, {"expect": 404, "who": "stranger"}),
        )
    ],
    account("account: figures from the claims", _FRESH),
    account("account: every field", _STATED),
    account("account: agreed at once", {**_FRESH, "status": "agreed"}),
    account("account: a start that is none", {**_FRESH, "status": "closed"}, 409, by="python"),
    account("account: a day that is none", {**_FRESH, "sign_off_date": "31.03.2026"}, 422, by="python"),
    account("account: unknown contract", {"contract_id": UNKNOWN}, 404, by="python"),
    account("account: of someone else", _FRESH, 404, who="stranger"),
    account("account: by a viewer", _FRESH, 403, who="viewer"),
    void("void a proposed release", R_PROPOSED),
    void("void an approved release", R_APPROVED),
    void("void twice", R_PROPOSED, again=409),
    void("void at once", R_PROPOSED, together=3, statuses=(200, 409)),
    void("void a void release", R_VOIDED, 409, by="python"),
    void("void a billed release of no claim", R_ON_CLAIM),
    void("void an unknown release", UNKNOWN, 404, by="python"),
    void("void a release of someone else", R_PROPOSED, 404, who="stranger"),
    void("void by a viewer", R_PROPOSED, 403, who="viewer"),
]


_HAKEDIS = f"{ROOT}/progress-claims/{{claim_id}}/hakedis"


async def scheduled(world: World, contract_id: str, *rows: tuple[str, str, str, str]) -> list[str]:
    """Lines of a schedule of values: code, quantity, rate, value."""
    return [
        await world.fill(
            "oe_contracts_contract_line",
            contract_id=contract_id,
            code=code,
            description=f"Kalıp {code}",
            scope_section="Kaba yapı" if at else None,
            line_type="work",
            unit="m²" if at else None,
            quantity=Decimal(quantity),
            unit_rate=Decimal(rate),
            total_value=Decimal(value),
            order_index=at,
        )
        for at, (code, quantity, rate, value) in enumerate(rows)
    ]


async def billed(world: World, claim: str, line: str, quantity: str, amount: str, percent: str, **more: Any) -> None:
    figures = {
        "period_completed_qty": Decimal(quantity),
        "period_completed_value": Decimal(amount),
        "period_completed_pct": Decimal(percent),
        "cumulative_completed_value": Decimal(amount),
    }
    claim_id = world.objects[f"hk_{claim}"]
    await world.fill(
        "oe_contracts_progress_claim_line", progress_claim_id=claim_id, contract_line_id=line, **{**figures, **more}
    )


async def hakedis(world: World) -> None:
    """Contracts with a certificate: measured, at a lump sum, at cost, one that has a frozen one, one without."""
    shared = world.projects["shared"]
    preset = {"hakedis": {"preset": "TR"}}
    advanced = {"hakedis": {"preset": "TR", "advance_amount": "20.00"}}
    # The taxes need the amount above them, so this contract says that it adjusts no prices.
    fixed = {"hakedis": {"preset": "TR", "not_applicable": {"price_adjustment": "fixed prices"}}}
    for name, kind, party, party_id, total, terms, more in (
        ("measured", "unit_price", "subcontractor", TRADE, "3000.00", advanced, {}),
        ("lump", "lump_sum", "client", COMPANY, "1000.00", preset, {"start_date": "2026-01-01", "end_date": ""}),
        (
            "cost",
            "cost_plus",
            "client",
            None,
            "0",
            advanced,
            {"original_contract_value": Decimal("500.005"), "metadata": '{"change_order_total": "12.50"}'},
        ),
        ("past", "lump_sum", "subcontractor", PERSON, "2000.00", fixed, {}),
        ("plain", "lump_sum", "client", UNKNOWN, "10.00", {}, {}),
    ):
        world.objects[f"hkc_{name}"] = await world.fill(
            "oe_contracts_contract",
            project_id=shared,
            code=f"HK-{name}",
            title=f"Sözleşme {name}",
            contract_type=kind,
            counterparty_type=party,
            counterparty_id=party_id,
            total_value=Decimal(total),
            currency="TRY",
            retention_percent=Decimal("5"),
            retention_release_event="substantial_completion",
            status="active",
            terms=json.dumps(terms),
            **more,
        )
    # name, contract, status, end of the period, gross, more
    for at, (name, of_contract, status, ends, gross, more) in enumerate(
        (
            ("first", "measured", "paid", date(2026, 1, 31), "1000.33", {}),
            ("turned", "measured", "rejected", date(2026, 2, 10), "77.00", {}),
            ("open", "measured", "draft", date(2026, 2, 28), "500.10", {}),
            ("sold", "lump", "certified", date(2026, 1, 31), "350.00", {}),
            ("drawn", "lump", "draft", date(2026, 2, 15), "9.00", {}),
            ("sent", "lump", "submitted", date(2026, 2, 28), "150.00", {"application_date": date(2026, 3, 2)}),
            ("spent", "cost", "approved", None, "80.126", {"period_start": "2026-01-01", "period_end": "2026-01-31"}),
            ("spends", "cost", "submitted", None, "40.005", {"period_end": "2026-02-28T00:00:00"}),
            ("held", "past", "certified", date(2026, 1, 31), "1000.00", {}),
            ("next", "past", "approved", date(2026, 2, 28), "500.00", {"currency": ""}),
            ("plain", "plain", "draft", date(2026, 2, 28), "1.00", {}),
        )
    ):
        if name == "sent":
            more = {**more, "metadata": json.dumps({"prior_claim_ids": [world.objects["hk_sold"], 7]})}
        world.objects[f"hk_{name}"] = await world.fill(
            "oe_contracts_progress_claim",
            contract_id=world.objects[f"hkc_{of_contract}"],
            claim_number=f"HK-{at}",
            status=status,
            gross_amount=Decimal(gross),
            retention_amount=Decimal("5.00"),
            period_from=ends.replace(day=1) if ends else None,
            period_to=ends,
            **{"currency": "TRY", **more},
            **when(at),
        )

    parent, slab, wall, column = await scheduled(
        world,
        world.objects["hkc_measured"],
        ("01", "0", "0", "3000.00"),
        ("01.1", "100", "10.0033", "1000.33"),
        ("01.2", "20.5", "73.17", "1499.985"),
        ("02", "0", "0", "0"),
    )
    await world.db.execute(
        "UPDATE oe_contracts_contract_line SET parent_line_id = $1 WHERE id = ANY($2::text[])", parent, [slab, wall]
    )
    await billed(world, "first", slab, "100", "1000.33", "0")
    await billed(world, "turned", wall, "1", "77.00", "0")
    await billed(world, "open", wall, "6.8346", "500.0977", "0", materials_stored_value=Decimal("10.005"))
    await billed(world, "open", column, "0", "0.0023", "0")

    first, second, third, last = await scheduled(
        world,
        world.objects["hkc_lump"],
        ("1", "1", "300", "300.00"),
        ("2", "1", "600.005", "600.005"),
        ("3", "1", "99.995", "99.995"),
        ("4", "1", "0", "0"),
    )
    # Fifty of the first claim are on no line.
    await billed(world, "sold", first, "0", "150.00", "50")
    await billed(world, "sold", second, "0", "150.00", "0")
    await billed(world, "drawn", third, "0", "9.00", "9")
    await billed(world, "sent", first, "0", "60.00", "70", cumulative_completed_value=Decimal("210.00"))
    await billed(world, "sent", second, "0", "90.00", "0", prior_completed_value=Decimal("150.00"))
    await billed(world, "sent", last, "0", "0.00", "0", materials_stored_value=Decimal("3.335"))

    (only,) = await scheduled(world, world.objects["hkc_past"], ("1", "1", "2000", "2000.00"))
    await billed(world, "held", only, "0", "1000.00", "50")
    await billed(world, "next", only, "0", "500.00", "75", cumulative_completed_value=Decimal("1500.00"))
    await freeze(world, "progress_claim", world.objects["hk_held"], shared, "1000.00", date(2026, 1, 31))


def certificate(name: str, tail: str = "") -> str:
    return _HAKEDIS.replace("{claim_id}", "{hk_" + name + "}") + tail


def entered(name: str, tail: str, body: Any, expect: int = 200, claim: str = "open", **how: Any) -> Case:
    return Case(name, certificate(claim, tail), method="PUT", body=body, expect=expect, **{"leaves": {}, **how})


_ADVANCE, _BEFORE = "/lines/advance_recovery", "/lines/previous_certificates"
_TWELVE = {"state": "value", "amount": "12.5"}
_ENTRY = {"INSERT oe_contracts_certificate_line": 1}
_TAXED = {
    "INSERT oe_tax_withholding_statutory_calc": 1,
    "UPDATE oe_tax_withholding_statutory_calc": 1,
    "INSERT oe_tax_withholding_statutory_line": 5,
}
_CHOSEN = {
    "vat_withholding": {"state": "selected", "code": "601"},
    "income_withholding": {"state": "selected", "code": "construction_multi_year"},
    "stamp_duty": {"state": "not_applicable", "reason": "paid"},
    "buyer_is_designated": True,
}
_TURKEY = stands("TR", "{}")
_SHOWN = ("first", "turned", "open", "sold", "drawn", "sent", "spent", "spends", "held", "next")
CASES += [
    *(Case(f"certificate of {name}", certificate(name), check=shows(frozen=name == "held")) for name in _SHOWN),
    *(
        Case(f"certificate of {name} in {language}", certificate(name, "?locale=" + language))
        for name in ("open", "sent", "spends", "held")
        for language in ("en", "tr-en")
    ),
    Case("certificate, German", certificate("sent"), headers=GERMAN),
    Case("certificate in another language", certificate("open", "?locale=de"), expect=422, by="python"),
    Case("no certificate for this contract", certificate("plain"), expect=404),
    Case("certificate of nothing", _HAKEDIS.replace("{claim_id}", UNKNOWN), expect=404, by="python"),
    Case("certificate for a stranger", _HAKEDIS.replace("{claim_id}", FOREIGN_CLAIM), expect=404, who="stranger"),
    entered("certificate: an amount", _ADVANCE, {**_TWELVE, "note": " agreed "}, leaves=_ENTRY),
    entered("certificate: an amount twice", _ADVANCE, _TWELVE, leaves=_ENTRY, again=200),
    entered("certificate: an amount on an approved claim", _ADVANCE, _TWELVE, claim="spends", leaves=_ENTRY),
    entered("certificate: the total before", _BEFORE, {"state": "value", "amount": "900"}, leaves=_ENTRY),
    entered("certificate: the total of a certified one", _BEFORE, _TWELVE, 409, claim="next"),
    entered("certificate: nothing entered", _ADVANCE, {"state": "value"}, 422),
    entered("certificate: a computed line", "/lines/retention", _TWELVE, 409),
    entered("certificate: no such line", "/lines/nothing", _TWELVE, 404),
    entered("certificate: after payment", _ADVANCE, _TWELVE, 409, claim="first"),
    entered("certificate: a finer amount", _ADVANCE, {"state": "value", "amount": "1.00001"}, 422, by="python"),
    entered("certificate: an entry by a viewer", _ADVANCE, _TWELVE, 403, who="viewer"),
    entered("certificate: the final one", "/options", {"is_final": True}, leaves=_ENTRY, again=200),
    entered("certificate: the final one of a certified claim", "/options", {"is_final": True}, 409, claim="held"),
    entered("certificate: final, nothing said", "/options", {}, 422, by="python"),
    entered("certificate: final by a viewer", "/options", {"is_final": True}, 403, who="viewer"),
    entered("certificate: the taxes", "/taxes", _CHOSEN, claim="next", leaves=_TAXED, before=_TURKEY),
    entered("certificate: the taxes twice", "/taxes", _CHOSEN, claim="next", leaves=_TAXED, before=_TURKEY, again=200),
    entered("certificate: the taxes of nothing chosen", "/taxes", {}, claim="next", leaves=_TAXED, before=_TURKEY),
    entered("certificate: the taxes of an unknown total", "/taxes", _CHOSEN, 409, claim="sent", before=_TURKEY),
    entered("certificate: the taxes after payment", "/taxes", _CHOSEN, 409, claim="first", before=_TURKEY),
    entered("certificate: the taxes by a viewer", "/taxes", _CHOSEN, 403, claim="next", who="viewer"),
    Case("certificate for the country alone", certificate("plain"), before=_TURKEY),
    Case("certificate after the country is gone", certificate("plain"), expect=404, before=moved_back),
    *(
        Case(
            f"certificate: {name} of someone else",
            _HAKEDIS.replace("{claim_id}", FOREIGN_CLAIM) + tail,
            method="PUT",
            body=body,
            expect=404,
            who="stranger",
            leaves={},
        )
        for name, tail, body in (
            ("an entry", _ADVANCE, {"state": "unset"}),
            ("the final one", "/options", {"is_final": False}),
            ("the taxes", "/taxes", {}),
        )
    ),
]
BODY |= {
    f"PUT {certificate('open', _ADVANCE)}": _TWELVE,
    f"PUT {certificate('open', '/options')}": {"is_final": True},
    f"PUT {certificate('next', '/taxes')}": {},
}
BASE |= {
    f"GET {_HAKEDIS}": certificate("open"),
    f"PUT {_HAKEDIS}/lines/{{line_key}}": certificate("open", _ADVANCE),
    f"PUT {_HAKEDIS}/options": certificate("open", "/options"),
    f"PUT {_HAKEDIS}/taxes": certificate("next", "/taxes"),
}


_APPLICATION = f"{ROOT}/progress-claims/{{claim_id}}/payment-application"
_FORM = f"{ROOT}/progress-claims/{{claim_id}}/aia-application"


async def applications(world: World) -> None:
    """Claims with what the retention engine froze, money outside of the schedule, releases, changes and parties."""
    shared, ids = world.projects["shared"], world.objects
    # The cases of other modules count the changes of the shared project.
    apart = world.projects["plan_case"]
    orders = [
        await world.fill(
            "oe_changeorders_order",
            project_id=apart,
            code=f"PA-{at}",
            title=f"PA-{at}",
            cost_impact=Decimal(amount),
            approved_at=approved,
            metadata=json.dumps(metadata),
        )
        for at, (amount, approved, metadata) in enumerate(
            (
                ("100.00", "2026-01-15T10:00:00+00:00", {}),
                ("-40.00", "2026-02-10", {}),
                ("7.77", "2026-05-01", {}),
                ("5.00", None, {}),
                ("900.00", "2026-02-11", {}),
                ("0", "2026-02-11", {}),
            )
        )
    ]
    varied = [
        await world.fill(
            "oe_variations_order",
            project_id=apart,
            code=f"PV-{at}",
            final_cost_impact=Decimal(amount),
            implementation_completed_at=approved,
        )
        for at, (amount, approved) in enumerate((("20.00", "2026-02-12"), ("30.00", "2026-02-13")))
    ]
    await world.db.execute(
        "UPDATE oe_changeorders_order SET metadata = $2 WHERE id = $1",
        orders[1],
        json.dumps({"variation_order_id": varied[1]}),
    )
    changed = {
        "change_order_total": "72.77",
        "variation_total": "20",
        "change_order_ids": orders,
        "variation_ids": varied,
        "skipped_currency_mismatch": [{"change_order_id": orders[4]}, "odd"],
    }
    for name, kind, party, party_id, more in (
        ("engine", "lump_sum", "client", COMPANY, {"metadata": json.dumps(changed), "signed_at": "2026-01-02T08:00"}),
        ("mixed", "gmp", "subcontractor", TRADE, {"original_contract_value": Decimal("880.00")}),
        ("yen", "tm", "client", None, {"currency": "JPY", "terms": '{"change_orders_net": 15}'}),
    ):
        ids[f"pac_{name}"] = await world.fill(
            "oe_contracts_contract",
            project_id=shared,
            code="" if name == "yen" else f"PA-{name}",
            title=f"Application {name}",
            contract_type=kind,
            counterparty_type=party,
            counterparty_id=party_id,
            total_value=Decimal("1000.00"),
            retention_percent=Decimal("7.5"),
            retention_release_event="substantial_completion",
            status="active",
            **{"currency": "USD", **more},
        )
    signed = {"aia_certification": {"architect_certified_by": "A. Rchitect", "certified_amount": "333.30"}}
    noted = {"certified_by": world.people["ben"], "certified_at": "2026-02-03T04:05:06+00:00"}
    frozen = ("completed_stored_to_date", "retention_held_to_date")
    # name, contract, status, month, gross, held back, completed and held to date, more
    for at, (name, of_contract, status, month, gross, retention, to_date, more) in enumerate(
        (
            ("one", "engine", "certified", 1, "400.00", "30.00", ("405.00", "30.38"), {"metadata": {**noted}}),
            ("two", "engine", "paid", 2, "200.01", "15.00", ("605.01", "35.25"), {"metadata": {**noted, **signed}}),
            ("three", "engine", "draft", 3, "100.10", "7.51", (None, None), {"metadata": signed}),
            ("bare", "mixed", "certified", 1, "300.00", "22.50", (None, None), {"gross_basis": "cost"}),
            ("over", "mixed", "certified", 2, "250.00", "18.75", (None, None), {}),
            ("last", "mixed", "submitted", 3, "100.00", "7.50", ("350.00", "20.00"), {}),
            ("flat", "mixed", "draft", 4, "10.00", "0.75", (None, None), {}),
            ("hours", "yen", "certified", 1, "100.50", "7.54", (None, None), {"gross_basis": "cost"}),
            ("more", "yen", "draft", 2, "50.50", "3.79", (None, None), {"gross_basis": "cost"}),
            ("lines", "yen", "draft", 3, "60.40", "4.53", (None, "9.00"), {}),
        )
    ):
        held = {column: Decimal(value) if value else None for column, value in zip(frozen, to_date, strict=True)}
        ids[f"hk_pa_{name}"] = await world.fill(
            "oe_contracts_progress_claim",
            contract_id=ids[f"pac_{of_contract}"],
            claim_number=f"PA-{at}",
            status=status,
            gross_amount=Decimal(gross),
            retention_amount=Decimal(retention),
            net_due=Decimal(gross) - Decimal(retention),
            submitted_net_due=Decimal(gross) if status == "paid" else None,
            period_from=date(2026, month, 1) if name == "two" else None,
            period_to=date(2026, month, 28),
            currency="",
            **{**more, "metadata": json.dumps(more.get("metadata", {}))},
            **held,
            **when(at),
        )
    for name, amount, status in (("two", "10.13", "billed"), ("last", "12.34", "billed"), ("last", "50.00", "draft")):
        await world.fill(
            "oe_contracts_retention_release",
            contract_id=ids["pac_engine" if name == "two" else "pac_mixed"],
            progress_claim_id=ids[f"hk_pa_{name}"],
            event="partial",
            status=status,
            amount=Decimal(amount),
            document_ids="[]",
        )
    first, second, third, credit = await scheduled(
        world,
        ids["pac_engine"],
        ("", "1", "600.005", "600.005"),
        ("B", "1", "300", "300.005"),
        ("C", "1", "192.77", "192.77"),
        ("D", "1", "-0.005", "-0.005"),
    )
    kept = {"retention_to_date": Decimal("30.004"), "retention_stored_to_date": Decimal("0.376")}
    await billed(world, "pa_one", first, "0", "400.00", "0", materials_stored_value=Decimal("5.00"), **kept)
    await billed(world, "pa_two", second, "0", "150.005", "0", retention_to_date=Decimal("11.255"))
    await billed(world, "pa_two", credit, "0", "50.005", "0", retention_to_date=Decimal("3.75"))
    await billed(world, "pa_three", first, "0", "60.05", "0", prior_completed_value=Decimal("400.00"))
    await billed(world, "pa_three", third, "0", "40.05", "0", materials_stored_value=Decimal("8.885"))
    wide, narrow = await scheduled(world, ids["pac_mixed"], ("1", "1", "500", "500.00"), ("2", "1", "500", "500.00"))
    await billed(world, "pa_over", wide, "0", "200.00", "0")
    await billed(world, "pa_last", wide, "0", "60.00", "0", prior_completed_value=Decimal("200.00"))
    await billed(world, "pa_last", narrow, "0", "40.00", "0", retention_to_date=Decimal("3.00"))
    await billed(world, "pa_flat", narrow, "0", "10.00", "0", prior_completed_value=Decimal("40.00"))
    (only,) = await scheduled(world, ids["pac_yen"], ("", "1", "1000", "1000.5"))
    await billed(world, "pa_lines", only, "0", "60.40", "0", materials_stored_value=Decimal("2.50"))
    for role, name, kind, linked, main in (
        ("employer", "  Main Owner ", "external", None, False),
        ("employer", " ", "external", None, True),
        ("architect", "", "contact", PERSON, True),
        ("contractor", "", "user", world.people["ben"], False),
    ):
        await world.fill(
            "oe_contracts_party",
            contract_id=ids["pac_mixed" if role == "contractor" else "pac_engine"],
            party_role=role,
            party_type=kind,
            party_id=linked,
            display_name=name,
            is_primary=main,
        )


async def retained(world: World) -> None:
    """Contracts with a ladder of retention of their own, and a log of releases from before there were records."""
    ladder = [{"from_percent_complete": "50", "rate": 5.0}, {"from_percent_complete": 0, "rate": "10.00"}]
    stated = {"statute_reference": "§ 17 VOB/B", "effective_date": "2026-01-01", "source": "pack"}
    capped = {"payment_terms": {"retention_cap_percent": "5.0"}}
    log = [{"event": "handover", "amount_released": "12.50"}, {"amount_released": 3}, {"amount_released": None}, "odd"]
    invoiced = {"einvoice": {"vat_rate": 19.0}}
    for name, terms, metadata, rules in (
        ("steps", capped, {**invoiced, "retention_releases": log}, [{"tiers": ladder}, {"tiers": []}]),
        ("stated", capped, {"retention_basis": "gross", **invoiced}, [{"tiers": [{"rate": 3}], **stated, "cap": {}}]),
        (
            "capped",
            {},
            {"retention_basis": "net", **invoiced},
            [{"tiers": ladder, "cap": {"percent_of_contract_sum": 4}}],
        ),
        ("stored", capped, invoiced, [{"tiers": ladder, "tier_mode": "recompute", "stored_materials_rate": "2.50"}]),
        ("flat", capped, {"einvoice": {"vat_rate": "much"}}, []),
        ("high", {"payment_terms": {"retention_cap_percent": 101}}, {"einvoice": {"vat_rate": ""}}, [{"percent": 5}]),
        ("broken", {}, {}, [{"tiers": [{"from_percent_complete": 5, "rate": 5}]}]),
    ):
        made = world.objects[f"rtc_{name}"] = await world.fill(
            "oe_contracts_contract",
            project_id=world.projects["shared"],
            code=f"RT-{name}",
            title=f"Retention {name}",
            contract_type="lump_sum",
            counterparty_type="client",
            total_value=Decimal("1000.00"),
            currency="EUR",
            retention_percent=Decimal("0") if name == "high" else Decimal("7.5"),
            retention_release_event="substantial_completion",
            status="active",
            terms=json.dumps(terms),
            metadata=json.dumps(metadata),
        )
        for at, rule in enumerate(rules):
            await world.fill(
                "oe_contracts_retention_schedule",
                contract_id=made,
                accrual_rule=json.dumps(rule),
                release_rule="{}",
                **when(at),
            )
    # contract, number, status, held back, end of the period
    for at, (name, number, status, held, ends) in enumerate(
        (
            ("steps", "RT-2", "approved", "70.00", date(2026, 3, 31)),
            ("steps", "RT-1", "submitted", "30.00", date(2026, 2, 28)),
            ("steps", "RT-0", "rejected", "9.00", date(2026, 1, 31)),
            ("stored", "RT-3", "draft", "5.00", None),
            ("stated", "RT-4", "paid", "5.00", None),
        )
    ):
        made = await world.fill(
            "oe_contracts_progress_claim",
            contract_id=world.objects[f"rtc_{name}"],
            claim_number=number,
            status=status,
            gross_amount=Decimal("100.00"),
            retention_amount=Decimal(held),
            period_to=ends,
            currency="EUR",
            metadata="{}",
            **when(at),
        )
        for event, state, amount in (
            ("handover", "billed", "4.00"),
            ("final_account", "proposed", "1.25"),
            ("rate_step_down", "void", "2.00"),
        ):
            await world.fill(
                "oe_contracts_retention_release",
                contract_id=world.objects[f"rtc_{name}"],
                progress_claim_id=made if state == "billed" else None,
                event=event,
                status=state,
                amount=Decimal(amount),
                document_ids='["a"]',
            )


_RETENTION = f"{ROOT}/contracts/{{contract_id}}/retention"
_HELD = ("steps", "stated", "capped", "stored", "flat", "high")


def held_back(name: str, tail: str = "") -> str:
    return _RETENTION.replace("{contract_id}", "{" + name + "}") + tail


_APPLIED = ("one", "two", "three", "bare", "over", "last", "flat", "hours", "more", "lines")
_COMPANY_OF = "d0417ac7-0000-4000-8000-000000000001"


def application(name: str, path: str = _APPLICATION) -> str:
    return path.replace("{claim_id}", "{hk_" + name + "}")


def placed(country: str | None, region: str, currency: str = "USD"):  # noqa: ANN201
    """The country and the region of the project, and the currency of the contract."""

    async def move(world: World) -> None:
        await stands(country, '{"line1": " Main St 1", "city": "Town"}')(world)
        region_of = "SELECT region FROM oe_projects_project WHERE id = $1"
        _STOOD.setdefault("region", await world.db.fetchval(region_of, world.projects["shared"]))
        await world.db.execute(
            "UPDATE oe_projects_project SET region = $2 WHERE id = $1", world.projects["shared"], region
        )
        await world.db.execute(
            "UPDATE oe_contracts_contract SET currency = $2 WHERE id = $1", world.objects["pac_engine"], currency
        )

    return move


async def replaced(world: World) -> None:
    await moved_back(world)
    await world.db.execute(
        "UPDATE oe_projects_project SET region = $2 WHERE id = $1", world.projects["shared"], _STOOD["region"]
    )


async def incorporated(world: World) -> None:
    await world.fill(
        "oe_legal_entities_entity",
        id=_COMPANY_OF,
        code="PA",
        name="Short",
        legal_name="Long Name GmbH",
        country_code="DE",
        functional_currency="EUR",
    )
    await of_company(world, _COMPANY_OF)


async def of_company(world: World, company: str) -> None:
    await world.db.execute(
        "UPDATE oe_contracts_contract SET metadata = $2 WHERE id = $1",
        world.objects["pac_yen"],
        json.dumps({"legal_entity_id": company}),
    )


async def dissolved(world: World) -> None:
    await world.db.execute("DELETE FROM oe_legal_entities_entity WHERE id = $1", _COMPANY_OF)


CASES += [
    *(Case(f"application of {name}", application(name)) for name in (*_SHOWN, "plain")),
    *(Case(f"application of {name}", application(f"pa_{name}")) for name in _APPLIED),
    Case("application, German", application("sent"), headers=GERMAN),
    Case("application outside of the schedule, German", application("pa_last"), headers=GERMAN),
    Case("application of nothing", _APPLICATION.replace("{claim_id}", UNKNOWN), expect=404, by="python"),
    Case("application for a stranger", _APPLICATION.replace("{claim_id}", FOREIGN_CLAIM), expect=404, who="stranger"),
    *(
        Case(
            f"application in {country or 'no country'}, {region or 'no region'}, {currency}",
            application("pa_three"),
            before=placed(country, region, currency),
        )
        for country, region, currency in (
            ("DE", "US", "USD"),
            ("DE", "DACH", "CHF"),
            ("DE", "", "EUR"),
            ("DE", "DE_BERLIN", "USD"),
            ("", "UK-London", "GBP"),
            (None, "Middle East", "USD"),
            ("us", "DACH", "USD"),
        )
    ),
    Case("form in the States", application("pa_three", _FORM)),
    Case("form in the States, German", application("pa_last", _FORM), headers=GERMAN),
    Case("form for a stranger", _FORM.replace("{claim_id}", FOREIGN_CLAIM), expect=404, who="stranger"),
    Case("no such form", application("pa_three", _FORM) + "s", expect=404, by="python"),
    Case("form in Germany", application("pa_three", _FORM), expect=404, by="python", before=placed("DE", "")),
    Case("application of a legal entity", application("pa_more"), before=incorporated),
    Case("application of a legal entity that is gone", application("pa_more"), before=dissolved),
    Case("application as the project stands", application("pa_three"), before=replaced),
]
BASE |= {
    f"GET {_APPLICATION}": application("pa_last"),
    f"GET {ROOT}/progress-claims/{{claim_id}}/{{form_slug}}": application("pa_last"),
}
CASES += [
    *(
        # A VAT rate that is no number is read by Python, and only Germany asks for it.
        Case(
            f"retention of {name}{tail}{where}",
            held_back(f"rtc_{name}", tail),
            before=before,
            by="python" if (name, tail, bool(where)) == ("flat", "", True) else "rust",
        )
        for where, before in (("", None), (" in Germany", stands("DE", "{}")))
        for tail in ("", "/policy")
        for name in _HELD
    ),
    *(
        Case(f"retention of {name}{tail}", held_back(name, tail), before=stands(None, "{}"))
        for tail in ("", "/policy")
        for name in ("pac_engine", "pac_mixed", "pac_yen", "hkc_plain", "hkc_past")
    ),
    Case("a ladder from nowhere", held_back("rtc_broken", "/policy"), expect=422, by="python"),
    Case("the ledger beside a ladder from nowhere", held_back("rtc_broken"), before=moved_back),
    *(
        Case(f"retention{tail}: {name}", _RETENTION.replace("{contract_id}", contract_id) + tail, **how)
        for tail in ("", "/policy")
        for name, contract_id, how in (
            ("of nothing", UNKNOWN, {"expect": 404, "by": "python"}),
            ("for a stranger", "{rtc_steps}", {"expect": 404, "who": "stranger"}),
        )
    ),
]
BASE |= {f"GET {_RETENTION}{tail}": held_back("rtc_steps", tail) for tail in ("", "/policy")}

_POLICY = f"{_RETENTION}/policy"
_RULED = {"UPDATE oe_contracts_retention_schedule": 1}
_STEPS = [{"from_percent_complete": 50.0, "rate": "2.50"}, {"from_percent_complete": 0, "rate": 5, "note": "x"}]
_ALL_OF_IT = {
    "tiers": _STEPS,
    "tier_mode": "recompute",
    "stored_materials_rate": "1.0",
    "cap_percent_of_contract_sum": 4,
    "statute_reference": "§ 17 ü",
    "effective_date": "2026-04-01",
    "notes": " agreed ",
}


def ruled(name: str, contract: str, body: Any, leaves: dict[str, int] | None = None, **how: Any) -> Case:
    path = held_back(f"rtc_{contract}", "/policy")
    return paper(f"retention policy: {name}", "PUT", path, body, _RULED if leaves is None else leaves, **how)


CASES += [
    ruled("everything", "capped", _ALL_OF_IT, again=200),
    ruled("everything taken back", "capped", {**dict.fromkeys(_ALL_OF_IT), "tiers": []}),
    ruled("one field", "capped", {"cap_percent_of_contract_sum": None}),
    ruled("the mode alone", "stored", {"tier_mode": "prospective", "stored_materials_rate": None}),
    ruled("nothing sent", "stored", {}),
    ruled("the first ladder", "flat", _ALL_OF_IT, {"INSERT oe_contracts_retention_schedule": 1}),
    ruled("a first one without a ladder", "flat", {"notes": None}, {"INSERT oe_contracts_retention_schedule": 1}),
    ruled("a schedule that had no ladder", "high", {"tiers": _STEPS}),
    ruled("a ladder from nowhere set right", "broken", {"tiers": _STEPS}),
    ruled("the words of a locked one", "steps", {"statute_reference": None, "notes": "later"}),
    ruled("by a viewer", "capped", {}, {}, expect=403, who="viewer"),
    ruled("by a stranger", "capped", {}, {}, expect=404, who="stranger"),
    *(
        case
        for name, contract, expect, body in (
            ("the ladder of a locked one", "steps", 409, {"tiers": _STEPS}),
            ("a day on a locked one", "stated", 409, {"effective_date": None}),
            ("starts late", "capped", 422, {"tiers": _STEPS[:1]}),
            ("a step twice", "capped", 422, {"tiers": [_STEPS[1], _STEPS[1]]}),
            ("a rate above all", "capped", 422, {"tiers": [{"from_percent_complete": 0, "rate": 101}]}),
            ("another mode", "capped", 422, {"tier_mode": "stepped"}),
            ("words of a broken one", "broken", 422, {"notes": "x"}),
        )
        for case in refused(f"retention policy: {name}", "PUT", held_back(f"rtc_{contract}", "/policy"), expect, body)
    ),
    *refused("retention policy: of nothing", "PUT", _POLICY.replace("{contract_id}", UNKNOWN), 404, {}),
]
BASE |= {f"PUT {_POLICY}": held_back("rtc_capped", "/policy")}
BODY |= {f"PUT {_POLICY}": {"notes": "agreed"}}


# ── One settlement of a price adjustment ─────────────────────────────────

_SETTLE = f"{ROOT}/price-adjustment/compute/"
_PRICES = ID.format(80)


async def priced(world: World) -> None:
    """A series with an index in January and one in April."""
    await world.fill("oe_price_index_series", id=_PRICES, name="Steel", created_at=START, updated_at=START)
    for month, factor in (("2026-01", "104.300000"), ("2026-04", "110.25")):
        await world.fill("oe_price_index_point", series_id=_PRICES, period=month, factor=Decimal(factor))


def settling(regime: str, *rows: tuple[Any, ...], amount: Any = "1000000.50", **more: Any) -> dict[str, Any]:
    names = ("item", "coefficient", "base_index", "current_index", "index_series_id")
    return {
        "regime": regime,
        "value_subject": amount,
        "coefficients": [dict(zip(names, r, strict=False)) for r in rows],
    } | more


def settled(name: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    return Case(f"settlement: {name}", _SETTLE, method="POST", body=body, expect=expect, **{"leaves": {}, **how})


_LAW, _FREE, _ROUNDED, _PART = (
    "eg_law182_art97",
    "contract_indexation",
    "fr_ccag_travaux_2021_art_10_5",
    "za_cpap_haylett",
)
_SPAN = {"base_period": "2026-01", "current_period": "2026-04"}
_LABOUR = ("labour", 0.25, "1.50", "1.50")
CASES += [
    settled("up and down", settling(_LAW, (" steel ", "0.30", 100, 130.5), ("Zement", 0.4, "3", "2"))),
    settled("nothing moved", settling(_FREE, _LABOUR, ("rest", "0", "7", "9"))),
    settled("a deduction", settling(_FREE, ("steel", "1.00", "7", "6.999"), amount=-12.345)),
    settled("rounded up", settling(_ROUNDED, ("steel", "0.85", "110.2", "113.7"), amount="2000")),
    settled("rounded up below nothing", settling(_ROUNDED, ("steel", "0.85", "110.2", "100"), amount="2000")),
    settled("a part that stands still", settling(_PART, _LABOUR, ("steel", "0.75", "7", "6.999"), amount="777.77")),
    settled("a part of its own", settling(_PART, ("s", 1, 3, 4), amount="0.10", non_adjustable_portion="0.333")),
    settled("from a series", settling(_LAW, ("steel", "0.5", None, None, _PRICES), **_SPAN)),
    settled("one index from a series", settling(_LAW, ("steel", "0.5", "99.9", None, _PRICES), **_SPAN)),
    settled("with very long figures", settling(_FREE, ("s", "0.1234567891", "1.23456789", "9.87654321"))),
    settled("by a viewer", settling(_LAW, _LABOUR), who="viewer"),
    *(
        settled(name, body, 422, by="python")
        for name, body in (
            ("no such regime", settling("none", _LABOUR)),
            ("weights of one", settling(_LAW, ("steel", 1, 1, 2))),
            ("no weight", settling(_LAW, ("steel", 0, 1, 2))),
            ("weights below one", settling(_PART, _LABOUR)),
            ("an item twice", settling(_FREE, _LABOUR, ("LABOUR", "0.1", 1, 2))),
            ("a base of nothing", settling(_FREE, ("steel", "0.5", 0, 2))),
            ("no index", settling(_FREE, ("steel", "0.5"))),
            ("a series without periods", settling(_FREE, ("steel", "0.5", None, None, _PRICES))),
            (
                "a month without an index",
                settling(_FREE, ("s", "0.5", None, None, _PRICES), **_SPAN | {"base_period": "2025-01"}),
            ),
            ("a whole part", settling(_PART, ("s", 1, 1, 2), non_adjustable_portion=1)),
            ("a month of another shape", settling(_FREE, _LABOUR, base_period="2026-1")),
            ("no items", settling(_FREE)),
        )
    ),
]
BODY |= {f"POST {_SETTLE}": settling(_LAW, _LABOUR)}

# ── Claim lines written by hand, and the retention worked out after them ──

LINED = "c0417ac9-0000-4000-8000-0000000000{:02}"
LN_ON, LN_LADDER, LN_FLAT = (LINED.format(i) for i in range(3))
LN_1, LN_2, LN_3, LN_4, LN_5 = (LINED.format(i) for i in range(3, 8))
LN_SENT, LN_DRAFT, LN_STEPPED, LN_OUTSIDE, LN_HOURS = (LINED.format(i) for i in range(8, 13))
LN_NOTED, LN_PLAIN = LINED.format(13), LINED.format(14)


async def lined(world: World) -> None:
    """A certified claim and a draft after it, a ladder of two rates and a contract billed by the hour."""
    ten = {"retention_percent": Decimal("10")}
    await contract(world, LN_ON, "shared", "LN-1", 130, total_value=Decimal("100000"), **ten)
    await contract(world, LN_LADDER, "shared", "LN-2", 131, total_value=Decimal("10000"), **ten)
    capped = '{"payment_terms": {"retention_cap_percent": "3"}}'
    await contract(
        world, LN_FLAT, "shared", "LN-3", 132, contract_type="tm", total_value=Decimal("10000"), terms=capped, **ten
    )
    for at, (id, within, total) in enumerate(
        (
            (LN_1, LN_ON, "60000"),
            (LN_2, LN_ON, "30000"),
            (LN_3, LN_ON, "10000"),
            (LN_4, LN_LADDER, "10000"),
            (LN_5, LN_FLAT, "10000"),
        )
    ):
        await world.add(
            "oe_contracts_contract_line",
            id=id,
            contract_id=within,
            code=f"LN.{at}",
            description="Mauerwerk",
            line_type="work",
            unit="m3",
            quantity=Decimal("100"),
            unit_rate=Decimal(total) / 100,
            total_value=Decimal(total),
            order_index=at,
            **when(at),
        )
    rule = '{"tiers": [{"from_percent_complete": 0, "rate": 10}, {"from_percent_complete": 50, "rate": 5}]}'
    await world.add("oe_contracts_retention_schedule", contract_id=LN_LADDER, accrual_rule=rule, release_rule="{}")
    nothing = dict.fromkeys(("gross_amount", "retention_amount", "prior_claims_total", "net_due"), Decimal("0"))
    sent = {
        "gross_amount": Decimal("7000"),
        "retention_amount": Decimal("700"),
        "net_due": Decimal("6300"),
        "completed_stored_to_date": Decimal("7000"),
        "retention_held_to_date": Decimal("700"),
    }
    noted = json.dumps(
        {
            "line_sources": {LN_1: {"percent": "5", "sources": []}},
            "percent_regressed": [{"contract_line_id": LN_1, "from": "9", "to": "5"}],
        }
    )
    claims_of = (
        (LN_SENT, LN_ON, "LN-A", "certified", 1, {**sent}),
        (LN_DRAFT, LN_ON, "LN-B", "draft", 2, {"metadata": noted}),
        (LN_STEPPED, LN_LADDER, "LN-C", "draft", 2, {}),
        (
            LN_OUTSIDE,
            LN_LADDER,
            "LN-D",
            "draft",
            3,
            {"gross_amount": Decimal("1000"), "metadata": '{"outside_sov_retention_version": 1}'},
        ),
        (LN_HOURS, LN_FLAT, "LN-E", "draft", 2, {}),
    )
    for id, within, number, status, month, more in claims_of:
        await world.add(
            "oe_contracts_progress_claim",
            id=id,
            contract_id=within,
            claim_number=number,
            status=status,
            currency="EUR",
            period_to=date(2026, month, 28),
            **{**nothing, "metadata": "{}", **more},
            **when(month),
        )
    for id, claim, line, value, to_date in (
        (None, LN_SENT, LN_1, "6000", "6000"),
        (None, LN_SENT, LN_3, "1000", "1000"),
        (LN_NOTED, LN_DRAFT, LN_1, "1000", "7000"),
        (LN_PLAIN, LN_DRAFT, LN_2, "500", "500"),
        (None, LN_STEPPED, LN_4, "6000", "6000"),
        (None, LN_HOURS, LN_5, "4000", "4000"),
    ):
        await world.add(
            "oe_contracts_progress_claim_line",
            **({"id": id} if id else {}),
            progress_claim_id=claim,
            contract_line_id=line,
            period_completed_qty=Decimal("1"),
            period_completed_value=Decimal(value),
            period_completed_pct=Decimal("0"),
            cumulative_completed_value=Decimal(to_date),
        )


_BY_HAND = f"{ROOT}/progress-claim-lines/"


def _recalculation(claim: str) -> str:
    return f"{_C}/{claim}/retention/recalculate"


def _rolled(lines: int, claim: int = 1, **first: int) -> dict[str, int]:
    """What a write by hand leaves: the line, the retention on the claim's lines and the claim."""
    left = {f"{kind} oe_contracts_progress_claim_line": count for kind, count in first.items()}
    if lines:
        left["UPDATE oe_contracts_progress_claim_line"] = left.get("UPDATE oe_contracts_progress_claim_line", 0) + lines
    return {**left, "UPDATE oe_contracts_progress_claim": claim}


def by_hand(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", _rolled(3, INSERT=1) if expect == 201 else {})
    return Case(f"claim line: {name}", _BY_HAND, method="POST", body=body, expect=expect, **how)


def retyped(name: str, line: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", _rolled(3) if expect == 200 else {})
    return Case(f"claim line changed: {name}", _BY_HAND + line, method="PATCH", body=body, expect=expect, **how)


def struck(name: str, line: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", _rolled(1, DELETE=1) if expect == 204 else {})
    how.setdefault("who", "manager")
    return Case(f"claim line deleted: {name}", _BY_HAND + line, method="DELETE", expect=expect, **how)


def rework(name: str, claim: str, lines: int, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", _rolled(lines) if expect == 200 else {})
    return Case(f"retention again: {name}", _recalculation(claim), method="POST", expect=expect, **how)


_HAND_LINE = {"progress_claim_id": LN_DRAFT, "contract_line_id": LN_3}

CASES += [
    by_hand(
        "a value",
        {**_HAND_LINE, "period_completed_value": "250.5", "period_completed_qty": "2.5"},
        check=shows(period_completed_value="250.5000", prior_completed_value="1000.0000", retention_rate="10.0000"),
    ),
    by_hand(
        "a percent alone",
        {**_HAND_LINE, "period_completed_pct": "30"},
        check=shows(period_completed_value="2000.0000", cumulative_completed_value="3000.0000"),
    ),
    by_hand(
        "a percent that went backwards",
        {**_HAND_LINE, "period_completed_pct": "5"},
        check=shows(period_completed_value="0.0000"),
    ),
    by_hand(
        "stored materials and quantities of zero",
        {**_HAND_LINE, "materials_stored_value": "99.99", "assessed_qty": 0},
        check=shows(materials_stored_value="99.9900", assessed_recorded=True, certified_recorded=False),
    ),
    by_hand("nothing but the two ids", _HAND_LINE),
    by_hand("a line the claim bills already", {**_HAND_LINE, "contract_line_id": LN_2}, by="python"),
    by_hand("on a certified claim", {**_HAND_LINE, "progress_claim_id": LN_SENT}, 422, by="python"),
    by_hand("of an unknown claim", {**_HAND_LINE, "progress_claim_id": UNKNOWN}, 404, by="python"),
    by_hand("of someone else", _HAND_LINE, 404, who="stranger"),
    by_hand("by a viewer", _HAND_LINE, 403, who="viewer", by="python"),
    by_hand("a percent over a hundred", {**_HAND_LINE, "period_completed_pct": 101}, 422, by="python"),
    by_hand("materials below nothing", {**_HAND_LINE, "materials_stored_value": -1}, 422, by="python"),
    by_hand("without a line", {"progress_claim_id": LN_DRAFT}, 422, by="python"),
    retyped(
        "a value",
        LN_PLAIN,
        {"period_completed_value": "1500", "cumulative_completed_value": "9"},
        check=shows(cumulative_completed_value="1500.0000", retention_to_date="150.0000"),
    ),
    retyped("the percent", LN_PLAIN, {"period_completed_pct": "25"}, check=shows(period_completed_value="7500.0000")),
    retyped("only the quantity", LN_PLAIN, {"period_completed_qty": "7.5"}),
    retyped("with notes on the claim", LN_NOTED, {"period_completed_value": "2000"}, leaves=_rolled(3, claim=3)),
    retyped("nothing sent", LN_PLAIN, {}, leaves={}),
    retyped("nulls only", LN_PLAIN, {"period_completed_value": None}, leaves={}),
    retyped("unknown", UNKNOWN, {"period_completed_value": 1}, 404, by="python"),
    retyped("of someone else", LN_PLAIN, {"period_completed_value": 1}, 404, who="stranger"),
    retyped("by a viewer", LN_PLAIN, {"period_completed_value": 1}, 403, who="viewer", by="python"),
    retyped("a bad value", LN_PLAIN, {"period_completed_value": "x"}, 422, by="python"),
    struck("plain", LN_PLAIN),
    struck("with notes on the claim", LN_NOTED, leaves=_rolled(1, claim=2, DELETE=1)),
    struck("twice", LN_PLAIN, again=404),
    struck("unknown", UNKNOWN, 404, by="python"),
    struck("of someone else", LN_PLAIN, 404, who="stranger"),
    struck("by a viewer", LN_PLAIN, 403, who="viewer", by="python"),
    rework(
        "after a certified claim",
        LN_DRAFT,
        2,
        check=shows(retention_amount="150.0000", prior_claims_total="6300.0000", net_due="1350.0000"),
    ),
    rework("on a ladder", LN_STEPPED, 1, check=shows(retention_amount="550.0000", net_due="5450.0000")),
    rework("money outside the schedule", LN_OUTSIDE, 0, check=shows(retention_amount="100.0000", net_due="900.0000")),
    rework("by the hour, capped", LN_HOURS, 0, check=shows(retention_amount="300.0000", net_due="3700.0000")),
    rework("a certified claim", LN_SENT, 0, 422, by="python"),
    rework("unknown", UNKNOWN, 0, 404, by="python"),
    rework("of someone else", LN_DRAFT, 0, 404, who="stranger"),
    rework("by a viewer", LN_DRAFT, 0, 403, who="viewer", by="python"),
]
BASE |= {
    f"PATCH {_BY_HAND}{{line_id}}": _BY_HAND + LN_PLAIN,
    f"DELETE {_BY_HAND}{{line_id}}": _BY_HAND + LN_PLAIN,
    f"POST {ROOT}/progress-claims/{{claim_id}}/retention/recalculate": _recalculation(LN_DRAFT),
}
BODY |= {
    f"POST {_BY_HAND}": _HAND_LINE,
    f"PATCH {_BY_HAND}{{line_id}}": {"period_completed_value": "600"},
}


# -- a release billed on a claim, and taken off it again ---------------------------------------------------------------

LR_FREE, LR_ON_DRAFT, LR_ON_SENT, LR_PROPOSED = (f"c0417ac9-0000-4000-8000-0000000009{i:02}" for i in range(1, 5))
LB, LB_LINE, LB_SENT, LB_DRAFT = (f"c0417ac9-0000-4000-8000-0000000009{i:02}" for i in range(21, 25))


async def billable(world: World) -> None:
    """Releases of the contract whose claims are worked out: one to bill, two billed, one only proposed."""
    await contract(world, LB, "shared", "LB-1", 135, total_value=Decimal("10000"), retention_percent=Decimal("10"))
    await world.add(
        "oe_contracts_contract_line",
        id=LB_LINE,
        contract_id=LB,
        code="LB.1",
        order_index=0,
        description="Estrich",
        line_type="work",
        unit="m2",
        quantity=Decimal("100"),
        unit_rate=Decimal("100"),
        total_value=Decimal("10000"),
    )
    for claim, number, status, month, value, to_date in (
        (LB_SENT, "LB-A", "certified", 1, "3000", "3000"),
        (LB_DRAFT, "LB-B", "draft", 2, "1000", "4000"),
    ):
        held = Decimal(value) / 10 if status == "certified" else Decimal("0")
        await world.add(
            "oe_contracts_progress_claim",
            id=claim,
            contract_id=LB,
            claim_number=number,
            status=status,
            currency="EUR",
            period_to=date(2026, month, 28),
            gross_amount=Decimal(value) if status == "certified" else Decimal("0"),
            retention_amount=held,
            prior_claims_total=Decimal("0"),
            net_due=Decimal(value) - held if status == "certified" else Decimal("0"),
            metadata="{}",
            **when(month),
        )
        await world.add(
            "oe_contracts_progress_claim_line",
            progress_claim_id=claim,
            contract_line_id=LB_LINE,
            period_completed_qty=Decimal("1"),
            period_completed_value=Decimal(value),
            period_completed_pct=Decimal("0"),
            cumulative_completed_value=Decimal(to_date),
        )
    for id, status, claim in (
        (LR_FREE, "approved", None),
        (LR_ON_DRAFT, "billed", LB_DRAFT),
        (LR_ON_SENT, "billed", LB_SENT),
        (LR_PROPOSED, "proposed", None),
    ):
        await world.add(
            "oe_contracts_retention_release",
            id=id,
            contract_id=LB,
            status=status,
            progress_claim_id=claim,
            event="manual",
            withheld_for_open_items=Decimal("0"),
            amount=Decimal("12.50"),
            document_ids="[]",
            metadata='{"z": "ü", "aa": 1}',
        )


_BILL = f"{ROOT}/retention-releases/{{release_id}}/bill"
BASE |= {f"POST {_BILL}": _BILL.replace("{release_id}", LR_FREE)}
BODY |= {f"POST {_BILL}": {"progress_claim_id": LB_DRAFT}}
_ROLLED = {
    "UPDATE oe_contracts_retention_release": 1,
    "UPDATE oe_contracts_progress_claim": 1,
    "UPDATE oe_contracts_progress_claim_line": 1,
}


def bill(name: str, release: str, claim: str, expect: int = 200, **how: Any) -> Case:
    how = {"who": "manager", "leaves": _ROLLED if expect == 200 else {}, **how}
    path = _BILL.replace("{release_id}", release)
    return Case(name, path, method="POST", body={"progress_claim_id": claim}, expect=expect, **how)


CASES += [
    bill("bill an approved release on a draft", LR_FREE, LB_DRAFT),
    bill("bill it twice", LR_FREE, LB_DRAFT, again=409),
    bill("bill a release only proposed", LR_PROPOSED, LB_DRAFT, 409, by="python"),
    bill("bill on a claim already sent", LR_FREE, LB_SENT, 422, by="python"),
    bill("bill on a claim of another contract", LR_FREE, LN_HOURS, 422, by="python"),
    bill("bill on an unknown claim", LR_FREE, UNKNOWN, 404, by="python"),
    bill("bill an unknown release", UNKNOWN, LB_DRAFT, 404, by="python"),
    bill("bill a release of someone else", LR_FREE, LB_DRAFT, 404, who="stranger"),
    bill("bill by a viewer", LR_FREE, LB_DRAFT, 403, who="viewer"),
    void("void a release billed on a draft", LR_ON_DRAFT, leaves=_ROLLED),
    void("void a release billed on a claim already sent", LR_ON_SENT, 409, by="python"),
]


# -- a release previewed and proposed from the contract's own schedule ---------------------------------------------------

LR_RULED, LR_UNRULED = (f"c0417ac9-0000-4000-8000-0000000009{i:02}" for i in range(11, 13))
LR_PLAIN, LR_NEEDS, LR_DONE, LR_PAPER = (f"c0417ac9-0000-4000-8000-0000000009{i:02}" for i in range(31, 35))


async def release_ruled(world: World) -> None:
    """A running contract whose schedule says what the end of the defects period pays, and one that says nothing."""
    rule = json.dumps(
        {
            "events": [
                {
                    "event": "defects_period_end",
                    "release_percent_of_held": "50",
                    "required_documents": ["final_certificate"],
                    "statute_reference": "FIDIC 14.9",
                }
            ]
        }
    )
    for at, (id, code, release) in enumerate(((LR_RULED, "LR-1", rule), (LR_UNRULED, "LR-2", "{}"))):
        await contract(world, id, "shared", code, 140 + at, status="active", retention_percent=Decimal("10"))
        await world.add("oe_contracts_retention_schedule", contract_id=id, accrual_rule="{}", release_rule=release)
        await world.add(
            "oe_contracts_progress_claim",
            contract_id=id,
            claim_number=f"{code}-A",
            status="certified",
            currency="EUR",
            gross_amount=Decimal("10000"),
            retention_amount=Decimal("1000.33"),
            prior_claims_total=Decimal("0"),
            net_due=Decimal("8999.67"),
        )
    held = {"contract_id": LR_UNRULED, "amount": Decimal("10"), "withheld_for_open_items": Decimal("0")}
    needs = '{"required_documents": ["final_certificate"], "z": "\\u00fc"}'
    for id, event, status, metadata in (
        (LR_PLAIN, "rate_step_down", "proposed", '{"required_documents": []}'),
        (LR_NEEDS, "defects_period_end", "proposed", needs),
        (LR_DONE, "rate_step_down", "approved", "{}"),
    ):
        await world.add(
            "oe_contracts_retention_release",
            id=id,
            event=event,
            status=status,
            document_ids="[]",
            metadata=metadata,
            **held,
            **when(1),
        )
    await world.add(
        "oe_contracts_document", id=LR_PAPER, contract_id=LR_UNRULED, doc_role="final_certificate", title="Abnahme"
    )


_PREVIEW_RELEASE = f"{ROOT}/contracts/{{contract_id}}/retention/releases/preview"
_PROPOSE_RELEASE = f"{ROOT}/contracts/{{contract_id}}/retention/releases"
_END = {"event": "defects_period_end"}
BASE |= {f"POST {path}": path.replace("{contract_id}", LR_RULED) for path in (_PREVIEW_RELEASE, _PROPOSE_RELEASE)}
BODY |= {f"POST {path}": _END for path in (_PREVIEW_RELEASE, _PROPOSE_RELEASE)}


def previewed(name: str, contract_id: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    path = _PREVIEW_RELEASE.replace("{contract_id}", contract_id)
    return Case(f"release preview: {name}", path, method="POST", body=body, expect=expect, leaves={}, **how)


def proposed(name: str, contract_id: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    path = _PROPOSE_RELEASE.replace("{contract_id}", contract_id)
    how = {"who": "manager", "leaves": {"INSERT oe_contracts_retention_release": 1} if expect == 201 else {}, **how}
    return Case(f"release proposed: {name}", path, method="POST", body=body, expect=expect, **how)


CASES += [
    previewed("half at the end of the defects period", LR_RULED, _END, check=shows(amount="500.17", held="1000.33")),
    previewed("with open items stated", LR_RULED, {**_END, "open_items_value": "100.005"}),
    previewed("an agreed figure", LR_RULED, {"event": "rate_step_down", "amount": 5}),
    previewed("more than is held", LR_RULED, {**_END, "amount": "5000"}),
    previewed("an event without a share", LR_RULED, {"event": "security_substituted"}, 422, by="python"),
    previewed("a schedule that states nothing", LR_UNRULED, _END, by="python"),
    previewed("at completion", LR_RULED, {"event": "final_completion", "amount": 5}, by="python"),
    previewed("of an unknown contract", UNKNOWN, _END, 404, by="python"),
    previewed("of someone else", LR_RULED, _END, 404, who="stranger"),
    proposed("at the end of the defects period", LR_RULED, {**_END, "released_on": "2026-09-30", "notes": "fällig"}),
    proposed("an agreed figure", LR_RULED, {"event": "security_substituted", "amount": "100"}),
    proposed("twice", LR_RULED, _END, again=409),
    proposed("on a draft contract", LN_ON, _END, 409, by="python"),
    proposed("of someone else", LR_RULED, _END, 404, who="stranger"),
    proposed("by a viewer", LR_RULED, _END, 403, who="viewer"),
]

_BY_EVENT = f"{ROOT}/contracts/{{contract_id}}/retention/release"
BASE[f"POST {_BY_EVENT}"] = _BY_EVENT.replace("{contract_id}", LR_RULED)
BODY[f"POST {_BY_EVENT}"] = _END


_APPROVE_RELEASE = f"{ROOT}/retention-releases/{{release_id}}/approve"
BASE[f"POST {_APPROVE_RELEASE}"] = _APPROVE_RELEASE.replace("{release_id}", LR_PLAIN)
BODY[f"POST {_APPROVE_RELEASE}"] = {}


def approved(name: str, release: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    how = {"who": "manager", "leaves": {"UPDATE oe_contracts_retention_release": 1} if expect == 200 else {}, **how}
    path = _APPROVE_RELEASE.replace("{release_id}", release)
    return Case(f"release approval: {name}", path, method="POST", body=body, expect=expect, **how)


def by_event(name: str, contract_id: str, body: Any, expect: int = 200, **how: Any) -> Case:
    path = _BY_EVENT.replace("{contract_id}", contract_id)
    how = {"who": "manager", "leaves": {"INSERT oe_contracts_retention_release": 1} if expect == 200 else {}, **how}
    return Case(f"release by event: {name}", path, method="POST", body=body, expect=expect, **how)


CASES += [
    approved("nothing to attach", LR_PLAIN, {}),
    approved("with the document it needs", LR_NEEDS, {"document_ids": [LR_PAPER, LR_PAPER]}),
    approved("without the document it needs", LR_NEEDS, {}, 422, by="python"),
    approved("a document of another contract", LR_PLAIN, {"document_ids": [UNKNOWN]}, 422, by="python"),
    approved("twice", LR_PLAIN, {}, again=409),
    approved("already approved", LR_DONE, {}, 409, by="python"),
    approved("of an unknown release", UNKNOWN, {}, 404, by="python"),
    approved("of someone else", LR_PLAIN, {}, 404, who="stranger"),
    approved("by a viewer", LR_PLAIN, {}, 403, who="viewer"),
]
CASES += [
    by_event("at the end of the defects period", LR_RULED, _END, check=shows(amount_released="500.17")),
    by_event("by an older name", LR_RULED, {"event": "defects_liability_end", "notes": 7}),
    by_event("twice", LR_RULED, _END, again=409),
    by_event("without an event", LR_RULED, {}, 400, by="python"),
    by_event(
        "with a schedule of its own", LR_RULED, {**_END, "custom_schedule": {"defects_period_end": 10}}, by="python"
    ),
    by_event("on a draft contract", LN_ON, _END, 409, by="python"),
    by_event("of someone else", LR_RULED, _END, 404, who="stranger"),
    by_event("by a viewer", LR_RULED, _END, 403, who="viewer"),
]
