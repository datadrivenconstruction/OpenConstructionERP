"""Subcontractors: the generated rows and cases, and what hangs on the agreements of three projects."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from frozen import freeze
from generated.subcontractors import CASES as WRITTEN
from generated.subcontractors import ROWS
from kit import UNKNOWN, Case, Reader, World, as_sent, changed_rules, put

ROOT = "/api/v1/subcontractors/"
AGREEMENTS = ROOT + "agreements/"
PAYMENTS = ROOT + "payment-applications/"
CERTIFICATES, EXPIRING = ROOT + "certificates/", ROOT + "certificates/expiring"
RATINGS, FAVOURITES = ROOT + "ratings/", ROOT + "favourites"
PACKAGES, LEDGER = ROOT + "work-packages/", ROOT + "retention/ledger"
FIRM = ROWS["oe_subcontractors_subcontractor"][0]["id"]
FIRM_WAIVERS = f"{ROOT}subcontractors/{FIRM}/lien-waivers"

TABLES = [
    "oe_subcontractors_firm_location",
    "oe_subcontractors_document_policy",
    "oe_subcontractors_favourite",
    "oe_subcontractors_levy_catalogue",
    "oe_subcontractors_subcontract_levy",
    "oe_subcontractors_subcontract_terms",
    "oe_subcontractors_agreement_document",
    "oe_contracts_certificate_line",
    "oe_tax_withholding_statutory_line",
    "oe_tax_withholding_statutory_calc",
    "oe_subcontractors_change",
    "oe_subcontractors_lien_waiver",
    "oe_subcontractors_retention_ledger",
    "oe_subcontractors_payment_application_line",
    "oe_subcontractors_payment_application",
    "oe_subcontractors_work_package",
    "oe_subcontractors_agreement",
    "oe_subcontractors_rating",
    "oe_subcontractors_certificate",
    "oe_subcontractors_prequalification",
    "oe_subcontractors_subcontractor_contact",
    "oe_subcontractors_subcontractor",
    "oe_finance_invoice",
    "oe_contracts_progress_claim_line",
    "oe_contracts_retention_schedule",
    "oe_guarantees_guarantee",
    "oe_contracts_contract",
    "oe_contacts_contact",
    "oe_contracts_contract_line",
    "oe_contracts_progress_claim",
    "oe_variations_order",
    "oe_changeorders_order",
    "oe_subcontractors_payment_compliance_override",
]
QUERY = {
    CERTIFICATES: f"?subcontractor_id={FIRM}",
    RATINGS: f"?subcontractor_id={FIRM}",
    AGREEMENTS: f"?subcontractor_id={FIRM}",
    PACKAGES: "?agreement_id={ag_shared}",
    PAYMENTS: "?agreement_id={ag_shared}",
    LEDGER: "?agreement_id={ag_shared}",
}

POLICY = ROOT + "document-policy"


def policy(required: object, enforcement: str = "block") -> object:
    async def change(world: World) -> None:
        await world.db.execute("DELETE FROM oe_subcontractors_document_policy")
        await world.add(
            "oe_subcontractors_document_policy",
            scope="installation",
            required=json.dumps(required),
            enforcement=enforcement,
        )

    return change


async def no_policy(world: World) -> None:
    await world.db.execute("DELETE FROM oe_subcontractors_document_policy")


def in_country(code: str | None, region: str = "") -> object:
    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_projects_project SET country_code = $2, region = $3 WHERE id = $1",
            world.projects["mine"],
            code,
            region,
        )

    return change


def presets(number: int) -> object:
    return lambda body: len(body["presets"]) == number


def policy_cases() -> list[Case]:
    mine = POLICY + "?project_id={mine}"
    signed = [{"role": "insurance", "signed": True}, {"role": "own_1"}]
    return [
        Case(
            "document policy, the default",
            POLICY,
            check=lambda b: b["is_default"] and b["presets"] == [],
        ),
        Case("document policy, team member", POLICY + "?project_id={shared}"),
        Case(
            "document policy, stranger",
            POLICY + "?project_id={foreign}",
            who="stranger",
            expect=404,
        ),
        Case(
            "document policy, no project id",
            POLICY + "?project_id=x",
            expect=422,
            by="python",
        ),
        Case("document policy, no permission", POLICY, who="nobody", expect=403),
        Case(
            "document presets of a country",
            mine,
            before=in_country("us"),
            check=presets(3),
        ),
        Case(
            "document presets, a country first",
            mine,
            before=in_country("DE", "US"),
            check=presets(0),
        ),
        Case(
            "document presets of a region",
            mine,
            before=in_country(None, "us"),
            check=presets(3),
        ),
        Case("document presets of a market", mine, before=in_country("", "DACH")),
        Case(
            "document policy of the company",
            POLICY,
            before=policy(signed),
            check=lambda b: not b["is_default"] and b["enforcement"] == "block" and not b["required"][1]["signed"],
        ),
        Case(
            "document policy without documents",
            mine,
            before=policy([], ""),
            check=lambda b: b["required"] == [],
        ),
        Case(
            "document policy, null",
            POLICY,
            before=policy(None, "warn"),
            check=lambda b: b["required"] == [],
        ),
        Case(
            "document policy, a name with spaces",
            POLICY,
            before=policy([{"role": " insurance "}]),
            by="python",
        ),
        Case("document policy without documents", mine, before=policy([], ""), check=lambda b: b["required"] == []),
        Case("document policy, null", POLICY, before=policy(None, "warn"), check=lambda b: b["required"] == []),
        Case("document policy, a name with spaces", POLICY, before=policy([{"role": " insurance "}]), by="python"),
        # Last: the writes begin without a policy.
        Case("document policy, the default again", POLICY, before=no_policy, check=lambda b: b["is_default"]),
    ]


async def seed(world: World) -> None:
    await put(world, ROWS)
    await world.add(
        "oe_subcontractors_firm_location",
        subcontractor_id=FIRM,
        lat=Decimal("48.1374300"),
        lon=Decimal("0"),
        source="geocoder",
        precision="street",
        located_at=datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC),
    )
    now = datetime.now(UTC)
    today = now.date()
    at = now.replace(microsecond=0) - timedelta(days=30)
    for i, days in enumerate((-2, 2, 7, 8, 30, 31, 60, 61, 365)):
        world.objects[f"cert_{i}"] = await world.add(
            "oe_subcontractors_certificate",
            subcontractor_id=FIRM,
            cert_type="insurance" if i % 2 else "license",
            status=("valid", "revoked", "expired")[i % 3],
            revoked=i == 4,
            valid_until=today + timedelta(days=days),
            coverage_amount=Decimal("0.00") if i == 0 else Decimal("1234567.89"),
            coverage_currency="EUR",
            metadata=(
                "{}",
                '{"review": {"verified_at": "2026-01-02", "verified_by": "x"}}',
                '{"review": null}',
            )[i % 3],
        )
    await world.add(
        "oe_subcontractors_certificate",
        subcontractor_id=FIRM,
        cert_type="iso",
        status="valid",
        revoked=False,
        valid_until=None,
    )
    for i, period in enumerate(("2026-01", "2026-03", "2026-02")):
        await world.add(
            "oe_subcontractors_rating",
            subcontractor_id=FIRM,
            period=period,
            quality_score=Decimal("0"),
            overall_score=Decimal("87.50"),
            basis='{"ncr_count": 2, "sources": {"ncr": {"direct": 1}}, "note": "ü"}' if i else "{}",
        )
    for i, name in enumerate(("shared", "mine", "foreign", "tr", "preset", "linked")):
        project = {"shared": "shared", "mine": "mine", "foreign": "foreign"}.get(name, "shared")
        extra: dict[str, object] = {}
        if name == "preset":
            extra["metadata"] = '{"hakedis": {"preset": "tr"}}'
        if name == "linked":
            extra["contract_id"] = await world.add(
                "oe_contracts_contract",
                code="C-1",
                title="linked",
                contract_type="lump_sum",
                counterparty_type="subcontractor",
                project_id=world.projects["shared"],
                total_value=Decimal("0"),
                currency="EUR",
                retention_percent=Decimal("5"),
                retention_release_event="handover",
                status="draft",
                terms='{"hakedis": {"lines": [1]}}',
            )
        world.objects[f"ag_{name}"] = await world.add(
            "oe_subcontractors_agreement",
            subcontractor_id=FIRM,
            project_id=world.projects[project],
            title=f"agreement {name}",
            status="active" if i % 2 else "draft",
            total_value=Decimal("0.00") if name == "mine" else Decimal("150000.00"),
            currency="" if name == "mine" else "EUR",
            retention_percent=Decimal("5.00"),
            start_date=date(2026, 1, 1),
            created_at=at + timedelta(minutes=i),
            **extra,
        )
    for name in ("shared", "foreign"):
        agreement = world.objects[f"ag_{name}"]
        packages = [
            await world.add(
                "oe_subcontractors_work_package",
                agreement_id=agreement,
                name=f"package {i} ä",
                status="planned",
                planned_value=Decimal(value),
                completion_percent=Decimal(done),
                created_at=at + timedelta(minutes=i),
            )
            for i, (value, done) in enumerate((("1000.00", "12.50"), ("0", "0"), ("50.00", "100")))
        ]
        applications = []
        for i, (status, net) in enumerate((("submitted", "950.00"), ("paid", "0"), ("foreman_approved", "10.01"))):
            applications.append(
                await world.add(
                    "oe_subcontractors_payment_application",
                    agreement_id=agreement,
                    application_number=f"PA-{i}",
                    status=status,
                    currency="EUR",
                    gross_amount=Decimal("1000.00"),
                    net_amount=Decimal(net),
                    approved_net_amount=None if i else Decimal("0.00"),
                    submitted_at=None if i == 1 else at + timedelta(days=i),
                    period_start=date(2026, i + 1, 1),
                )
            )
        world.objects[f"pa_{name}"] = applications[0]
        world.objects[f"pa_{name}_2"] = applications[2]
        for i, application in enumerate(applications):
            for j, package in enumerate(packages):
                await world.add(
                    "oe_subcontractors_payment_application_line",
                    payment_application_id=application,
                    work_package_id=package,
                    claimed_amount=Decimal("0") if j == 1 else Decimal("400.00"),
                    certified_amount=Decimal("0") if i else Decimal("12.34"),
                    approved_amount=Decimal("75.00") if j == 2 else Decimal("0"),
                    claimed_qty=Decimal("1.2500"),
                )
            await world.add(
                "oe_subcontractors_retention_ledger",
                agreement_id=agreement,
                payment_application_id=application,
                accrued_amount=Decimal("50.00"),
                released_amount=Decimal("0"),
                created_at=at + timedelta(minutes=i),
            )
        for i, (kind, amount) in enumerate(
            (
                ("unconditional_final", "950.00"),
                ("w9", "99999.00"),
                ("conditional_partial", "10.00"),
            )
        ):
            invoice = await world.add(
                "oe_finance_invoice",
                project_id=world.projects[name],
                invoice_direction="payable",
                invoice_number=f"I-{name}-{i}",
                invoice_date="2026-01-01",
                currency_code="EUR",
                amount_subtotal=Decimal("1"),
                tax_amount=Decimal("0"),
                retention_amount=Decimal("0"),
                amount_total=Decimal("1"),
                status="draft",
            )
            world.objects[f"invoice_{name}"] = invoice
            world.objects[f"waiver_{name}_{i}"] = await world.add(
                "oe_subcontractors_lien_waiver",
                subcontractor_id=FIRM,
                payment_application_id=None if i == 1 else applications[0 if i == 0 else 2],
                invoice_id=invoice,
                waiver_type=kind,
                document_url="/files/waiver.pdf",
                amount=Decimal(amount),
                currency="EUR",
                signed_date=date(2026, 2, 1),
                file_size=10,
                # Both projects file waivers of one firm: no two at the same moment, or their order is open.
                created_at=at + timedelta(minutes=i, seconds=name == "foreign"),
            )
        for i, (status, applied, billed) in enumerate(
            (
                ("approved", "100.00", "{}"),
                ("approved", "-5.00", '{"billed_in": "x"}'),
                ("draft", None, "{}"),
            )
        ):
            world.objects[f"sc_{name}_{i}"] = await world.add(
                "oe_subcontractors_change",
                agreement_id=agreement,
                project_id=world.projects[name],
                code=f"SC-{i}",
                title=f"change {i}",
                amount=Decimal("100.00"),
                applied_amount=None if applied is None else Decimal(applied),
                status=status,
                currency="EUR",
                metadata=billed,
                created_at=at + timedelta(minutes=i),
            )
            world.objects[f"doc_{name}"] = await world.add(
                "oe_subcontractors_agreement_document",
                agreement_id=agreement,
                doc_role="insurance",
                title=f"file {i}",
                document_url="/files/x.pdf",
                valid_until=today if i else None,
                created_at=at + timedelta(minutes=i),
            )
    terms = await world.add(
        "oe_subcontractors_subcontract_terms",
        agreement_id=world.objects["ag_shared"],
        retention_cap_percent=Decimal("5.000"),
        payment_discount_percent=None,
        payment_discount_days=14,
    )
    for i in (2, 1):
        await world.add(
            "oe_subcontractors_subcontract_levy",
            terms_id=terms,
            code=f"levy-{i}",
            name=f"Levy {i}",
            rate_percent=Decimal("1.500") if i == 1 else None,
            fixed_amount=None if i == 1 else Decimal("0.00"),
            sort_order=i,
        )
    await world.add(
        "oe_subcontractors_subcontract_terms",
        contract_id=await world.db.fetchval(
            "SELECT contract_id FROM oe_subcontractors_agreement WHERE id = $1",
            world.objects["ag_linked"],
        ),
    )
    for trade in ("roofing", "concrete"):
        await world.add("oe_subcontractors_favourite", subcontractor_id=FIRM, trade=trade)
    # What only the writes ask for.
    for status in ("submitted", "rejected"):
        world.objects[f"sc_{status}"] = await world.fill(
            "oe_subcontractors_change",
            agreement_id=world.objects["ag_preset"],
            project_id=world.projects["shared"],
            code=f"SC-{status}",
            title=status,
            amount=Decimal("100.00"),
            status=status,
            currency="EUR",
        )
    world.objects["wp_free"] = await world.add(
        "oe_subcontractors_work_package",
        agreement_id=world.objects["ag_preset"],
        name="nothing billed",
        status="planned",
        planned_value=Decimal("10.00"),
        completion_percent=Decimal("0"),
    )
    for name in ("shared", "foreign"):
        world.objects[f"wp_{name}"] = await world.db.fetchval(
            "SELECT id FROM oe_subcontractors_work_package WHERE agreement_id = $1 ORDER BY created_at LIMIT 1",
            world.objects[f"ag_{name}"],
        )
    for code, percent in (("vat-a", "5.000"), ("vat-b", "0.000")):
        world.objects[f"levy_{code[-1]}"] = await world.add(
            "oe_subcontractors_levy_catalogue",
            code=code,
            name=code[-1].upper(),
            basis="percent",
            default_percent=Decimal(percent),
            applies_at="each_invoice",
            is_active=True,
            sort_order=1,
            source="company",
        )
    await awards(world, today)
    await money(world, at)
    await twins(world, at)
    await worked(world, at)
    await billing(world, today, at)
    await rolling(world, at)
    await insured(world, today, at)
    await chained(world, today, at)
    await signed(world, at)
    await certified(world, at)


async def worked(world: World, at: datetime) -> None:
    """A firm with subcontracts in the project of lead alone, for the writes that change much."""
    own, far = world.projects["own"], world.projects["foreign"]
    mine = await firm(world, "writes")
    await firm(world, "lone")
    for name, status, project in (
        ("w", "active", own),
        ("closed", "completed", own),
        ("empty", "draft", own),
        ("far", "active", far),
    ):
        world.objects[f"ag_w{name}"] = await world.fill(
            "oe_subcontractors_agreement",
            subcontractor_id=mine,
            project_id=project,
            title=f"writes {name}",
            status=status,
            currency="EUR",
            created_at=at,
        )
    for name, party, project in (("prime", "client", own), ("sub", "subcontractor", own), ("far", "client", far)):
        contract = await world.fill(
            "oe_contracts_contract",
            code=f"W-{name}",
            project_id=project,
            contract_type="lump_sum",
            counterparty_type=party,
        )
        world.objects[f"contract_{name}"] = contract
        world.objects[f"line_{name}"] = await world.fill("oe_contracts_contract_line", contract_id=contract, code="1")
    claim = await world.fill(
        "oe_contracts_progress_claim",
        contract_id=world.objects["contract_prime"],
        claim_number="1",
        status="approved",
    )
    world.objects["claim_w_locked"] = claim
    for name, billed in (("free", None), ("locked", claim)):
        package = await world.fill(
            "oe_subcontractors_work_package", agreement_id=world.objects["ag_ww"], name=name, status="planned"
        )
        application = await world.fill(
            "oe_subcontractors_payment_application",
            agreement_id=world.objects["ag_ww"],
            application_number=name,
            status="draft",
            progress_claim_id=billed,
        )
        world.objects[f"wp_w{name}"] = package
        world.objects[f"pa_w{name}"] = application
        world.objects[f"line_w{name}"] = await world.fill(
            "oe_subcontractors_payment_application_line",
            payment_application_id=application,
            work_package_id=package,
        )
    running = await world.fill(
        "oe_contracts_progress_claim",
        contract_id=world.objects["contract_prime"],
        claim_number="2",
        status="submitted",
    )
    for name, project in (("roll", own), ("rollfar", far)):
        contract = await world.fill(
            "oe_contracts_contract",
            code=f"W-{name}",
            project_id=project,
            contract_type="lump_sum",
            counterparty_type="client",
            currency="EUR",
        )
        world.objects[f"claim_{name}"] = await world.fill(
            "oe_contracts_progress_claim",
            contract_id=contract,
            claim_number="1",
            status="draft",
            currency="EUR",
        )
    for name, prime, currency, state_ in (
        ("plain", None, "EUR", "submitted"),
        ("second", None, "", "draft"),
        ("dollar", None, "USD", "submitted"),
        ("turned", None, "EUR", "rejected"),
        ("prime", world.objects["contract_prime"], "EUR", "submitted"),
    ):
        agreement = await world.fill(
            "oe_subcontractors_agreement",
            subcontractor_id=mine,
            project_id=own,
            title=f"roll {name}",
            status="active",
            currency="EUR",
            prime_contract_id=prime,
            created_at=at,
        )
        world.objects[f"roll_{name}"] = await world.fill(
            "oe_subcontractors_payment_application",
            agreement_id=agreement,
            application_number=f"R-{name}",
            status=state_,
            currency=currency,
        )
    for name, project in (("ww", "own"), ("wfar", "foreign")):
        world.objects[f"taken_{project}"] = await world.fill(
            "oe_subcontractors_payment_application",
            agreement_id=world.objects[f"ag_{name}"],
            application_number="taken",
            status="submitted",
            progress_claim_id=running,
        )
    for status in ("draft", "submitted", "under_review", "approved", "rejected"):
        world.objects[f"prequal_{status}"] = await world.fill(
            "oe_subcontractors_prequalification", subcontractor_id=mine, status=status
        )
    for name, value, days in (("vo", "1000.00", 5), ("zero", "0.00", 0)):
        world.objects[name] = await world.fill(
            "oe_variations_order",
            project_id=own,
            code=name.upper(),
            title=f"{name} title",
            final_cost_impact=Decimal(value),
            final_schedule_days=days,
        )
    world.objects["vo_far"] = await world.fill("oe_variations_order", project_id=far, code="VF")
    world.objects["co"] = await world.fill(
        "oe_changeorders_order", project_id=own, code="CO-1", title="co", cost_impact=Decimal("200.00")
    )
    for i, (name, status, applied, billed) in enumerate(
        (("draft", "draft", None, "{}"), ("ok", "approved", "100.00", "{}"), ("billed", "approved", "1.00", None))
    ):
        world.objects[f"chg_{name}"] = await world.fill(
            "oe_subcontractors_change",
            agreement_id=world.objects["ag_ww"],
            project_id=own,
            code=f"SCO-{i + 1:03d}",
            title=name,
            status=status,
            amount=Decimal("450.00"),
            applied_amount=None if applied is None else Decimal(applied),
            owner_amount=Decimal("500.00"),
            markup_pct=Decimal("10.000"),
            metadata=billed or '{"billed_in": "' + world.objects["pa_wlocked"] + '"}',
        )
    for name, email in (("plain", None), ("mail", "a@b.example")):
        world.objects[f"contact_{name}"] = await world.fill(
            "oe_subcontractors_subcontractor_contact", subcontractor_id=mine, name=name, email=email, primary=False
        )


async def rolling(world: World, at: datetime) -> None:
    """A contract with the owner whose second claim is filled from two subcontracts."""
    project = world.projects["own"]
    contract = await world.fill(
        "oe_contracts_contract",
        code="R-up",
        project_id=project,
        contract_type="lump_sum",
        counterparty_type="client",
        currency="eur",
        total_value=Decimal("2000"),
        retention_percent=Decimal("5"),
        terms="{}",
        metadata="{}",
    )
    world.objects["contract_up"] = contract
    lines: dict[str, Any] = {}
    for number, (name, total, parent) in enumerate(
        (
            ("group", "0", None),
            ("walls", "900", "group"),
            ("roof", "300", None),
            ("own", "500", None),
            ("free", "0", None),
        )
    ):
        lines[name] = await world.fill(
            "oe_contracts_contract_line",
            contract_id=contract,
            code=f"{number}",
            description=f"„{name}“",
            unit="m2" if number else None,
            quantity=Decimal("30"),
            total_value=Decimal(total),
            order_index=9 - number,
            parent_line_id=parent and lines[parent],
        )
    for name, status, ends, held in (
        ("before", "paid", date(2026, 1, 31), "4"),
        ("back", "rejected", date(2026, 1, 31), "50"),
        ("up", "draft", date(2026, 2, 28), "0"),
        ("after", "draft", date(2026, 3, 31), "70"),
    ):
        world.objects[f"claim_{name}"] = await world.fill(
            "oe_contracts_progress_claim",
            contract_id=contract,
            claim_number=name,
            status=status,
            currency="",
            period_to=ends,
            retention_amount=Decimal(held),
            net_due=Decimal("76") if status == "paid" else Decimal("0"),
            created_at=at,
        )
    for name, value in (("own", "120.5"), ("own", "10"), ("roof", "1")):
        await world.fill(
            "oe_contracts_progress_claim_line",
            progress_claim_id=world.objects["claim_up"],
            contract_line_id=lines[name],
            period_completed_qty=Decimal("7"),
            period_completed_value=Decimal(value),
            period_completed_pct=Decimal("24.1"),
            cumulative_completed_value=Decimal(value),
        )
    agreement = await world.fill(
        "oe_subcontractors_agreement",
        subcontractor_id=world.objects["firm_writes"],
        project_id=project,
        title="rolls up",
        status="active",
        currency="EUR",
        created_at=at,
    )
    packages = {
        name: await world.fill(
            "oe_subcontractors_work_package",
            agreement_id=agreement,
            name=name,
            status="planned",
            contract_line_id=lines.get(name),
        )
        for name in ("walls", "roof", "free", "nowhere")
    }
    for number, (claim, status, currency, billed) in enumerate(
        (
            ("before", "paid", "EUR", {"walls": "300.00", "roof": "250.00"}),
            ("before", "rejected", "EUR", {"walls": "77.00"}),
            ("back", "paid", "EUR", {"walls": "88.00"}),
            ("up", "paid", "", {"walls": "100.00", "roof": "400.00", "nowhere": "5.00"}),
            ("up", "submitted", "EUR", {"walls": "33.33", "free": "12.00"}),
            ("up", "paid", "USD", {"walls": "9.00", "roof": "9.00"}),
            ("after", "paid", "EUR", {"walls": "99.00"}),
        )
    ):
        application = await world.fill(
            "oe_subcontractors_payment_application",
            agreement_id=agreement,
            application_number=f"U-{number}",
            status=status,
            currency=currency,
            progress_claim_id=world.objects[f"claim_{claim}"],
        )
        for package, amount in billed.items():
            # The parent line takes no amount, whatever a line of the pay application says.
            await world.fill(
                "oe_subcontractors_payment_application_line",
                payment_application_id=application,
                work_package_id=packages[package],
                approved_amount=Decimal(amount),
                contract_line_id=lines["group"] if package == "free" else None,
            )


async def billing(world: World, today: date, at: datetime) -> None:
    """A subcontract that is billed: 500.00 of 1000.00 approved, and one that waits for its waiver."""
    own = world.projects["own"]
    payer = await firm(world, "bills")
    for cert_type in ("insurance", "license"):
        await paper(world, payer, cert_type, today + timedelta(days=400), issue_date=date(2026, 1, 1))
    for name, holder, waiver in (("bills", payer, False), ("waits", payer, True), ("barred", "", False)):
        world.objects[f"ag_{name}"] = await world.fill(
            "oe_subcontractors_agreement",
            subcontractor_id=holder or world.objects["firm_barred"],
            project_id=own,
            title=f"billing {name}",
            status="active",
            currency="EUR",
            total_value=Decimal("1000.00"),
            retention_percent=Decimal("5.00"),
            requires_lien_waiver=waiver,
            created_at=at,
        )
        world.objects[f"wp_{name}"] = await world.fill(
            "oe_subcontractors_work_package",
            agreement_id=world.objects[f"ag_{name}"],
            name=name,
            status="planned",
            planned_value=Decimal("800.10"),
        )
    world.objects["line_wfar"] = await world.fill(
        "oe_subcontractors_payment_application_line",
        payment_application_id=world.objects["taken_foreign"],
        work_package_id=world.objects["wp_bills"],
    )
    locked = await world.fill(
        "oe_contracts_progress_claim",
        contract_id=world.objects["contract_prime"],
        claim_number="3",
        status="approved",
    )
    for i, (name, status, gross, claim, payable) in enumerate(
        (
            ("done", "finance_approved", "500.00", None, None),
            ("sent", "submitted", "200.00", None, None),
            ("locked", "submitted", "10.00", locked, None),
            ("over", "rejected", "10.00", None, None),
            ("paid", "paid", "0.00", None, None),
            ("owed", "foreman_approved", "10.00", None, UNKNOWN),
        )
    ):
        world.objects[f"bill_{name}"] = await world.fill(
            "oe_subcontractors_payment_application",
            agreement_id=world.objects["ag_bills"],
            application_number=f"B-{i}",
            status=status,
            gross_amount=Decimal(gross),
            currency="EUR",
            submitted_at=at + timedelta(hours=i),
            progress_claim_id=claim,
            metadata=json.dumps({"payable_invoice_id": payable} if payable else {}),
        )
    await payables(world, payer, at)
    for name, application in (("sent", "bill_sent"), ("done", "bill_done")):
        world.objects[f"measured_{name}"] = await world.fill(
            "oe_subcontractors_payment_application_line",
            payment_application_id=world.objects[application],
            work_package_id=world.objects["wp_bills"],
            claimed_qty=Decimal("10"),
            assessed_qty=Decimal("8"),
            certified_qty=Decimal("0"),
        )
    for agreement, application in (("bills", "bill_sent"), ("waits", None)):
        await world.add(
            "oe_subcontractors_retention_ledger",
            agreement_id=world.objects[f"ag_{agreement}"],
            payment_application_id=application and world.objects[application],
            accrued_amount=Decimal("10.00"),
            released_amount=Decimal("0"),
        )
    for period, basis in (
        ("2026-01", '{"ncr_count": 2, "hse_incidents": 1, "cost_variance_percent": "-4.5", "note": "ü"}'),
        ("2026-02", '{"ncr_count": "3"}'),
    ):
        await world.fill("oe_subcontractors_rating", subcontractor_id=payer, period=period, basis=basis)


async def payables(world: World, payer: str, at: datetime) -> None:
    """Pay applications that wait for finance, and some whose payable is on file, each for its own cases."""
    own = world.projects["own"]
    agreement = await world.fill(
        "oe_subcontractors_agreement",
        subcontractor_id=payer,
        project_id=own,
        title="payables",
        status="active",
        currency="EUR",
        total_value=Decimal("9000.00"),
        retention_percent=Decimal("5.00"),
        created_at=at,
    )
    package = await world.fill(
        "oe_subcontractors_work_package", agreement_id=agreement, name="payables", status="planned"
    )
    for i, (name, status, currency, payable, paid) in enumerate(
        (
            ("ready", "foreman_approved", "EUR", None, None),
            ("franc", "foreman_approved", "CHF", None, None),
            ("unsigned", "foreman_approved", "EUR", None, None),
            ("drafted", "submitted", "EUR", "draft", None),
            ("agreed", "submitted", "EUR", "approved", None),
            ("dropped", "submitted", "EUR", "cancelled", None),
            ("settled", "submitted", "EUR", "paid", None),
            ("begun", "submitted", "EUR", "approved", "50.00"),
        )
    ):
        metadata = {}
        if payable:
            invoice = await world.fill(
                "oe_finance_invoice",
                project_id=own,
                invoice_direction="payable",
                invoice_number=f"INV-P-{i:03d}",
                invoice_date="2026-03-01",
                currency_code=currency,
                amount_subtotal=Decimal("200.00"),
                amount_total=Decimal("200.00"),
                status=payable,
            )
            metadata["payable_invoice_id"] = str(invoice)
            if paid:
                await world.fill(
                    "oe_finance_payment", invoice_id=invoice, payment_date="2026-03-02", amount=Decimal(paid)
                )
        unsigned = name == "unsigned"
        application = await world.fill(
            "oe_subcontractors_payment_application",
            agreement_id=world.objects["ag_waits"] if unsigned else agreement,
            application_number=f"P-{i}",
            status=status,
            gross_amount=Decimal("200.00"),
            currency=currency,
            submitted_at=at + timedelta(hours=i),
            metadata=json.dumps(metadata),
        )
        world.objects[f"bill_{name}"] = application
        world.objects[f"measured_{name}"] = await world.fill(
            "oe_subcontractors_payment_application_line",
            payment_application_id=application,
            work_package_id=world.objects["wp_waits"] if unsigned else package,
            claimed_amount=Decimal("150.00"),
        )
        if not unsigned:
            await world.add(
                "oe_subcontractors_retention_ledger",
                agreement_id=agreement,
                payment_application_id=application,
                accrued_amount=Decimal("12.00"),
                released_amount=Decimal("0"),
            )
    await approved_by_finance(world, agreement, package, at)


async def approved_by_finance(world: World, agreement: str, package: str, at: datetime) -> None:
    """Pay applications that wait for their payment, by what is on file of their payable."""
    for i, (name, payable, paid) in enumerate(
        (
            ("none", None, None),
            ("draft", "draft", None),
            ("approved", "approved", None),
            ("part", "approved", "50.00"),
            ("paid", "paid", None),
            ("cancelled", "cancelled", None),
            ("unsigned", None, None),
        )
    ):
        metadata = {}
        if payable:
            invoice = await world.fill(
                "oe_finance_invoice",
                project_id=world.projects["own"],
                invoice_direction="payable",
                invoice_number=f"INV-P-1{i:02d}",
                invoice_date="2026-03-01",
                currency_code="EUR",
                amount_subtotal=Decimal("200.00"),
                retention_amount=Decimal("10.00"),
                amount_total=Decimal("200.00"),
                status=payable,
            )
            metadata["payable_invoice_id"] = str(invoice)
            if paid:
                await world.fill(
                    "oe_finance_payment",
                    invoice_id=invoice,
                    payment_date="2026-03-02",
                    amount=Decimal(paid),
                    currency_code="EUR",
                )
        world.objects[f"due_{name}"] = await world.fill(
            "oe_subcontractors_payment_application",
            agreement_id=world.objects["ag_waits"] if name == "unsigned" else agreement,
            application_number=f"D-{i}",
            status="finance_approved",
            gross_amount=Decimal("200.00"),
            retention_amount=Decimal("10.00"),
            net_amount=Decimal("190.00"),
            approved_gross_amount=Decimal("200.00"),
            approved_retention_amount=Decimal("10.00"),
            approved_net_amount=Decimal("190.00"),
            currency="EUR",
            submitted_at=at + timedelta(days=1, hours=i),
            metadata=json.dumps(metadata),
        )
        await world.fill(
            "oe_subcontractors_payment_application_line",
            payment_application_id=world.objects[f"due_{name}"],
            work_package_id=world.objects["wp_waits"] if name == "unsigned" else package,
            claimed_amount=Decimal("200.00"),
            approved_amount=Decimal("200.00"),
        )


async def firm(world: World, name: str, **values: object) -> str:
    """A firm of the eligibility and dashboard cases, filed under its name."""
    values.setdefault("legal_name", f"{name} firm")
    values.setdefault("is_active", True)
    world.objects[f"firm_{name}"] = await world.fill("oe_subcontractors_subcontractor", **values)
    return world.objects[f"firm_{name}"]


async def paper(
    world: World,
    firm_id: str,
    cert_type: str,
    valid_until: date | None,
    **values: object,
) -> None:
    await world.fill(
        "oe_subcontractors_certificate",
        subcontractor_id=firm_id,
        cert_type=cert_type,
        valid_until=valid_until,
        **values,
    )


async def awards(world: World, today: date) -> None:
    late, soon, far = (
        today - timedelta(days=3),
        today + timedelta(days=14),
        today + timedelta(days=400),
    )
    world.objects["contact_known"] = await world.fill("oe_contacts_contact", company_name="Known Vendor GmbH")
    ready = await firm(
        world,
        "ready",
        contact_id=world.objects["contact_known"],
        prequalification_status="approved",
        rating_score=Decimal("91.50"),
        prequal_score=88,
        prequal_completed_at=datetime(2026, 3, 1, 8, 30, tzinfo=UTC),
        prequal_questionnaire=(
            '{"license_current": true, "wcb_coverage": " YES ", "insurance_current": "ok", '
            '"safety_program": "pass", "references_available": "y", "financial_statements": "1", '
            '"has_open_incidents": "no", "has_unpaid_liens": false, "note": "ü"}'
        ),
    )
    await paper(world, ready, "insurance", far, issue_date=date(2026, 1, 1))
    await paper(world, ready, "license", None)
    barred = await firm(
        world,
        "barred",
        prequalification_status="rejected",
        is_blocked=True,
        blocked_reason="unpaid levy",
        insurance_expiry_date=late,
        prequal_questionnaire='{"license_current": "maybe", "has_open_incidents": "yes"}',
    )
    await paper(world, barred, "license", late, is_mandatory=True)
    await paper(world, barred, "license", today - timedelta(days=40))
    await paper(world, barred, "bond", far, is_mandatory=True, revoked=True)
    portal = await firm(world, "portal", prequalification_status="suspended", insurance_expiry_date=late)
    await paper(world, portal, "insurance", far, metadata='{"source": "bid_portal"}')
    await paper(world, portal, "license", soon, revoked=True)
    await paper(
        world,
        portal,
        "iso",
        soon,
        metadata='{"source": "bid_portal", "review": {"verified_at": "2026-02-01"}}',
    )
    waiting = await firm(world, "waiting", insurance_expiry_date=far)
    await paper(
        world,
        waiting,
        "insurance",
        far,
        metadata='{"source": "bid_portal", "review": null}',
    )
    await paper(world, waiting, "license", far)
    await firm(
        world,
        "bare",
        prequal_questionnaire='{"q1": "yes", "q2": "no", "q3": true, "q4": 5, "q5": "a"}',
    )
    await firm(world, "blank", prequal_questionnaire="{}")


async def money(world: World, at: datetime) -> None:
    """Retention in two currencies, one of them on a project the team cannot open."""
    holder = await firm(world, "money", rating_score=Decimal("0"))
    rows = (
        ("mine", "EUR", "active"),
        ("own", "CHF", "active"),
        ("foreign", "USD", "active"),
    )
    for i, (project, currency, status) in enumerate(rows):
        agreement = await world.fill(
            "oe_subcontractors_agreement",
            subcontractor_id=holder,
            project_id=world.projects[project],
            title=f"money {i}",
            status=status,
            currency=currency,
            created_at=at + timedelta(hours=1, minutes=i),
        )
        for accrued, released in (
            ("120.10", "0"),
            ("0.00", "120.10" if i else "20.05"),
        ):
            await world.add(
                "oe_subcontractors_retention_ledger",
                agreement_id=agreement,
                accrued_amount=Decimal(accrued),
                released_amount=Decimal(released),
            )


async def twins(world: World, at: datetime) -> None:
    """Agreements and subcontracts of one project that do or do not look alike."""
    contact = await world.fill("oe_contacts_contact", company_name="Suhi Zid d.o.o.", legal_name="Suhi Zid")
    named = await firm(world, "twin", legal_name="SUHI ZID", trade_name="Zid & Co.", contact_id=contact)
    other = await firm(world, "other", legal_name="Müller Straßenbau GmbH")
    for i, (party, value, currency, status, extra) in enumerate(
        (
            (named, "1000.00", "EUR", "active", {}),
            (other, "500.00", "eur", "draft", {}),
            (named, "1000.00", "", "active", {}),
            (other, "900.00", "EUR", "terminated", {}),
        )
    ):
        await world.fill(
            "oe_subcontractors_agreement",
            subcontractor_id=party,
            project_id=world.projects["mine"],
            title=f"twin agreement {i}",
            total_value=Decimal(value),
            currency=currency,
            status=status,
            created_at=at + timedelta(minutes=i),
            **extra,
        )
    contracts = (
        ("T-1", named, "1009.99", "EUR", "active", "{}"),
        (
            "T-2",
            None,
            "1020.00",
            "EUR",
            "draft",
            '{"counterparty_name": "suhi zid DOO"}',
        ),
        ("T-3", contact, "0", "EUR", "active", "{}"),
        (
            "T-4",
            None,
            "505.00",
            "EUR",
            "active",
            '{"counterparty_name": "MÜLLER STRASSENBAU"}',
        ),
        ("T-5", named, "1000.00", "USD", "active", "{}"),
        ("T-6", named, "1000.00", "EUR", "cancelled", "{}"),
        (
            "T-7",
            None,
            "1000.00",
            "EUR",
            "active",
            f'{{"counterparty_contact_id": "{contact}"}}',
        ),
    )
    for i, (code, party, value, currency, status, metadata) in enumerate(contracts):
        await world.fill(
            "oe_contracts_contract",
            code=code,
            title=f"subcontract {code}",
            counterparty_type="subcontractor",
            counterparty_id=party,
            project_id=world.projects["mine"],
            total_value=Decimal(value),
            currency=currency,
            status=status,
            metadata=metadata,
            created_at=at + timedelta(minutes=i),
        )


def count(expected: int) -> object:
    return lambda body: len(body) == expected


def items(expected: int, total: int) -> object:
    return lambda body: len(body["items"]) == expected and body["total"] == total


EMPTY = [
    Case("nothing expiring", EXPIRING, check=lambda body: body == []),
    Case(
        "no favourites",
        FAVOURITES,
        check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 1},
    ),
]


def guarded(name: str, path: str, *, missing: int = 200) -> list[Case]:
    """The check of the project behind an agreement, for a path with `{}` where the agreement name goes."""
    of = lambda agreement: path.replace("@", "{ag_" + agreement + "}")  # noqa: E731
    return [
        Case(f"{name}: team", of("shared")),
        Case(f"{name}: owner", of("mine")),
        Case(f"{name}: foreign project", of("foreign"), who="stranger", expect=404),
        Case(f"{name}: default company", of("foreign"), who="clerk"),
        Case(f"{name}: administrator", of("foreign"), who="admin"),
        Case(
            f"{name}: not on file",
            of("none"),
            expect=missing,
            by="rust" if missing == 200 else "python",
        ),
    ]


def paid(name: str, path: str, *, missing: int = 200) -> list[Case]:
    of = lambda payment: path.replace("@", "{pa_" + payment + "}")  # noqa: E731
    return [
        Case(f"{name}: team", of("shared")),
        Case(f"{name}: second application", of("shared_2")),
        Case(f"{name}: foreign project", of("foreign"), who="stranger", expect=404),
        Case(f"{name}: administrator", of("foreign"), who="admin"),
        Case(
            f"{name}: not on file",
            of("none"),
            expect=missing,
            by="rust" if missing == 200 else "python",
        ),
    ]


# Python lists the contacts of a firm that is not on file as none, where the written case expects a refusal.
NOBODY = "list_subcontractor_contacts: an unknown id"
CASES = [
    *(case for case in WRITTEN if case.name != NOBODY),
    Case(
        "contacts of an unknown firm",
        ROOT + "subcontractors/{unknown}/contacts",
        check=lambda body: body == [],
    ),
    Case(
        "certificates of a firm",
        CERTIFICATES + f"?subcontractor_id={FIRM}",
        check=lambda b: len(b) >= 10,
    ),
    Case(
        "certificates of nobody",
        CERTIFICATES + "?subcontractor_id={none}",
        check=count(0),
    ),
    Case("certificates, no firm", CERTIFICATES, expect=422, by="python"),
    Case("expiring in 60 days", EXPIRING),
    Case("expiring in 1 day", EXPIRING + "?days=1"),
    Case("expiring in 7 days", EXPIRING + "?days=7"),
    Case("expiring in a year", EXPIRING + "?days=365"),
    Case("expiring, too far", EXPIRING + "?days=366", expect=422, by="python"),
    Case(
        "ratings of a firm",
        RATINGS + f"?subcontractor_id={FIRM}",
        check=lambda b: all("sources" not in r["basis"] for r in b),
    ),
    Case("ratings of nobody", RATINGS + "?subcontractor_id={none}", check=count(0)),
    Case("agreements of a firm, team member", AGREEMENTS + f"?subcontractor_id={FIRM}"),
    Case(
        "agreements of a firm, stranger",
        AGREEMENTS + f"?subcontractor_id={FIRM}",
        who="stranger",
        check=count(0),
    ),
    Case(
        "agreements of a firm, default company",
        AGREEMENTS + f"?subcontractor_id={FIRM}",
        who="clerk",
    ),
    Case(
        "agreements of a firm, administrator",
        AGREEMENTS + f"?subcontractor_id={FIRM}",
        who="admin",
        check=count(6),
    ),
    Case(
        "agreements of a firm by status",
        AGREEMENTS + f"?subcontractor_id={FIRM}&status=active",
    ),
    Case("agreements of a project", AGREEMENTS + "?project_id={shared}", check=count(4)),
    Case(
        "agreements of a project by status",
        AGREEMENTS + "?project_id={shared}&status=draft",
    ),
    Case(
        "agreements of a foreign project",
        AGREEMENTS + "?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case(
        "agreements of firm and foreign project",
        AGREEMENTS + f"?subcontractor_id={FIRM}&project_id={{foreign}}",
        who="stranger",
        expect=404,
    ),
    Case("agreements, nothing asked", AGREEMENTS, check=count(0)),
    *guarded("packages", PACKAGES + "?agreement_id=@"),
    *guarded("applications", PAYMENTS + "?agreement_id=@"),
    Case(
        "applications by status",
        PAYMENTS + "?agreement_id={ag_shared}&status=paid",
        check=count(1),
    ),
    *guarded("ledger", LEDGER + "?agreement_id=@"),
    *guarded("changes", AGREEMENTS + "@/changes/"),
    Case(
        "changes, one page",
        AGREEMENTS + "{ag_shared}/changes/?limit=1&offset=1",
        check=items(1, 3),
    ),
    Case(
        "changes, past the end",
        AGREEMENTS + "{ag_shared}/changes/?offset=9",
        check=items(0, 3),
    ),
    Case(
        "changes, limit too high",
        AGREEMENTS + "{ag_shared}/changes/?limit=501",
        expect=422,
        by="python",
    ),
    *guarded("change lines", AGREEMENTS + "@/changes/sov-lines"),
    Case(
        "change lines, billed left out",
        AGREEMENTS + "{ag_shared}/changes/sov-lines",
        check=items(1, 1),
    ),
    Case(
        "change lines, past the end",
        AGREEMENTS + "{ag_shared}/changes/sov-lines?offset=1",
        check=items(0, 1),
    ),
    *guarded("documents", AGREEMENTS + "@/documents"),
    Case(
        "documents, one page",
        AGREEMENTS + "{ag_shared}/documents?limit=2",
        check=items(2, 3),
    ),
    *guarded("terms", AGREEMENTS + "@/terms", missing=404),
    Case(
        "terms with levies",
        AGREEMENTS + "{ag_shared}/terms",
        check=lambda b: [x["code"] for x in b["levies"]] == ["levy-1", "levy-2"],
    ),
    Case(
        "terms of the linked contract",
        AGREEMENTS + "{ag_linked}/terms",
        check=lambda b: not b["is_default"],
    ),
    Case(
        "no terms filed",
        AGREEMENTS + "{ag_mine}/terms",
        check=lambda b: b["is_default"],
    ),
    *guarded("sov", AGREEMENTS + "@/sov", missing=404),
    Case(
        "sov without packages",
        AGREEMENTS + "{ag_mine}/sov",
        check=lambda b: b["rows"] == [],
    ),
    *paid("lines", PAYMENTS + "@/lines", missing=404),
    Case(
        "lines, one page",
        PAYMENTS + "{pa_shared}/lines?limit=1&offset=2",
        check=items(1, 3),
    ),
    Case(
        "lines, limit zero",
        PAYMENTS + "{pa_shared}/lines?limit=0",
        expect=422,
        by="python",
    ),
    *paid("release", PAYMENTS + "@/release-check", missing=404),
    *paid("waivers of an application", PAYMENTS + "@/lien-waivers"),
    Case("waivers of an invoice", ROOT + "invoices/{invoice_shared}/lien-waivers"),
    Case(
        "waivers of a foreign invoice",
        ROOT + "invoices/{invoice_foreign}/lien-waivers",
        who="stranger",
        expect=404,
        by="python",
    ),
    Case(
        "waivers of a foreign invoice, administrator",
        ROOT + "invoices/{invoice_foreign}/lien-waivers",
        who="admin",
    ),
    Case(
        "waivers of no invoice",
        ROOT + "invoices/{none}/lien-waivers",
        expect=404,
        by="python",
    ),
    Case("waivers of a firm", FIRM_WAIVERS),
    Case("waivers of a firm, stranger", FIRM_WAIVERS, who="stranger", check=count(2)),
    Case("waivers of a firm, administrator", FIRM_WAIVERS, who="admin", check=count(6)),
    *policy_cases(),
    Case("favourites", FAVOURITES, check=items(3, 3)),
    Case("favourites of a trade", FAVOURITES + "?trade=roofing", check=items(1, 1)),
    Case("favourites of no trade", FAVOURITES + "?trade=", check=items(3, 3)),
    Case("favourites, German", FAVOURITES, headers={"Accept-Language": "de"}),
    Case(
        "award, ready",
        ROOT + "subcontractors/{firm_ready}/award-eligibility",
        check=lambda b: b["awardable"] and b["insurance_status"] == "compliant",
    ),
    Case(
        "award, barred",
        ROOT + "subcontractors/{firm_barred}/award-eligibility",
        check=lambda b: not b["awardable"] and b["insurance_status"] == "non_compliant",
    ),
    Case(
        "award, sent in by a bidder",
        ROOT + "subcontractors/{firm_portal}/award-eligibility",
    ),
    Case(
        "award, awaiting review",
        ROOT + "subcontractors/{firm_waiting}/award-eligibility",
    ),
    Case("award, no certificates", ROOT + "subcontractors/{firm_bare}/award-eligibility"),
    Case(
        "award, unknown firm",
        ROOT + "subcontractors/{unknown}/award-eligibility",
        expect=404,
        by="python",
    ),
    Case(
        "vendor, known",
        ROOT + "vendors/by-contact/{contact_known}/eligibility",
        check=lambda b: b["known"],
    ),
    Case(
        "vendor, unknown",
        ROOT + "vendors/by-contact/{unknown}/eligibility",
        check=lambda b: not b["known"],
    ),
    Case(
        "dashboard",
        ROOT + "subcontractors/{firm_money}/dashboard",
        check=lambda b: b["mixed_currency"] is False,
    ),
    Case("dashboard, team", ROOT + f"subcontractors/{FIRM}/dashboard"),
    Case(
        "dashboard, administrator",
        ROOT + "subcontractors/{firm_money}/dashboard",
        who="admin",
    ),
    Case(
        "dashboard, stranger",
        ROOT + "subcontractors/{firm_money}/dashboard",
        who="stranger",
        check=lambda b: b["pending_retention_by_currency"] == [],
    ),
    Case("dashboard, barred", ROOT + "subcontractors/{firm_barred}/dashboard"),
    Case("dashboard, no certificates", ROOT + "subcontractors/{firm_bare}/dashboard"),
    Case(
        "dashboard, unknown firm",
        ROOT + "subcontractors/{unknown}/dashboard",
        expect=404,
        by="python",
    ),
    Case("questionnaire, complete", ROOT + "subcontractors/{firm_ready}/prequal"),
    Case("questionnaire, partial", ROOT + "subcontractors/{firm_barred}/prequal"),
    Case("questionnaire, other keys", ROOT + "subcontractors/{firm_bare}/prequal"),
    Case("questionnaire, empty", ROOT + "subcontractors/{firm_blank}/prequal"),
    Case("questionnaire, none", ROOT + "subcontractors/{firm_portal}/prequal"),
    Case(
        "questionnaire, unknown firm",
        ROOT + "subcontractors/{unknown}/prequal",
        expect=404,
        by="python",
    ),
    Case(
        "twins of a project",
        ROOT + "unlinked-twins/?project_id={mine}",
        check=lambda b: b["total"] >= 3,
    ),
    Case(
        "twins of a project without any",
        ROOT + "unlinked-twins/?project_id={foreign}",
        who="admin",
    ),
    Case(
        "twins of a foreign project",
        ROOT + "unlinked-twins/?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case("twins, no project", ROOT + "unlinked-twins/", expect=422, by="python"),
    Case("twins of no project", ROOT + "unlinked-twins/?project_id={none}", expect=404),
]


CERTIFICATE = ROOT + "certificates/{certificate_id}"
VERIFY = CERTIFICATE + "/verify"
CONTACTS, PREQUALS, WPS = (
    ROOT + "contacts/",
    ROOT + "prequalifications/",
    ROOT + "work-packages/",
)
CATALOGUE = ROOT + "levy-catalogue"
LEVY = CATALOGUE + "/{item_id}"
CONTACT = ROWS["oe_subcontractors_subcontractor_contact"][0]["id"]
PREQUAL = ROWS["oe_subcontractors_prequalification"][0]["id"]
GERMAN = {"Accept-Language": "de"}
FAVOURED = FAVOURITES + f"?subcontractor_id={FIRM}&trade=roofing"
CERT = CERTIFICATES + "{cert_%d}"

BODY = {
    "PATCH " + CERTIFICATE: {"notes": "seen"},
    "PATCH " + PREQUALS + "{prequal_id}": {"decision_notes": "seen"},
    "POST " + CATALOGUE: {"code": "new-levy", "name": "New"},
    "PUT " + LEVY: {"code": "vat-a", "name": "Renamed"},
    "POST " + FAVOURITES: {"subcontractor_id": FIRM, "trade": "painting"},
}
BASE = {"DELETE " + FAVOURITES: FAVOURED}
# The standard cases ask as people of the shared project; none of them is in "mine".
BASE["GET " + ROOT + "unlinked-twins/"] = ROOT + "unlinked-twins/?project_id={shared}"


def write(method: str, name: str, path: str, body: Any = None, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, method=method, expect=expect, body=body, **{"who": "manager", **how})


def post(name: str, path: str, body: Any = None, expect: int = 200, **how: Any) -> Case:
    return write("POST", name, path, body, expect, **how)


def patch(name: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return write("PATCH", name, path, body, expect, **how)


def put_(name: str, path: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return write("PUT", name, path, body, expect, **how)


def delete(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    return write("DELETE", name, path, None, expect, **how)


def one(kind: str, table: str) -> dict[str, int]:
    return {f"{kind} oe_subcontractors_{table}": 1}


def is_(**wanted: Any):  # noqa: ANN201
    return lambda body: all(body[name] == value for name, value in wanted.items())


def removal(what: str, path: str, table: str) -> list[Case]:
    """A removal that answers the same when there is nothing to remove."""
    unknown = path.rsplit("/", 1)[0] + "/" + UNKNOWN
    return [
        delete(f"delete {what}", path, leaves=one("DELETE", table)),
        delete(f"delete {what}, unknown", unknown, leaves={}),
        delete(f"delete {what} twice", path, again=204),
        delete(f"delete {what} at once", path, together=4, statuses=(204,)),
        delete(f"delete {what} without the right", path, 403, who="viewer", leaves={}),
    ]


def refused(what: str, path: str) -> list[Case]:
    """A removal that is not there for this person."""
    return [
        delete(f"delete {what}, not there", path, 404, leaves={}),
        delete(f"delete {what}, not there, German", path, 404, headers=GERMAN, leaves={}),
    ]


FULL_CERTIFICATE = {
    "cert_type": "bond",
    "issued_by": " Bank ",
    "issue_date": "2026-01-02",
    "valid_until": "2099-12-31",
    "document_url": "uploads/a.pdf",
    "revoked": False,
    "notes": "n",
    "is_mandatory": True,
    "policy_number": "P-1",
    "coverage_amount": "1000.5",
    "coverage_currency": "CHF",
    "nobody": "asks",
}
FULL_LEVY = {
    "code": "all_of.it-1",
    "name": " All ",
    "basis": "fixed",
    "default_percent": "2.5",
    "default_fixed_amount": "12.30",
    "applies_at": "final_account",
    "is_active": False,
    "sort_order": 7,
    "notes": "n",
}
SAME_LEVY = {"code": "vat-a", "name": "A", "default_percent": "5", "sort_order": 1}

WRITES = [
    # Certificates.
    patch(
        "change all of a certificate",
        CERT % 1,
        FULL_CERTIFICATE,
        leaves=one("UPDATE", "certificate"),
    ),
    patch(
        "revoke a certificate",
        CERT % 1,
        {"revoked": True},
        check=is_(status="revoked", review_status="revoked"),
    ),
    patch(
        "a certificate that ran out",
        CERT % 8,
        {"valid_until": "2020-01-01"},
        check=is_(status="expired"),
    ),
    patch(
        "a certificate that ends today",
        CERT % 3,
        {"valid_until": f"{datetime.now(UTC).date()}"},
        by="python",
    ),
    patch("a coverage that is rounded", CERT % 1, {"coverage_amount": "1000.005"}),
    patch(
        "a certificate without an end",
        CERT % 0,
        {"valid_until": None},
        check=is_(status="valid"),
    ),
    patch(
        "a new document ends the review",
        CERT % 1,
        {"document_url": "uploads/b.pdf"},
        check=is_(verified_by=None),
    ),
    patch("a note keeps the review", CERT % 1, {"notes": "n"}, check=is_(verified_by="x")),
    patch("change nothing of a certificate", CERT % 1, {}, leaves={}),
    patch(
        "change an unknown certificate",
        CERTIFICATES + UNKNOWN,
        {"notes": "n"},
        404,
        leaves={},
    ),
    patch(
        "change an unknown certificate, German",
        CERTIFICATES + UNKNOWN,
        {"notes": "n"},
        404,
        headers=GERMAN,
    ),
    patch(
        "a certificate on another host",
        CERT % 1,
        {"document_url": "http://x/y"},
        422,
        by="python",
    ),
    patch("a certificate without a kind", CERT % 1, {"cert_type": None}, 0, by="python"),
    patch(
        "change a certificate without the right",
        CERT % 1,
        {"notes": "n"},
        403,
        who="viewer",
        leaves={},
    ),
    patch("change a certificate at once", CERT % 1, {"notes": "y"}, together=3),
    *removal("a certificate", CERT % 2, "certificate"),
    post(
        "verify a certificate",
        (CERT % 6) + "/verify",
        check=is_(review_status="verified"),
    ),
    post("verify a certificate again", (CERT % 1) + "/verify", again=200),
    post("verify an expired certificate", (CERT % 0) + "/verify", expect=409, leaves={}),
    post("verify a revoked certificate", (CERT % 4) + "/verify", expect=409, leaves={}),
    post(
        "verify a revoked certificate, German",
        (CERT % 4) + "/verify",
        expect=409,
        headers=GERMAN,
        leaves={},
    ),
    post(
        "verify an unknown certificate",
        CERTIFICATES + UNKNOWN + "/verify",
        expect=404,
        leaves={},
    ),
    post(
        "verify without the right",
        (CERT % 8) + "/verify",
        expect=403,
        who="ann",
        leaves={},
    ),
    post(
        "verify a certificate at once",
        (CERT % 8) + "/verify",
        together=3,
        statuses=(200,),
    ),
    delete(
        "take a review back",
        (CERT % 1) + "/verify",
        200,
        check=is_(verified_at=None, verified_by=None),
    ),
    delete("take back no review", (CERT % 3) + "/verify", 200, leaves={}),
    delete("take a review back twice", (CERT % 1) + "/verify", 200, again=200),
    delete(
        "take a review back at once",
        (CERT % 1) + "/verify",
        200,
        together=3,
        statuses=(200,),
    ),
    delete(
        "take a review of nothing back",
        CERTIFICATES + UNKNOWN + "/verify",
        404,
        leaves={},
    ),
    # Contacts and prequalifications.
    *removal("a contact", CONTACTS + CONTACT, "subcontractor_contact"),
    patch(
        "change a prequalification",
        PREQUALS + PREQUAL,
        {"answers": {"q": 1}, "status": "approved", "decision_notes": " ok "},
        leaves=one("UPDATE", "prequalification"),
    ),
    patch(
        "only the status of a prequalification",
        PREQUALS + PREQUAL,
        {"status": "approved"},
        leaves={},
    ),
    patch("change nothing of a prequalification", PREQUALS + PREQUAL, {}, leaves={}),
    patch("a prequalification twice", PREQUALS + PREQUAL, {"answers": {"q": 2}}, again=200),
    patch(
        "change an unknown prequalification",
        PREQUALS + UNKNOWN,
        {"answers": {}},
        404,
        by="python",
    ),
    patch(
        "an unknown prequalification, German",
        PREQUALS + UNKNOWN,
        {},
        404,
        by="python",
        headers=GERMAN,
    ),
    patch(
        "a prequalification without the right",
        PREQUALS + PREQUAL,
        {},
        403,
        who="viewer",
        leaves={},
    ),
    patch(
        "change a prequalification at once",
        PREQUALS + PREQUAL,
        {"answers": {"z": 1}},
        together=3,
    ),
    # Work packages.
    delete("delete a work package", WPS + "{wp_free}", leaves=one("DELETE", "work_package")),
    delete("delete a billed work package", WPS + "{wp_shared}", 409, leaves={}),
    delete(
        "delete a billed work package, German",
        WPS + "{wp_shared}",
        409,
        headers=GERMAN,
        leaves={},
    ),
    delete(
        "delete a work package of a foreign project",
        WPS + "{wp_foreign}",
        404,
        leaves={},
    ),
    delete("delete an unknown work package", WPS + UNKNOWN, leaves={}),
    delete("delete a work package twice", WPS + "{wp_free}", again=204),
    delete("delete a work package at once", WPS + "{wp_free}", together=4, statuses=(204,)),
    delete(
        "delete a work package without the right",
        WPS + "{wp_free}",
        403,
        who="ann",
        leaves={},
    ),
    # Lien waivers.
    delete(
        "delete a lien waiver",
        FIRM_WAIVERS + "/{waiver_shared_0}",
        leaves=one("DELETE", "lien_waiver"),
    ),
    delete("delete a lien waiver of no application", FIRM_WAIVERS + "/{waiver_shared_1}"),
    delete("delete a lien waiver twice", FIRM_WAIVERS + "/{waiver_shared_0}", again=404),
    delete(
        "delete a lien waiver at once",
        FIRM_WAIVERS + "/{waiver_shared_0}",
        together=4,
        statuses=(204, 404),
    ),
    delete(
        "delete a lien waiver without the right",
        FIRM_WAIVERS + "/{waiver_shared_0}",
        403,
        who="ann",
        leaves={},
    ),
    *refused("a lien waiver of a foreign project", FIRM_WAIVERS + "/{waiver_foreign_0}"),
    *refused("an unknown lien waiver", FIRM_WAIVERS + "/" + UNKNOWN),
    *refused(
        "a lien waiver of another firm",
        ROOT + f"subcontractors/{UNKNOWN}/lien-waivers/" + "{waiver_shared_0}",
    ),
    # Documents of an agreement.
    delete(
        "delete a document",
        AGREEMENTS + "{ag_shared}/documents/{doc_shared}",
        leaves=one("DELETE", "agreement_document"),
    ),
    delete(
        "delete a document twice",
        AGREEMENTS + "{ag_shared}/documents/{doc_shared}",
        again=404,
    ),
    delete(
        "delete a document at once",
        AGREEMENTS + "{ag_shared}/documents/{doc_shared}",
        together=4,
        statuses=(204, 404),
    ),
    delete(
        "delete a document without the right",
        AGREEMENTS + "{ag_shared}/documents/{doc_shared}",
        403,
        who="ann",
        leaves={},
    ),
    *refused(
        "a document of a foreign project",
        AGREEMENTS + "{ag_foreign}/documents/{doc_foreign}",
    ),
    *refused(
        "a document of another agreement",
        AGREEMENTS + "{ag_shared}/documents/{doc_foreign}",
    ),
    *refused("an unknown document", AGREEMENTS + "{ag_shared}/documents/" + UNKNOWN),
    # The levy catalogue.
    post(
        "a new levy",
        CATALOGUE,
        BODY["POST " + CATALOGUE],
        201,
        leaves=one("INSERT", "levy_catalogue"),
    ),
    post(
        "a levy with all of it",
        CATALOGUE,
        FULL_LEVY,
        201,
        check=is_(source="company", default_percent="2.5"),
    ),
    post(
        "a levy that is there",
        CATALOGUE,
        {"code": "vat-a", "name": "x"},
        409,
        by="python",
    ),
    post(
        "a levy that is there, German",
        CATALOGUE,
        {"code": "vat-a", "name": "x"},
        409,
        by="python",
        headers=GERMAN,
    ),
    post("a levy twice", CATALOGUE, {"code": "twice", "name": "x"}, 201, again=409),
    post(
        "a levy at once",
        CATALOGUE,
        {"code": "once", "name": "x"},
        201,
        together=3,
        statuses=(201, 409, 500),
    ),
    post(
        "a levy of a bad code",
        CATALOGUE,
        {"code": "A B", "name": "x"},
        422,
        by="python",
    ),
    post(
        "a levy above all",
        CATALOGUE,
        {"code": "c", "name": "x", "default_percent": "101"},
        422,
        by="python",
    ),
    post(
        "a levy of too fine a percent",
        CATALOGUE,
        {"code": "c", "name": "x", "default_percent": "12.3456"},
        422,
        by="python",
    ),
    post(
        "a levy a shade above all",
        CATALOGUE,
        {"code": "c", "name": "x", "default_percent": "100.0001"},
        422,
        by="python",
    ),
    post(
        "a levy of too fine an amount",
        CATALOGUE,
        {"code": "c", "name": "x", "default_fixed_amount": "10.005"},
        422,
        by="python",
    ),
    put_(
        "change a levy to too fine an amount",
        CATALOGUE + "/{levy_a}",
        {"code": "vat-a", "name": "A", "default_fixed_amount": "10.005"},
        422,
        by="python",
    ),
    post(
        "a levy without the right",
        CATALOGUE,
        BODY["POST " + CATALOGUE],
        403,
        who="ann",
        leaves={},
    ),
    put_(
        "change a levy",
        CATALOGUE + "/{levy_a}",
        FULL_LEVY,
        leaves=one("UPDATE", "levy_catalogue"),
    ),
    put_("a levy as it is", CATALOGUE + "/{levy_a}", SAME_LEVY, leaves={}),
    put_(
        "a levy to a taken code",
        CATALOGUE + "/{levy_a}",
        {"code": "vat-b", "name": "A"},
        409,
        by="python",
    ),
    put_(
        "change an unknown levy",
        CATALOGUE + "/" + UNKNOWN,
        {"code": "c", "name": "x"},
        404,
        by="python",
    ),
    put_("change a levy twice", CATALOGUE + "/{levy_a}", FULL_LEVY, again=200),
    put_("change a levy at once", CATALOGUE + "/{levy_a}", FULL_LEVY, together=3),
    put_(
        "change a levy without the right",
        CATALOGUE + "/{levy_a}",
        FULL_LEVY,
        403,
        who="ann",
        leaves={},
    ),
    delete("delete a levy", CATALOGUE + "/{levy_a}", leaves=one("DELETE", "levy_catalogue")),
    delete("delete an unknown levy", CATALOGUE + "/" + UNKNOWN, 404, by="python"),
    delete("delete a levy twice", CATALOGUE + "/{levy_a}", again=404),
    delete(
        "delete a levy at once",
        CATALOGUE + "/{levy_a}",
        together=3,
        statuses=(204, 404),
    ),
    delete(
        "delete a levy without the right",
        CATALOGUE + "/{levy_a}",
        403,
        who="ann",
        leaves={},
    ),
    # Favourites.
    post(
        "a new favourite",
        FAVOURITES,
        BODY["POST " + FAVOURITES],
        204,
        leaves=one("INSERT", "favourite"),
    ),
    post(
        "a favourite that is there",
        FAVOURITES,
        {"subcontractor_id": FIRM, "trade": " roofing "},
        204,
        leaves={},
    ),
    post(
        "a favourite of an unknown firm",
        FAVOURITES,
        {"subcontractor_id": UNKNOWN, "trade": "x"},
        404,
        by="python",
    ),
    post(
        "a favourite without a trade",
        FAVOURITES,
        {"subcontractor_id": FIRM},
        422,
        by="python",
    ),
    post("a favourite twice", FAVOURITES, BODY["POST " + FAVOURITES], 204, again=204),
    post(
        "a favourite at once",
        FAVOURITES,
        BODY["POST " + FAVOURITES],
        204,
        together=3,
        statuses=(204, 409),
    ),
    post(
        "a favourite without the right",
        FAVOURITES,
        BODY["POST " + FAVOURITES],
        403,
        who="viewer",
        leaves={},
    ),
    delete("remove a favourite", FAVOURED, leaves=one("DELETE", "favourite")),
    delete(
        "remove no favourite",
        FAVOURITES + f"?subcontractor_id={UNKNOWN}&trade=roofing",
        leaves={},
    ),
    delete(
        "remove a favourite without a trade",
        FAVOURITES + f"?subcontractor_id={FIRM}",
        422,
        by="python",
    ),
    delete("remove a favourite twice", FAVOURED, again=204),
    delete("remove a favourite at once", FAVOURED, together=3, statuses=(204,)),
    delete("remove a favourite without the right", FAVOURED, 403, who="viewer", leaves={}),
]
CASES += WRITES
PLACE = ROOT + "subcontractors/{}/location"
UNPLACED = ROWS["oe_subcontractors_subcontractor"][1]["id"]
CASES += [
    Case("location of a firm", PLACE.format(FIRM), check=lambda body: body["has_coordinates"]),
    Case("location, German", PLACE.format(FIRM), headers={"Accept-Language": "de"}),
    Case("location, not located", PLACE.format(UNPLACED), check=lambda body: body["reason"] == "not_located"),
    Case("location of no firm", PLACE.format("{none}"), expect=404, by="python"),
    Case("location, a role without the permission", PLACE.format(FIRM), who="nobody", expect=403),
    Case("location, no sign-in", PLACE.format(FIRM), who=None, expect=401),
]


# The writes of subcontracts, their changes and what the office keeps.
NEW_CERTS, NEW_PREQUALS = CERTIFICATES, PREQUALS
CHANGES, SPAWN = ROOT + "changes/", ROOT + "changes/from-owner-change/"
CHANGE = CHANGES + "{chg_draft}"
BILL = CHANGES + "{chg_ok}/mark-billed/"
WP = WPS + "{wp_wfree}"
LINE = ROOT + "payment-application-lines/{line_wfree}"
AGREEMENT = AGREEMENTS + "{ag_wempty}"
TWIN = AGREEMENTS + "{ag_wempty}/dismiss-twin/"
TERMS = AGREEMENTS + "{ag_wempty}/terms"
SUBS = ROOT + "subcontractors/"
LOCATION = SUBS + "{firm_writes}/location"
PERSON = CONTACTS + "{contact_plain}"
PERSON_CHANGED = one("UPDATE", "subcontractor_contact")
BOOKED = {"INSERT oe_contacts_contact": 1, "UPDATE oe_contacts_contact": 1}
FOUND = {"UPDATE oe_contacts_contact": 1}
RELINKED = {"UPDATE oe_subcontractors_subcontractor_contact": 2}

NEW_CERT = {"subcontractor_id": "{firm_writes}", "cert_type": "insurance"}
FULL_NEW_CERT = FULL_CERTIFICATE | {"subcontractor_id": "{firm_writes}", "coverage_amount": "1000"}
NEW_CHANGE = {"agreement_id": "{ag_ww}", "title": " Extra ", "amount": "120.5"}
LINKED = {"owner_change_type": "variation_order", "owner_change_id": "{vo}"}
SPAWNED = {**LINKED, "lines": [{"agreement_id": "{ag_ww}"}]}
LEVIED = {
    "code": "a",
    "name": "A",
    "basis": "percent",
    "rate_percent": "1.5",
    "fixed_amount": "9",
}
FULL_TERMS = {
    "retention_cap_percent": "5",
    "payment_discount_percent": "2.5",
    "payment_discount_days": 14,
    "payment_discount_agreed": True,
    "levies": [
        LEVIED,
        {"code": "b", "name": "B", "basis": "fixed", "fixed_amount": "10", "applies_at": "final_account"},
    ],
}

BODY |= {
    "POST " + NEW_CERTS: NEW_CERT,
    "POST " + NEW_PREQUALS: {"subcontractor_id": "{firm_writes}"},
    "PATCH " + PERSON: {"role": "site"},
    "PUT " + LOCATION: {"lat": "48.2", "lon": "16.37"},
    "PUT " + TERMS: {},
    "PUT " + POLICY: {},
    "POST " + TWIN: {"contract_id": "{contract_sub}"},
    "PATCH " + WP: {"scope": "s"},
    "PATCH " + LINE: {"contract_line_id": "{line_prime}"},
    "POST " + CHANGES: NEW_CHANGE,
    "POST " + SPAWN: SPAWNED,
    "PATCH " + CHANGE: {"title": "Renamed"},
    "POST " + BILL: {"application_id": "{pa_wfree}"},
}


def own(method: str, name: str, path: str, body: Any = None, expect: int = 200, **how: Any) -> Case:
    """A write by lead, whose project holds the subcontracts that are written."""
    return write(method, name, path, body, expect, **{"who": "lead", **how})


MORE_WRITES = [
    # A new certificate and a new prequalification.
    post("a new certificate", NEW_CERTS, NEW_CERT, 201, leaves=one("INSERT", "certificate")),
    post("a certificate with all of it", NEW_CERTS, FULL_NEW_CERT, 201, check=is_(coverage_amount="1000")),
    post("a coverage rounded on the way in", NEW_CERTS, NEW_CERT | {"coverage_amount": "1.005"}, 201),
    post("a certificate that has run out", NEW_CERTS, NEW_CERT | {"valid_until": "2020-01-01"}, 201),
    post(
        "a certificate that ends before its issue",
        NEW_CERTS,
        NEW_CERT | {"issue_date": "2026-02-01", "valid_until": "2026-01-01"},
        422,
        by="python",
    ),
    post("a certificate of an unknown firm", NEW_CERTS, NEW_CERT | {"subcontractor_id": UNKNOWN}, 404, by="python"),
    post("a certificate without a firm", NEW_CERTS, {"cert_type": "iso"}, 422, by="python"),
    post("a certificate twice", NEW_CERTS, NEW_CERT, 201, again=201),
    post("certificates at once", NEW_CERTS, NEW_CERT, 201, together=3, statuses=(201,)),
    post("a new certificate without the right", NEW_CERTS, NEW_CERT, 403, who="viewer", leaves={}),
    post("a new prequalification", NEW_PREQUALS, {"subcontractor_id": "{firm_writes}"}, 201),
    post(
        "a prequalification with all of it",
        NEW_PREQUALS,
        {"subcontractor_id": "{firm_writes}", "answers": {"z": 1, "a": "ü"}, "status": "submitted"},
        201,
        leaves=one("INSERT", "prequalification"),
    ),
    post("a prequalification of an unknown firm", NEW_PREQUALS, {"subcontractor_id": UNKNOWN}, 404, by="python"),
    post(
        "a prequalification of a bad status", NEW_PREQUALS, {"subcontractor_id": FIRM, "status": "x"}, 422, by="python"
    ),
    post("a prequalification twice over", NEW_PREQUALS, {"subcontractor_id": FIRM}, 201, again=201),
    post("prequalifications at once", NEW_PREQUALS, {"subcontractor_id": FIRM}, 201, together=3, statuses=(201,)),
    post("a new prequalification without the right", NEW_PREQUALS, {"subcontractor_id": FIRM}, 403, who="viewer"),
    # Removing a subcontract and a firm.
    own("DELETE", "delete an empty agreement", AGREEMENT, None, 204),
    own("DELETE", "delete an agreement with applications", AGREEMENTS + "{ag_ww}", None, 409, leaves={}),
    own("DELETE", "delete it, German", AGREEMENTS + "{ag_ww}", None, 409, headers=GERMAN, leaves={}),
    own("DELETE", "delete an unknown agreement", AGREEMENTS + UNKNOWN, None, 204, leaves={}),
    own("DELETE", "delete a foreign agreement", AGREEMENTS + "{ag_wfar}", None, 404, leaves={}),
    own("DELETE", "delete an agreement twice", AGREEMENT, None, 204, again=204),
    own("DELETE", "delete an agreement at once", AGREEMENT, None, 204, together=3, statuses=(204,)),
    own("DELETE", "delete an agreement without the right", AGREEMENT, None, 403, who="ann", leaves={}),
    delete("delete a lone firm", SUBS + "{firm_lone}", leaves=one("DELETE", "subcontractor")),
    delete("delete a firm with agreements", SUBS + "{firm_writes}", 409, leaves={}),
    delete("delete an unknown firm", SUBS + UNKNOWN, 404, by="python"),
    delete("delete a firm twice", SUBS + "{firm_lone}", again=404),
    delete("delete a firm at once", SUBS + "{firm_lone}", together=3, statuses=(204, 404)),
    delete("delete a firm without the right", SUBS + "{firm_lone}", 403, who="ann", leaves={}),
    # Contacts.
    patch("change all of a contact", PERSON, {"name": " N ", "role": "r", "phone": "1", "primary": True}),
    patch("change nothing of a contact", PERSON, {}, leaves={}),
    patch("clear the role of a contact", PERSON, {"role": None}),
    patch("a new address of a contact", PERSON, {"email": " X@y.example "}, leaves=RELINKED | BOOKED),
    patch("the address of somebody in the book", PERSON, {"email": "Known@Book.example"}, leaves=RELINKED | FOUND),
    patch("an address of blanks", PERSON, {"email": " "}, leaves=PERSON_CHANGED),
    patch("an address beyond ASCII", PERSON, {"email": "ü@y.example"}, by="python"),
    patch("a contact not yet in the book", CONTACTS + "{contact_mail}", {"role": "r"}, leaves=RELINKED | BOOKED),
    patch("change an unknown contact", CONTACTS + UNKNOWN, {}, 404, leaves={}),
    patch("change an unknown contact, German", CONTACTS + UNKNOWN, {}, 404, headers=GERMAN, leaves={}),
    patch("a contact without a name", PERSON, {"name": None}, 0, by="python"),
    patch("change a contact twice", PERSON, {"role": "r"}, again=200),
    patch("change a contact at once", PERSON, {"role": "r"}, together=3, statuses=(200,)),
    patch("change a contact without the right", PERSON, {}, 403, who="viewer", leaves={}),
    # Coordinates.
    put_("set coordinates", LOCATION, {"lat": "48.2", "lon": "16.37"}, leaves=one("INSERT", "firm_location")),
    put_("set coordinates twice", LOCATION, {"lat": -90, "lon": 180}, again=200),
    put_("coordinates of many decimals", LOCATION, {"lat": "1.123456789", "lon": "2"}),
    put_("coordinates off the globe", LOCATION, {"lat": "91", "lon": "0"}, 422, by="python"),
    put_("coordinates of an unknown firm", SUBS + UNKNOWN + "/location", {"lat": 1, "lon": 1}, 404, by="python"),
    put_("set coordinates at once", LOCATION, {"lat": 1, "lon": 1}, together=3, statuses=(200, 409)),
    put_("set coordinates without the right", LOCATION, {"lat": 1, "lon": 1}, 403, who="viewer", leaves={}),
    # Deduction terms.
    own("PUT", "new terms", TERMS, FULL_TERMS),
    own("PUT", "empty terms", TERMS, {}),
    own("PUT", "replace terms and levies", AGREEMENTS + "{ag_shared}/terms", FULL_TERMS, who="manager"),
    own("PUT", "terms twice", TERMS, FULL_TERMS, again=200),
    own("PUT", "terms at once", TERMS, {}, together=3, statuses=(200, 409)),
    own("PUT", "a cap of too many places", TERMS, {"retention_cap_percent": "1.2345"}, 422, by="python"),
    own(
        "PUT",
        "a levy of too fine an amount in terms",
        TERMS,
        {"levies": [LEVIED | {"fixed_amount": "1.005"}]},
        422,
        by="python",
    ),
    own("PUT", "terms of an unknown agreement", AGREEMENTS + UNKNOWN + "/terms", {}, 404, by="python"),
    own("PUT", "terms of a foreign agreement", AGREEMENTS + "{ag_wfar}/terms", {}, 404, leaves={}),
    own("PUT", "terms without the right", TERMS, {}, 403, who="viewer", leaves={}),
    # The required documents.
    put_("a first policy", POLICY, {"required": [{"role": " insurance ", "signed": True}], "enforcement": "block"}),
    put_("an empty policy", POLICY, {}, leaves=one("INSERT", "document_policy")),
    put_("a policy twice", POLICY, {"required": [{"role": "a"}]}, again=200),
    put_("a role asked twice", POLICY, {"required": [{"role": "a"}, {"role": "a"}]}, 422, leaves={}),
    put_("a role of a bad form", POLICY, {"required": [{"role": "A b"}]}, 422, by="python"),
    put_("a policy without the right", POLICY, {}, 403, who="ann", leaves={}),
    # Not the same subcontract.
    own("POST", "dismiss a twin", TWIN, {"contract_id": "{contract_sub}"}, leaves=one("UPDATE", "agreement")),
    own("POST", "dismiss a twin twice", TWIN, {"contract_id": "{contract_sub}"}, again=200),
    own("POST", "dismiss a twin at once", TWIN, {"contract_id": "{contract_sub}"}, together=3, statuses=(200,)),
    own(
        "POST",
        "a twin of an unknown agreement",
        AGREEMENTS + UNKNOWN + "/dismiss-twin/",
        {"contract_id": UNKNOWN},
        404,
        by="python",
    ),
    own(
        "POST",
        "a twin of a foreign agreement",
        AGREEMENTS + "{ag_wfar}/dismiss-twin/",
        {"contract_id": UNKNOWN},
        404,
        leaves={},
    ),
    own("POST", "dismiss a twin without the right", TWIN, {"contract_id": UNKNOWN}, 403, who="viewer", leaves={}),
    # Work packages and the lines of applications.
    own(
        "PATCH",
        "change all of a work package",
        WP,
        {
            "name": " N ",
            "scope": "s",
            "planned_value": "10.005",
            "completion_percent": "99.995",
            "status": "completed",
            "contract_line_id": "{line_prime}",
        },
    ),
    own("PATCH", "change nothing of a work package", WP, {}, leaves={}),
    own("PATCH", "clear the line of a work package", WP, {"contract_line_id": None}),
    own("PATCH", "remap a billed package", WPS + "{wp_wlocked}", {"contract_line_id": "{line_prime}"}, 409, leaves={}),
    own("PATCH", "a line that is not there", WP, {"contract_line_id": UNKNOWN}, 422, leaves={}),
    own("PATCH", "a line of another project", WP, {"contract_line_id": "{line_far}"}, 422, leaves={}),
    own("PATCH", "a line of a subcontract", WP, {"contract_line_id": "{line_sub}"}, 422, leaves={}),
    own("PATCH", "more than all done", WP, {"completion_percent": "101"}, 422, by="python"),
    own("PATCH", "change an unknown work package", WPS + UNKNOWN, {}, 404, leaves={}),
    own("PATCH", "change a foreign work package", WPS + "{wp_foreign}", {}, 404, leaves={}),
    own("PATCH", "change a work package twice", WP, {"scope": "s"}, again=200),
    own("PATCH", "change a work package at once", WP, {"scope": "t"}, together=3, statuses=(200,)),
    own("PATCH", "change a work package without the right", WP, {}, 403, who="viewer", leaves={}),
    own("PATCH", "map a line", LINE, {"contract_line_id": "{line_prime}"}),
    own("PATCH", "map nothing of a line", LINE, {}, leaves={}),
    own("PATCH", "clear the mapping of a line", LINE, {"contract_line_id": None}),
    own("PATCH", "map a billed line", ROOT + "payment-application-lines/{line_wlocked}", {}, 409, leaves={}),
    own("PATCH", "map to a foreign line", LINE, {"contract_line_id": "{line_far}"}, 422, leaves={}),
    own("PATCH", "map an unknown line", ROOT + "payment-application-lines/" + UNKNOWN, {}, 404, leaves={}),
    own("PATCH", "map a line twice", LINE, {"contract_line_id": "{line_prime}"}, again=200),
    own("PATCH", "map a line at once", LINE, {"contract_line_id": "{line_prime}"}, together=3, statuses=(200,)),
    own("PATCH", "map a line without the right", LINE, {}, 403, who="viewer", leaves={}),
    # Changes of a subcontract.
    own("POST", "a new change", CHANGES, NEW_CHANGE, 201, leaves=one("INSERT", "change")),
    own(
        "POST",
        "a change with all of it",
        CHANGES,
        NEW_CHANGE
        | LINKED
        | {
            "description": "d",
            "back_to_back": False,
            "owner_amount": "9",
            "markup_pct": "2.5",
            "time_impact_days": -3,
            "owner_time_days": 4,
        },
        201,
    ),
    own("POST", "a first change under the client's", CHANGES, NEW_CHANGE | LINKED, 201),
    own(
        "POST",
        "a change under a change order",
        CHANGES,
        NEW_CHANGE | {"owner_change_type": "change_order", "owner_change_id": "{co}"},
        201,
    ),
    own(
        "POST", "a change under a change of nothing", CHANGES, NEW_CHANGE | LINKED | {"owner_change_id": "{zero}"}, 201
    ),
    own("POST", "half a link", CHANGES, NEW_CHANGE | {"owner_change_id": "{vo}"}, 422, leaves={}),
    own(
        "POST",
        "a link to another project",
        CHANGES,
        NEW_CHANGE | LINKED | {"owner_change_id": "{vo_far}"},
        422,
        leaves={},
    ),
    own(
        "POST", "a change of a closed agreement", CHANGES, NEW_CHANGE | {"agreement_id": "{ag_wclosed}"}, 409, leaves={}
    ),
    own("POST", "a change of an unknown agreement", CHANGES, NEW_CHANGE | {"agreement_id": UNKNOWN}, 404, leaves={}),
    own("POST", "a change of a foreign agreement", CHANGES, NEW_CHANGE | {"agreement_id": "{ag_wfar}"}, 404, leaves={}),
    own("POST", "a change of too fine an amount", CHANGES, NEW_CHANGE | {"amount": "1.005"}, 422, by="python"),
    own("POST", "a change of too fine a markup", CHANGES, NEW_CHANGE | {"markup_pct": "1.0005"}, 422, by="python"),
    own("POST", "a change twice", CHANGES, NEW_CHANGE, 201, again=201),
    own(
        "POST",
        "changes at once",
        CHANGES,
        NEW_CHANGE,
        201,
        alone=(201,) * 3,
        leaves={"INSERT oe_subcontractors_change": 3},
    ),
    own("POST", "a new change without the right", CHANGES, NEW_CHANGE, 403, who="viewer", leaves={}),
    own("POST", "pass a change down", SPAWN, SPAWNED, 201, leaves=one("INSERT", "change")),
    own(
        "POST",
        "pass a change down to two",
        SPAWN,
        {
            **LINKED,
            "lines": [
                {"agreement_id": "{ag_ww}", "owner_share": "333.33", "markup_pct": "12.5", "title": "t"},
                {"agreement_id": "{ag_wempty}", "amount": "1", "back_to_back": False},
            ],
        },
        201,
        leaves={"INSERT oe_subcontractors_change": 2},
    ),
    own(
        "POST",
        "pass down without a share",
        SPAWN,
        {**LINKED, "lines": [{"agreement_id": "{ag_ww}"}] * 2},
        422,
        leaves={},
    ),
    own(
        "POST",
        "pass down to a closed agreement",
        SPAWN,
        {
            **LINKED,
            "lines": [{"agreement_id": "{ag_ww}", "amount": "1"}, {"agreement_id": "{ag_wclosed}", "amount": "1"}],
        },
        409,
        leaves={},
    ),
    own("POST", "pass down an unknown change", SPAWN, SPAWNED | {"owner_change_id": UNKNOWN}, 404, leaves={}),
    own(
        "POST",
        "pass down to a foreign agreement",
        SPAWN,
        {**LINKED, "lines": [{"agreement_id": "{ag_wfar}"}]},
        404,
        leaves={},
    ),
    own(
        "POST",
        "pass down a share of too many places",
        SPAWN,
        {**LINKED, "lines": [{"agreement_id": "{ag_ww}", "owner_share": "1.005"}]},
        422,
        by="python",
    ),
    own("POST", "pass a change down twice", SPAWN, SPAWNED, 201, again=201),
    own(
        "POST",
        "pass down at once",
        SPAWN,
        SPAWNED,
        201,
        alone=(201,) * 3,
        leaves={"INSERT oe_subcontractors_change": 3},
    ),
    own("POST", "pass down without the right", SPAWN, SPAWNED, 403, who="viewer", leaves={}),
    own(
        "PATCH",
        "change all of a change",
        CHANGE,
        LINKED
        | {
            "title": " T ",
            "description": "d",
            "amount": "7.5",
            "back_to_back": False,
            "owner_amount": "9",
            "markup_pct": "2",
            "time_impact_days": 1,
            "owner_time_days": None,
        },
    ),
    own("PATCH", "a new markup prices the change", CHANGE, {"markup_pct": "12.345"}, check=is_(amount="438.28")),
    own("PATCH", "a new client amount prices the change", CHANGE, {"owner_amount": "100.05"}),
    own("PATCH", "no client amount, no price", CHANGE, {"owner_amount": None}, check=is_(amount="450.00")),
    own("PATCH", "a change as it is", CHANGE, {"title": "draft", "amount": "450"}, leaves={}),
    own("PATCH", "change nothing of a change", CHANGE, {}, leaves={}),
    own("PATCH", "nulls that are skipped", CHANGE, {"markup_pct": None, "time_impact_days": None}),
    own("PATCH", "half a link on an edit", CHANGE, {"owner_change_type": "change_order"}, 422, leaves={}),
    own("PATCH", "edit an approved change", CHANGES + "{chg_ok}", {"title": "x"}, 409, leaves={}),
    own("PATCH", "edit an unknown change", CHANGES + UNKNOWN, {}, 404, leaves={}),
    own("PATCH", "edit a change of a stranger", CHANGE, {}, 404, who="stranger", leaves={}),
    own("PATCH", "edit a change to too fine an amount", CHANGE, {"owner_amount": "1.005"}, 422, by="python"),
    own("PATCH", "edit a change twice", CHANGE, {"title": "x"}, again=200),
    own("PATCH", "edit a change at once", CHANGE, {"title": "x"}, together=3, statuses=(200,)),
    own("PATCH", "edit a change without the right", CHANGE, {}, 403, who="viewer", leaves={}),
    own("POST", "bill a change", BILL, {"application_id": "{pa_wfree}"}, leaves=one("UPDATE", "change")),
    own("POST", "bill a change twice", BILL, {"application_id": "{pa_wfree}"}, again=200),
    own("POST", "bill a change at once", BILL, {"application_id": "{pa_wfree}"}, together=3, statuses=(200,)),
    own(
        "POST",
        "bill it as billed",
        CHANGES + "{chg_billed}/mark-billed/",
        {"application_id": "{pa_wlocked}"},
        leaves={},
    ),
    own(
        "POST",
        "bill it elsewhere",
        CHANGES + "{chg_billed}/mark-billed/",
        {"application_id": "{pa_wfree}"},
        409,
        leaves={},
    ),
    own(
        "POST",
        "bill a draft change",
        CHANGES + "{chg_draft}/mark-billed/",
        {"application_id": "{pa_wfree}"},
        409,
        leaves={},
    ),
    own("POST", "bill on another agreement", BILL, {"application_id": "{pa_shared}"}, 422, leaves={}),
    own(
        "POST",
        "bill an unknown change",
        CHANGES + UNKNOWN + "/mark-billed/",
        {"application_id": UNKNOWN},
        404,
        leaves={},
    ),
    own("POST", "bill without the right", BILL, {"application_id": "{pa_wfree}"}, 403, who="ann", leaves={}),
]
CASES += MORE_WRITES

# What other modules hear of.
DELIVERY = "oe_integrations_delivery"
BLOCK, UNBLOCK = SUBS + "{firm_writes}/block", SUBS + "{firm_writes}/unblock"
TAKEN = PAYMENTS + "{taken_own}/exclude-from-claim"
BODY |= {"POST " + BLOCK: {"reason": "unpaid levy"}}
#: Python takes a submitted application through the review in a step of its own.
IN_STEPS = {f"POST {PREQUALS}{{prequal_id}}/approve"}


def heard(events: int) -> dict[str, int]:
    """The deliveries of the webhook that the events of a change leave."""
    return {f"INSERT {DELIVERY}": events, f"UPDATE {DELIVERY}": events}


def state(name: str, action: str) -> str:
    return f"{PREQUALS}{{prequal_{name}}}/{action}"


def decided(action: str, status: str, events: int) -> list[Case]:
    """A decision on a prequalification, from every state."""
    left = one("UPDATE", "prequalification") | one("UPDATE", "subcontractor") | {"INSERT oe_activity_log": 1}
    # Only the end counts here, and a delivery that is written and then sent is one new row.
    left |= {f"INSERT {DELIVERY}": events} if events else {}
    answer = is_(status=status, decision_notes=None)
    odd = "?notes=%20Gepr%C3%BCft%20%F0%9F%91%B7%20"
    return [
        post(f"{action} one that is submitted", state("submitted", action), check=answer, leaves=left),
        post(f"{action} one under review", state("under_review", action), check=answer, leaves=left),
        post(f"{action} with notes", state("under_review", action) + odd, check=is_(decision_notes=" Geprüft 👷 ")),
        post(f"{action} with empty notes", state("submitted", action) + "?notes=", check=is_(decision_notes="")),
        *(
            post(f"{action} one that is {name}", state(name, action), expect=400, leaves={})
            for name in ("draft", "approved", "rejected")
        ),
        post(f"{action} a draft, German", state("draft", action), expect=400, headers=GERMAN, leaves={}),
        post(f"{action} twice", state("submitted", action), again=400),
        post(f"{action} at once", state("submitted", action), together=3, statuses=(200, 400), python_repeats=True),
        post(f"{action} an unknown one", f"{PREQUALS}{UNKNOWN}/{action}", expect=404, by="python"),
        post(f"{action} without the right", state("submitted", action), expect=403, who="ann", leaves={}),
    ]


CASES += [
    # Prequalification.
    post(
        "submit a prequalification",
        state("draft", "submit"),
        check=is_(status="submitted"),
        leaves=one("UPDATE", "prequalification") | heard(1),
    ),
    post("submit one that had a decision", f"{PREQUALS}{PREQUAL}/submit", check=is_(status="submitted")),
    *(
        post(f"submit one that is {name}", state(name, "submit"), expect=400, leaves={})
        for name in ("submitted", "under_review", "approved", "rejected")
    ),
    post("submit an approved one, German", state("approved", "submit"), expect=400, headers=GERMAN, leaves={}),
    post("submit twice", state("draft", "submit"), again=400),
    post("submit at once", state("draft", "submit"), together=3, statuses=(200, 400), python_repeats=True),
    post("submit an unknown one", f"{PREQUALS}{UNKNOWN}/submit", expect=404, by="python"),
    post("submit without the right", state("draft", "submit"), expect=403, who="viewer", leaves={}),
    *decided("approve", "approved", 1),
    *decided("reject", "rejected", 0),
    # The block on a firm.
    post(
        "block a firm",
        BLOCK,
        {"reason": "  Zahlt nicht, geprüft 👷 "},
        check=is_(is_blocked=True, blocked_reason="Zahlt nicht, geprüft 👷"),
        leaves=one("UPDATE", "subcontractor") | heard(1),
    ),
    post("block a blocked firm", SUBS + "{firm_barred}/block", {"reason": "x"}, check=is_(blocked_reason="x")),
    post("block a firm twice", BLOCK, {"reason": "x"}, again=200),
    post("block a firm at once", BLOCK, {"reason": "x"}, together=3, statuses=(200,)),
    post("block with the longest reason", BLOCK, {"reason": "x" * 2000}),
    post("block with too long a reason", BLOCK, {"reason": "x" * 2001}, 422, by="python"),
    post("block with a reason of two lines", BLOCK, {"reason": "a\r\nb"}, by="python"),
    post("block with an empty reason", BLOCK, {"reason": "  "}, 422, by="python"),
    post("block with a reason that is null", BLOCK, {"reason": None}, 422, by="python"),
    post("block without a reason", BLOCK, {}, 422, by="python"),
    post("block an unknown firm", SUBS + UNKNOWN + "/block", {"reason": "x"}, 404, leaves={}),
    post("block an unknown firm, German", SUBS + UNKNOWN + "/block", {"reason": "x"}, 404, headers=GERMAN, leaves={}),
    post("block a firm without the right", BLOCK, {"reason": "x"}, 403, who="ann", leaves={}),
    post(
        "unblock a firm",
        SUBS + "{firm_barred}/unblock",
        check=is_(is_blocked=False, blocked_reason=None),
        leaves=one("UPDATE", "subcontractor") | heard(1),
    ),
    post("unblock a free firm", UNBLOCK, leaves=one("UPDATE", "subcontractor") | heard(1)),
    post("unblock a firm twice", SUBS + "{firm_barred}/unblock", again=200),
    post("unblock a firm at once", SUBS + "{firm_barred}/unblock", together=3, statuses=(200,)),
    post("unblock an unknown firm", SUBS + UNKNOWN + "/unblock", expect=404, leaves={}),
    post("unblock an unknown firm, German", SUBS + UNKNOWN + "/unblock", expect=404, headers=GERMAN, leaves={}),
    post("unblock a firm without the right", UNBLOCK, expect=403, who="ann", leaves={}),
    # A pay application out of its claim.
    post("exclude an application of no claim", PAYMENTS + "{pa_shared}/exclude-from-claim", leaves={}),
    own(
        "POST",
        "exclude an application",
        TAKEN,
        check=is_(progress_claim_id=None),
        leaves=one("UPDATE", "payment_application") | heard(1),
    ),
    own(
        "POST", "exclude an application twice", TAKEN, again=200, leaves=one("UPDATE", "payment_application") | heard(1)
    ),
    own("POST", "exclude an application at once", TAKEN, together=3, statuses=(200,), python_repeats=True),
    own("POST", "exclude from an approved claim", PAYMENTS + "{pa_wlocked}/exclude-from-claim", None, 409, leaves={}),
    own(
        "POST",
        "exclude from an approved claim, German",
        PAYMENTS + "{pa_wlocked}/exclude-from-claim",
        None,
        409,
        headers=GERMAN,
        leaves={},
    ),
    own("POST", "exclude a foreign application", PAYMENTS + "{taken_foreign}/exclude-from-claim", None, 404, leaves={}),
    own("POST", "exclude an unknown application", f"{PAYMENTS}{UNKNOWN}/exclude-from-claim", None, 404, leaves={}),
    own("POST", "exclude without the right", TAKEN, None, 403, who="viewer", leaves={}),
]

STEP = ROOT + "changes/{sc_shared_2}/%s/"
SUBMITTED, REJECTED = ROOT + "changes/{sc_submitted}/%s/", ROOT + "changes/{sc_rejected}/%s/"
FOREIGN_STEP = ROOT + "changes/{sc_foreign_2}/submit/"
PACKAGES = ROOT + "work-packages/"
PACKAGE = {
    "agreement_id": "{ag_shared}",
    "name": " Roof ",
    "planned_value": "100",
    "status": "in_progress",
}
CHANGED = one("UPDATE", "change")

CASES += [
    post("submit a change of somebody else", FOREIGN_STEP, None, 404, leaves={}),
    post(
        "submit a change without the right",
        STEP % "submit",
        None,
        403,
        who="viewer",
        leaves={},
    ),
    post("submit no change", ROOT + f"changes/{UNKNOWN}/submit/", None, 404, by="python"),
    post("reject a draft", STEP % "reject", {}, 409, leaves={}),
    post("submit a change", STEP % "submit", leaves=CHANGED),
    post("submit a change twice", STEP % "submit", again=409, leaves=CHANGED),
    post("reject a change", SUBMITTED % "reject", {"note": "zu teuer"}, leaves=CHANGED),
    post("reject without a body", SUBMITTED % "reject", by="python"),
    post("withdraw a submitted change", SUBMITTED % "withdraw", leaves=CHANGED),
    post("withdraw a rejected change", REJECTED % "withdraw", None, 409, leaves={}),
    post("a work package", PACKAGES, PACKAGE, 201, leaves=one("INSERT", "work_package")),
    post(
        "a bare work package",
        PACKAGES,
        {"agreement_id": "{ag_shared}", "name": "n"},
        201,
    ),
    post(
        "a work package of somebody else",
        PACKAGES,
        {**PACKAGE, "agreement_id": "{ag_foreign}"},
        404,
        leaves={},
    ),
    post(
        "a work package, no agreement",
        PACKAGES,
        {**PACKAGE, "agreement_id": UNKNOWN},
        404,
        by="python",
    ),
    post(
        "a work package below zero",
        PACKAGES,
        {**PACKAGE, "planned_value": "-1"},
        422,
        by="python",
    ),
    post(
        "a work package without the right",
        PACKAGES,
        PACKAGE,
        403,
        who="viewer",
        leaves={},
    ),
]
CHAIN = ROOT + "changes/by-owner-change/{}"
CASES += [
    Case("the chain of a variation order", CHAIN.format("variation_order/{vo}"), who="lead"),
    Case("the chain of a variation of nothing", CHAIN.format("variation_order/{zero}"), who="lead"),
    Case("the chain of a change order", CHAIN.format("change_order/{co}"), who="lead"),
    Case(
        "the chain of a change of somebody else", CHAIN.format("variation_order/{vo_far}"), who="stranger", expect=404
    ),
    Case("the chain of another kind", CHAIN.format("letter/{vo}"), expect=404, by="python"),
    Case("the chain of an unknown order", CHAIN.format(f"change_order/{FIRM}"), expect=404, by="python"),
]

GRID = PAYMENTS + "{}/valuation-grid"
CASES += [
    Case("the valuation grid of an application", GRID.format("{pa_wfree}"), who="lead"),
    Case("the valuation grid of a locked application", GRID.format("{pa_wlocked}"), who="lead"),
    Case("the valuation grid of a stranger", GRID.format("{pa_wfree}"), who="stranger", expect=404),
    Case("the valuation grid of no application", GRID.format(FIRM), expect=404, by="python"),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a new prequalification", "answers"),
]
# What is billed, what is held back of it, and how a firm did.
RELEASE = ROOT + "retention/release"
SENT = PAYMENTS + "{bill_sent}"
APPROVE, REJECT = SENT + "/approve-foreman", SENT + "/reject"
READY = PAYMENTS + "{bill_ready}"
FINANCE = READY + "/approve-finance"
PAY = PAYMENTS + "{}/mark-paid"


SCORES = {"quality_score": "80", "hse_score": "90.5", "schedule_score": 70, "cost_score": "60.25"}
RATING = {"subcontractor_id": "{firm_bills}", "period": "2026-05"}
MEASURED = ROOT + "payment-application-lines/{measured_sent}/quantities"
COMPUTE = SUBS + "{firm_bills}/ratings/compute"
FREED = {"agreement_id": "{ag_bills}", "amount": "10", "reason": " Handover "}
CLAIMED = {"agreement_id": "{ag_bills}", "gross_amount": "100.1"}
FULL_CLAIM = CLAIMED | {
    "application_number": " A-7 ",
    "period_start": "2026-04-01",
    "period_end": "2026-04-30",
    "currency": "chf",
    "overage_reason": " More rock, geprüft 👷 ",
    "lines": [
        {"work_package_id": "{wp_bills}", "this_period_percent": "12.5", "claimed_amount": "1"},
        {"work_package_id": "{wp_bills}", "claimed_amount": "0.005", "contract_line_id": "{line_prime}"},
    ],
}
BODY |= {
    "POST " + RELEASE: FREED,
    "POST " + PAYMENTS: CLAIMED,
    "PATCH " + MEASURED: {"certified_qty": "8"},
    "PATCH " + SENT: {"gross_amount": "150"},
    "POST " + RATINGS: {"data": RATING},
}
BASE |= {"POST " + REJECT: REJECT + "?reason=late", "POST " + COMPUTE: COMPUTE + "?period=2026-01"}


def claim(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    return own("POST", f"claim {name}", PAYMENTS, body, expect, **how)


def edit(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return own("PATCH", f"edit a claim, {name}", SENT, body, expect, **how)


MEASURED_THRICE = one("UPDATE", "payment_application_line") | {"INSERT oe_activity_log": 3}


def measure(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return own("PATCH", f"measure {name}", MEASURED, body, expect, **how)


def free(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    return own("POST", f"release {name}", RELEASE, FREED | body, expect, **how)


def rate(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    return post(f"rate {name}", RATINGS, body, expect, **how)


CLAIM_LEFT = one("INSERT", "payment_application") | one("INSERT", "retention_ledger") | heard(1)
EDIT_LEFT = one("UPDATE", "payment_application")
RATED = one("INSERT", "rating") | one("UPDATE", "subcontractor")
RATED_AGAIN = one("UPDATE", "rating") | one("UPDATE", "subcontractor")

CASES += [
    # A new pay application.
    claim("an amount", CLAIMED, check=is_(application_number="PA-0007", currency="EUR"), leaves=CLAIM_LEFT),
    claim(
        "with everything",
        FULL_CLAIM,
        check=is_(application_number="A-7", currency="CHF"),
        leaves=CLAIM_LEFT | {"INSERT oe_subcontractors_payment_application_line": 2},
    ),
    claim("a round amount", CLAIMED | {"gross_amount": 100}),
    claim("with half a cent", CLAIMED | {"gross_amount": "0.105"}),
    claim("a cent above the value", CLAIMED | {"gross_amount": "500.01"}),
    claim("two cents above the value", CLAIMED | {"gross_amount": "500.02"}, 422, by="python"),
    claim("two cents above, German", CLAIMED | {"gross_amount": "500.02"}, 422, headers=GERMAN, by="python"),
    claim("nothing", CLAIMED | {"gross_amount": 0}, 422, leaves={}),
    claim("less than nothing", CLAIMED | {"gross_amount": -1}, 422, by="python"),
    claim("on a draft", CLAIMED | {"agreement_id": "{ag_wempty}"}, 409, leaves={}),
    claim("for a barred firm", CLAIMED | {"agreement_id": "{ag_barred}"}, 409, leaves={}),
    claim("without certificates", CLAIMED | {"agreement_id": "{ag_ww}"}, 409, leaves={}),
    claim("a package of another", CLAIMED | {"lines": [{"work_package_id": "{wp_waits}"}]}, 422, leaves={}),
    claim(
        "on a line of another project",
        CLAIMED | {"lines": [{"work_package_id": "{wp_bills}", "contract_line_id": "{line_far}"}]},
        422,
        by="python",
    ),
    claim(
        "too large a share",
        CLAIMED | {"lines": [{"work_package_id": "{wp_bills}", "this_period_percent": 1001}]},
        422,
        by="python",
    ),
    claim("in no currency", CLAIMED | {"currency": "E1"}, 422, by="python"),
    claim("without an agreement", {"gross_amount": "1"}, 422, by="python"),
    claim("on an unknown agreement", CLAIMED | {"agreement_id": UNKNOWN}, 404, by="python"),
    claim("on a foreign agreement", CLAIMED | {"agreement_id": "{ag_wfar}"}, 404, leaves={}),
    claim("without the right", CLAIMED, 403, who="viewer", leaves={}),
    claim("twice", CLAIMED, again=201),
    # A pay application that is changed.
    edit("the amount", {"gross_amount": "150.1"}, leaves=EDIT_LEFT | one("UPDATE", "retention_ledger")),
    edit("the rest", {"period_start": "2026-04-01", "period_end": None, "currency": "usd"}, leaves=EDIT_LEFT),
    edit("a reason", {"rejection_reason": " ü 👷 "}, check=is_(rejection_reason="ü 👷"), leaves=EDIT_LEFT),
    edit("a reason of two lines", {"rejection_reason": "a\r\nb"}, by="python"),
    edit("nothing", {}, leaves={}),
    edit("up to the value", {"gross_amount": "500.01"}),
    edit("beyond the value", {"gross_amount": "500.02"}, 422, by="python"),
    edit("to nothing", {"gross_amount": "0"}, 422, leaves={}),
    edit("in no currency", {"currency": "e1"}, 422, by="python"),
    own("PATCH", "edit an approved application", PAYMENTS + "{bill_done}", {"currency": "USD"}, 409, leaves={}),
    own("PATCH", "edit one on an approved claim", PAYMENTS + "{bill_locked}", {"currency": "USD"}, 409, leaves={}),
    own("PATCH", "edit an unknown application", PAYMENTS + UNKNOWN, {"currency": "USD"}, 404, leaves={}),
    own("PATCH", "edit a foreign application", PAYMENTS + "{taken_foreign}", {"currency": "USD"}, 404, leaves={}),
    edit("without the right", {"currency": "USD"}, 403, who="viewer", leaves={}),
    # The quantities of a line.
    measure(
        "all three",
        {"certified_qty": 7, "claimed_qty": "12.5", "assessed_qty": 7.25},
        check=is_(claimed_qty="12.5", certified_qty="7", findings=[]),
        leaves=one("UPDATE", "payment_application_line") | {"INSERT oe_activity_log": 1},
    ),
    measure("to the last decimal", {"certified_qty": "7.00005"}),
    measure("nothing", {}, leaves={}),
    measure("with a null", {"claimed_qty": None}, leaves={}),
    measure("above what was claimed", {"assessed_qty": "10.0001"}, by="python"),
    measure("above what was assessed", {"certified_qty": "9"}, by="python"),
    measure("below nothing", {"certified_qty": -1}, 422, by="python"),
    measure("twice", {"certified_qty": "8"}, again=200),
    measure("at once", {"certified_qty": "8"}, alone=(200, 200, 200), leaves=MEASURED_THRICE),
    measure("without the right", {"certified_qty": "8"}, 403, who="viewer", leaves={}),
    *(
        own("PATCH", f"measure {what}", f"{ROOT}payment-application-lines/{line}/quantities", {}, expect, leaves={})
        for what, line, expect in (
            ("an approved line", "{measured_done}", 409),
            ("an unknown line", UNKNOWN, 404),
            ("a foreign line", "{line_wfar}", 404),
        )
    ),
    # The approval on site.
    own("POST", "approve an application", APPROVE, check=is_(status="foreman_approved"), leaves=EDIT_LEFT),
    own("POST", "approve an application twice", APPROVE, again=400),
    own("POST", "approve an application at once", APPROVE, together=3, statuses=(200, 400), python_repeats=True),
    own("POST", "approve a paid one", PAYMENTS + "{bill_paid}/approve-foreman", None, 400, leaves={}),
    own("POST", "approve an unknown one", f"{PAYMENTS}{UNKNOWN}/approve-foreman", None, 404, leaves={}),
    own("POST", "approve a foreign one", PAYMENTS + "{taken_foreign}/approve-foreman", None, 404, leaves={}),
    own("POST", "approve without the right", APPROVE, None, 403, who="viewer", leaves={}),
    # The refusal.
    own(
        "POST",
        "reject an application",
        REJECT + "?reason=%20zu%20sp%C3%A4t%20",
        check=is_(status="rejected", rejection_reason=" zu spät "),
        leaves=EDIT_LEFT | one("UPDATE", "retention_ledger"),
    ),
    own("POST", "reject an application twice", REJECT + "?reason=x", again=409),
    own("POST", "reject with the longest reason", REJECT + "?reason=" + "x" * 255),
    own("POST", "reject with too long a reason", REJECT + "?reason=" + "x" * 256, None, 422, by="python"),
    own("POST", "reject without a reason", REJECT, None, 422, by="python"),
    own("POST", "reject a rejected one", PAYMENTS + "{bill_over}/reject?reason=x", None, 409, leaves={}),
    own("POST", "reject a paid one", PAYMENTS + "{bill_paid}/reject?reason=x", None, 409, leaves={}),
    own("POST", "reject one on an approved claim", PAYMENTS + "{bill_locked}/reject?reason=x", None, 409, leaves={}),
    own("POST", "reject one whose payable is gone", PAYMENTS + "{bill_owed}/reject?reason=x"),
    own("POST", "reject with a draft payable", PAYMENTS + "{bill_drafted}/reject?reason=x"),
    own("POST", "reject with an approved payable", PAYMENTS + "{bill_agreed}/reject?reason=x"),
    own("POST", "reject with a cancelled payable", PAYMENTS + "{bill_dropped}/reject?reason=x"),
    own("POST", "reject with a paid payable", PAYMENTS + "{bill_settled}/reject?reason=x", None, 409, leaves={}),
    own(
        "POST",
        "reject with a part paid payable",
        PAYMENTS + "{bill_begun}/reject?reason=x",
        None,
        409,
        leaves={},
    ),
    # The approval of finance.
    own("POST", "finance approves as claimed", FINANCE, {}),
    own(
        "POST",
        "finance approves a lower line",
        FINANCE,
        {"lines": [{"line_id": "{measured_ready}", "approved_amount": "100.5"}]},
        check=is_(approved_gross_amount="150.50"),
    ),
    own(
        "POST",
        "finance approves in another currency",
        PAYMENTS + "{bill_franc}/approve-finance",
        {},
    ),
    *(
        own("POST", f"finance approval, {what}", FINANCE, body, expect, leaves={})
        for what, body, expect in (
            (
                "a line above its claim",
                {"lines": [{"line_id": "{measured_ready}", "approved_amount": "150.01"}]},
                422,
            ),
            ("a line of another one", {"lines": [{"line_id": "{measured_done}", "approved_amount": "1"}]}, 422),
            ("a line twice", {"lines": [{"line_id": "{measured_ready}", "approved_amount": "1"}] * 2}, 422),
        )
    ),
    own(
        "POST",
        "finance approval without a signed waiver",
        PAYMENTS + "{bill_unsigned}/approve-finance",
        {},
        409,
        leaves={},
    ),
    own("POST", "finance approval too early", SENT + "/approve-finance", {}, 400, leaves={}),
    own("POST", "finance approval of an unknown one", f"{PAYMENTS}{UNKNOWN}/approve-finance", {}, 404, leaves={}),
    own("POST", "finance approval of a foreign one", PAYMENTS + "{taken_foreign}/approve-finance", {}, 404, leaves={}),
    write("POST", "finance approval without the right", FINANCE, {}, 403, who="viewer", leaves={}),
    # The payment.
    own("POST", "pay one without a payable", PAY.format("{due_none}"), check=is_(status="paid")),
    *(
        own("POST", f"pay one whose payable is {what}", PAY.format(f"{{due_{name}}}"), check=is_(status="paid"))
        for what, name in (
            ("a draft", "draft"),
            ("approved", "approved"),
            ("paid in part", "part"),
            ("paid", "paid"),
        )
    ),
    own("POST", "pay one whose payable is cancelled", PAY.format("{due_cancelled}"), by="python"),
    own("POST", "pay one without a signed waiver", PAY.format("{due_unsigned}"), None, 409, leaves={}),
    own("POST", "pay one too early", SENT + "/mark-paid", None, 400, leaves={}),
    own("POST", "pay one twice", PAY.format("{due_draft}"), again=400),
    own("POST", "pay one at once", PAY.format("{due_draft}"), together=3, statuses=(200, 400), python_repeats=True),
    own("POST", "pay an unknown one", PAY.format(UNKNOWN), None, 404, leaves={}),
    own("POST", "pay a foreign one", PAY.format("{taken_foreign}"), None, 404, leaves={}),
    own("POST", "pay without the right", PAY.format("{due_draft}"), None, 403, who="viewer", leaves={}),
    own("POST", "reject an unknown one", f"{PAYMENTS}{UNKNOWN}/reject?reason=x", None, 404, leaves={}),
    own("POST", "reject a foreign one", PAYMENTS + "{taken_foreign}/reject?reason=x", None, 404, leaves={}),
    own("POST", "reject without the right", REJECT + "?reason=x", None, 403, who="viewer", leaves={}),
    # Retention that is released.
    free(
        "all of it",
        {},
        check=is_(accrued_amount="0", released_amount="10", release_reason="Handover", warnings=[]),
        leaves=one("INSERT", "retention_ledger") | heard(1),
    ),
    free("without a waiver", {"agreement_id": "{ag_waits}"}, check=is_(warnings=["no_final_lien_waiver"])),
    free("half a cent", {"amount": "0.005"}),
    free("too much", {"amount": "10.01"}, 409, leaves={}),
    free("where nothing is held", {"agreement_id": "{ag_ww}"}, 409, leaves={}),
    free("nothing", {"amount": 0}, 422, by="python"),
    free("without a reason", {"reason": " "}, 422, by="python"),
    free("for two lines of reason", {"reason": "a\nb"}, by="python"),
    free("for an unknown agreement", {"agreement_id": UNKNOWN}, 404, by="python"),
    free("for a foreign agreement", {"agreement_id": "{ag_wfar}"}, 404, leaves={}),
    free("twice", {}, again=409),
    free("at once", {}, together=3, statuses=(201, 409), python_repeats=True),
    free("without the right", {}, 403, who="ann", leaves={}),
    # A rating.
    rate("by scores", {"data": RATING | SCORES | {"basis": {"by": "ü"}}}, leaves=RATED),
    rate("with nothing", {"data": RATING}, leaves=RATED),
    rate("a month again", {"data": RATING | SCORES | {"period": "2026-01"}}, leaves=RATED_AGAIN),
    rate("twice", {"data": RATING | SCORES}, again=201),
    rate(
        "by events",
        {
            "data": RATING | {"basis": {"hse_incidents": 9, "more": 1}},
            "events": {"ncr_count": 1, "schedule_deviations_days": 4, "cost_variance_percent": "-1.255"},
        },
        leaves=RATED,
    ),
    rate("by no events", {"data": RATING | SCORES, "events": {}}, leaves=RATED),
    rate("by events in words", {"data": RATING, "events": {"ncr_count": "2"}}, by="python"),
    rate("by direct scores", {"data": RATING, "events": {"direct_scores": {"quality": 50}}}, by="python"),
    rate("by too many events", {"data": RATING, "events": {f"e{i}": i for i in range(51)}}, 422, by="python"),
    rate("above a hundred", {"data": RATING | {"cost_score": "100.01"}}, 422, by="python"),
    rate("no month", {"data": RATING | {"period": "2026-5"}}, 422, by="python"),
    rate("without the wrapping", RATING, 422, by="python"),
    rate("an unknown firm", {"data": RATING | {"subcontractor_id": UNKNOWN}}, 404, leaves={}),
    rate("without the right", {"data": RATING}, 403, who="ann", leaves={}),
    post("compute a rating", COMPUTE + "?period=2026-01", leaves=RATED_AGAIN | heard(1)),
    post("compute a new rating", COMPUTE + "?period=2026-07", leaves=RATED | heard(1)),
    post("compute from words", COMPUTE + "?period=2026-02", by="python"),
    post("compute a rating twice", COMPUTE + "?period=2026-01", again=200),
    post("compute at once", COMPUTE + "?period=2026-08", together=3, statuses=(200,)),
    post("compute no month", COMPUTE + "?period=2026-7", expect=422, by="python"),
    post("compute without a month", COMPUTE, expect=422, by="python"),
    post("compute for an unknown firm", SUBS + UNKNOWN + "/ratings/compute?period=2026-01", expect=404, leaves={}),
    post("compute without the right", COMPUTE + "?period=2026-01", expect=403, who="ann", leaves={}),
]
CASES += changed_rules("subcontract_pay_app", PAYMENTS, method="POST", body=CLAIMED, expect=201, who="lead")

# The record of the first case is in a project only the lead may open.
READERS = dict.fromkeys(
    (
        "PATCH /api/v1/subcontractors/changes/{change_id}",
        "POST /api/v1/subcontractors/changes/{change_id}/mark-billed/",
        "PATCH /api/v1/subcontractors/payment-applications/{payment_id}",
        "PATCH /api/v1/subcontractors/payment-application-lines/{line_id}/quantities",
        "POST /api/v1/subcontractors/payment-applications/{payment_id}/approve-foreman",
        "POST /api/v1/subcontractors/payment-applications/{payment_id}/reject",
        "DELETE /api/v1/subcontractors/agreements/{agreement_id}",
        "POST /api/v1/subcontractors/agreements/{agreement_id}/dismiss-twin/",
        "PUT /api/v1/subcontractors/agreements/{agreement_id}/terms",
        "PATCH /api/v1/subcontractors/work-packages/{wp_id}",
        "PATCH /api/v1/subcontractors/payment-application-lines/{line_id}",
        "GET /api/v1/subcontractors/changes/by-owner-change/{owner_change_type}/{owner_change_id}",
        "GET /api/v1/subcontractors/payment-applications/{payment_id}/valuation-grid",
        "POST /api/v1/subcontractors/changes/",
        "POST /api/v1/subcontractors/changes/from-owner-change/",
        "POST /api/v1/subcontractors/payment-applications/",
        "POST /api/v1/subcontractors/payment-applications/{payment_id}/approve-finance",
        "POST /api/v1/subcontractors/payment-applications/{payment_id}/mark-paid",
        "POST /api/v1/subcontractors/retention/release",
        "POST /api/v1/subcontractors/progress-claims/{claim_id}/rollup/include",
    ),
    Reader(("lead",), refused=404, by="rust"),
)

# Pay applications into a claim of the owner.
INCLUDE = ROOT + "progress-claims/{claim_roll}/rollup/include"
TWO = {"payment_application_ids": ["{roll_second}", "{roll_plain}", "{roll_second}"]}
BODY |= {"POST " + INCLUDE: {"payment_application_ids": ["{roll_plain}"]}}


def rolled(name: str, body: Any, expect: int = 200, path: str = INCLUDE, **how: Any) -> Case:
    how.setdefault(
        "leaves",
        {} if expect >= 400 else one("UPDATE", "payment_application") | heard(1),
    )
    return own("POST", name, path, body, expect, **how)


def only(application: str) -> dict[str, Any]:
    return {"payment_application_ids": [application]}


CASES += [
    rolled("include an application", only("{roll_plain}")),
    rolled(
        "include two, one named twice",
        TWO,
        leaves={"UPDATE oe_subcontractors_payment_application": 2} | heard(2),
    ),
    rolled("include an application twice", only("{roll_plain}"), again=200),
    rolled(
        "include at once",
        only("{roll_plain}"),
        together=3,
        statuses=(200,),
        leaves=one("UPDATE", "payment_application") | {f"INSERT {DELIVERY}": 1},
    ),
    rolled("include a rejected one", only("{roll_turned}"), 409),
    rolled("include a rejected one, German", only("{roll_turned}"), 409, headers=GERMAN),
    rolled("include one of another currency", only("{roll_dollar}"), 422),
    rolled("include one under another prime contract", only("{roll_prime}"), 422),
    rolled("include one of another project", only("{taken_foreign}"), 422),
    rolled("include one of another claim", only("{taken_own}"), 409),
    rolled(
        "include an unknown one",
        {"payment_application_ids": ["{roll_plain}", UNKNOWN]},
        404,
    ),
    rolled(
        "include a good one and a rejected one",
        {"payment_application_ids": ["{roll_plain}", "{roll_turned}"]},
        409,
    ),
    rolled(
        "include into an approved claim",
        only("{roll_plain}"),
        409,
        ROOT + "progress-claims/{claim_w_locked}/rollup/include",
    ),
    rolled(
        "include into an unknown claim",
        only("{roll_plain}"),
        404,
        f"{ROOT}progress-claims/{UNKNOWN}/rollup/include",
    ),
    rolled(
        "include into a foreign claim",
        only("{roll_plain}"),
        404,
        ROOT + "progress-claims/{claim_rollfar}/rollup/include",
    ),
    rolled("include nothing", {"payment_application_ids": []}, 422, by="python"),
    rolled(
        "include too many",
        {"payment_application_ids": [UNKNOWN] * 201},
        422,
        by="python",
    ),
    rolled("include what is no id", only("x"), 422, by="python"),
    rolled("include without a list", {}, 422, by="python"),
    rolled("include without the right", only("{roll_plain}"), 403, who="viewer"),
]


# Insurance, deductions and the search for bidders. The subcontracts are in the project of the own
# company, where no other case of this file looks.
async def insured(world: World, today: date, at: datetime) -> None:
    day = timedelta(days=1)
    lapsed = await firm(world, "lapsed", trade_name="Lapsed & Söhne", trade_categories='["facade"]')
    sound = await firm(world, "sound", trade_categories='["facade", "glazing"]', address='{"city": "Köln"}')
    sent = await firm(world, "sent", trade_categories='["facade"]', address='{"city": ""}')
    await firm(world, "shut", trade_categories='["facade"]', is_blocked=True)
    cover = {"policy_number": "P-1", "coverage_amount": Decimal("2000000.00"), "coverage_currency": "EUR"}
    await paper(world, lapsed, "public_liability", today - 2 * day, is_mandatory=True, **cover)
    await paper(world, lapsed, "public_liability", today - 40 * day, is_mandatory=True)
    await paper(world, lapsed, "motor_vehicle", today + 90 * day, is_mandatory=True, revoked=True)
    await paper(world, lapsed, "own type", today + 90 * day, is_mandatory=True, issue_date=today + 9 * day, **cover)
    await paper(world, lapsed, "cyber_liability", today)
    await paper(world, sound, "insurance", today - 9 * day, is_mandatory=True, **cover)
    await paper(world, sound, "insurance", today + 200 * day, is_mandatory=True, **cover)
    await paper(world, sound, "product_liability", today + 15 * day, issued_by="Insurer")
    await paper(world, sound, "plant_equipment", today + 30 * day)
    await paper(world, sent, "insurance", today + 200 * day, metadata='{"source": "bid_portal"}')
    for name, holder in (("lapsed", lapsed), ("sound", sound), ("sent", sent)):
        world.objects[f"ag_i{name}"] = await world.fill(
            "oe_subcontractors_agreement",
            subcontractor_id=holder,
            project_id=world.projects["company"],
            title=f"insured {name}",
            status="active",
            total_value=Decimal("10000.00"),
            retention_percent=Decimal("5.00"),
            currency="EUR",
            created_at=at,
        )
    for i, (holder, status) in enumerate(
        (("lapsed", "submitted"), ("lapsed", "foreman_approved"), ("lapsed", "draft"), ("sound", "submitted"))
    ):
        world.objects[f"pa_i{i}"] = await world.fill(
            "oe_subcontractors_payment_application",
            agreement_id=world.objects[f"ag_i{holder}"],
            application_number=f"I-{i}",
            status=status,
            currency="EUR",
            gross_amount=Decimal("1000.00"),
            net_amount=Decimal("950.00"),
            approved_gross_amount=Decimal("900.50") if i == 1 else None,
            submitted_at=datetime(2026, 3, 1, 23, 30, tzinfo=UTC) if i == 1 else None,
            paid_at=datetime(2026, 3, 11, 1, 0, tzinfo=UTC) if i == 1 else None,
            created_at=at,
        )
    both = [
        f"expired_mandatory_certificate:public_liability:{today - 2 * day}",
        f"expired_mandatory_certificate:public_liability:{today - 40 * day}",
        "revoked_mandatory_certificate:motor_vehicle",
    ]
    for i, (payment, covered) in enumerate((("pa_i0", both[:1]), ("pa_i1", []), ("pa_i1", both))):
        await world.fill(
            "oe_subcontractors_payment_compliance_override",
            payment_application_id=world.objects[payment],
            subcontractor_id=lapsed,
            reason="Renewal is with the broker",
            covered_reasons=json.dumps(covered),
            overridden_at=at + timedelta(minutes=i),
        )
    terms = await world.fill(
        "oe_subcontractors_subcontract_terms",
        agreement_id=world.objects["ag_ilapsed"],
        retention_cap_percent=Decimal("0.700"),
        payment_discount_percent=Decimal("2.000"),
        payment_discount_days=10,
        payment_discount_agreed=True,
        source="manual",
    )
    for i, levy in enumerate(
        (
            {"rate_percent": Decimal("1.500")},
            {"rate_percent": Decimal("0.333"), "levy_base": "net_after_retention"},
            {"basis": "fixed", "fixed_amount": Decimal("12.50")},
            {"rate_percent": Decimal("0.250"), "applies_at": "final_account"},
        )
    ):
        neutral = {"basis": "percent", "applies_at": "each_invoice", "levy_base": "gross"}
        await world.fill(
            "oe_subcontractors_subcontract_levy",
            terms_id=terms,
            code=f"l{i}",
            name=f"Levy {i}",
            sort_order=i,
            **neutral | levy,
        )
    await world.fill(
        "oe_subcontractors_retention_ledger",
        agreement_id=world.objects["ag_ilapsed"],
        payment_application_id=world.objects["pa_i0"],
        accrued_amount=Decimal("50.00"),
        released_amount=Decimal("10.00"),
    )
    # A project has one place. One of the geo_hub cases keeps its id, which those cases ask for.
    await world.db.execute(
        "INSERT INTO oe_geo_hub_anchor (id, created_at, updated_at, project_id, lat, lon, alt, epsg_code, metadata) "
        "VALUES ($1, now(), now(), $2, $3, $4, 0, 4326, '{}') "
        "ON CONFLICT (project_id) DO UPDATE SET lat = excluded.lat, lon = excluded.lon",
        str(uuid.uuid4()),
        world.projects["company"],
        Decimal("48.1374300"),
        Decimal("11.5754900"),
    )
    for holder, lat, lon in ((lapsed, "48.2000000", "11.6000000"), (sound, "50.9375300", "6.9602800")):
        await world.add(
            "oe_subcontractors_firm_location",
            subcontractor_id=holder,
            lat=Decimal(lat),
            lon=Decimal(lon),
            source="manual",
        )
    await world.add("oe_subcontractors_favourite", subcontractor_id=sent, trade="facade")


STATUS = ROOT + "subcontractors/{firm_@}/insurance-status"
CHECK = PAYMENTS + "{pa_@}/insurance-check"
BOARD = ROOT + "insurance/project/{company}"
DEDUCTIONS = AGREEMENTS + "{ag_@}/deductions"
SEARCH = ROOT + "bidder-search"
FACADE = SEARCH + "?project_id={company}&trade=facade"


def asked(name: str, path: str, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, **{"who": "lead", "expect": expect, **how})


def of(path: str, name: str) -> str:
    return path.replace("@", name)


def ids(*names: str) -> object:
    return lambda body: [row["legal_name"] for row in body["items"]] == [f"{name} firm" for name in names]


async def no_country(world: World) -> None:
    await world.db.execute("UPDATE oe_projects_project SET country_code = NULL WHERE id = $1", world.projects["mine"])


CASES += [
    asked(
        "insurance of a firm that lacks it",
        of(STATUS, "lapsed"),
        check=lambda b: (
            b["status"] == "non_compliant"
            and b["payment_blocked"]
            and len(b["reasons"]) == 3
            and len(b["findings"]) == 6
        ),
    ),
    asked("insurance findings, German", of(STATUS, "lapsed"), headers=GERMAN),
    asked("insurance that ends soon", of(STATUS, "sound"), check=is_(status="expiring", payment_blocked=False)),
    asked("insurance nobody has verified", of(STATUS, "sent"), check=is_(status="awaiting_review")),
    asked("insurance of a firm without papers", of(STATUS, "bare"), check=is_(status="compliant", findings=[])),
    asked("insurance of an unknown firm", of(STATUS, "none"), check=is_(status="compliant", certificates=[])),
    asked("insurance of what is no firm", ROOT + "subcontractors/x/insurance-status", 400, by="python"),
    asked("insurance of a firm, no permission", of(STATUS, "lapsed"), 403, who="nobody"),
    *changed_rules("subcontractor_insurance", of(STATUS, "lapsed"), who="lead"),
    asked("payment held by insurance", of(CHECK, "i0"), check=is_(blocked=True, overridden=False)),
    asked("payment released by a manager", of(CHECK, "i1"), check=is_(blocked=False, overridden=True)),
    asked("payment insurance holds not", of(CHECK, "i3"), check=is_(blocked=False, reasons=[], override=None)),
    *paid("payment insurance", ROOT + "payment-applications/@/insurance-check", missing=404),
    asked(
        "insurance of a project",
        BOARD,
        check=lambda b: (
            b["counts"] == {"compliant": 0, "expiring": 1, "awaiting_review": 1, "non_compliant": 1}
            and [row["blocked"] for row in b["gated_payments"]] == [True, False]
        ),
    ),
    asked(
        "deductions of an application",
        of(DEDUCTIONS, "ilapsed") + "?payment_application_id={pa_i1}",
        check=is_(work_value="900.50", retention_amount="30.00", retention_capped=True, discount_applies=True),
    ),
    asked(
        "deductions, its own retention left out",
        of(DEDUCTIONS, "ilapsed") + "?payment_application_id={pa_i0}",
        check=is_(retention_amount="50.00", retention_capped=False, discount_due_date=None),
    ),
    asked(
        "deductions of a final account",
        of(DEDUCTIONS, "ilapsed") + "?work_value=1234.565&final_account=true&invoice_date=2026-01-25",
        check=lambda b: (
            b["work_value"] == "1234.57"
            and len(b["levies"]) == 4
            and b["discount_due_date"] == "2026-02-04"
            and b["discount_applies"] is None
        ),
    ),
    asked(
        "deductions, paid too late",
        of(DEDUCTIONS, "ilapsed") + "?work_value=100&invoice_date=2026-01-01&paid_on=2026-01-12",
        check=is_(discount_applies=False),
    ),
    asked("deductions of nothing", of(DEDUCTIONS, "ilapsed"), check=is_(work_value="0.00")),
    asked(
        "deductions without terms",
        of(DEDUCTIONS, "isound") + "?work_value=1000",
        check=is_(levies=[], levies_total="0", payable="950.00"),
    ),
    asked("deductions, German", of(DEDUCTIONS, "isound") + "?work_value=1000", headers=GERMAN),
    asked("deductions below nothing", of(DEDUCTIONS, "isound") + "?work_value=-1", 422, by="python"),
    asked("deductions of too much", of(DEDUCTIONS, "isound") + "?work_value=1000000000000001", 422, by="python"),
    asked("deductions, a day that is none", of(DEDUCTIONS, "isound") + "?paid_on=x", 422, by="python"),
    asked(
        "deductions of an application of another",
        of(DEDUCTIONS, "isound") + "?payment_application_id={pa_i0}",
        404,
        by="python",
    ),
    *guarded("deductions", AGREEMENTS + "@/deductions?work_value=10.005", missing=404),
    Case(
        "deductions under the German rules",
        of(DEDUCTIONS, "mine") + "?work_value=10",
        before=in_country("de"),
        by="python",
    ),
    Case("deductions in no country", of(DEDUCTIONS, "mine") + "?work_value=10", before=no_country),
    *changed_rules("subcontract_terms", of(DEDUCTIONS, "isound"), who="lead"),
    asked("bidders of every trade", SEARCH, check=lambda b: b["hidden_blocked"] >= 2),
    asked(
        "bidders near a site",
        FACADE,
        check=lambda b: (
            ids("sent", "lapsed", "sound")(b)
            and b["site_has_coordinates"]
            and b["without_coordinates"] == 1
            and b["items"][2]["city"] == "Köln"
            and b["items"][0]["city"] is None
        ),
    ),
    asked("bidders within a radius", FACADE + "&radius_km=100.50", check=ids("sent", "lapsed")),
    asked(
        "bidders beyond a radius",
        FACADE + "&radius_km=100.5&include_outside=true",
        check=lambda b: len(b["validation"]) == 1 and b["items"][2]["within_radius"] is False,
    ),
    asked("bidders beyond a radius, German", FACADE + "&radius_km=9&include_outside=1", headers=GERMAN),
    asked("bidders that are preferred", FACADE + "&favourites_only=true", check=ids("sent")),
    asked("bidders by name", SEARCH + "?search=%20S%C3%96HNE%20", check=ids("lapsed")),
    asked("bidders by trade", SEARCH + "?search=glaz", check=ids("sound")),
    asked("bidders nobody has", SEARCH + "?trade=none", check=is_(total=0)),
    asked("bidders for a project without a site", SEARCH + "?project_id={own}&trade=facade&radius_km=5"),
    asked("bidders, no radius at all", SEARCH + "?radius_km=0", 422, by="python"),
    asked("bidders, too wide a radius", SEARCH + "?radius_km=20001", 422, by="python"),
    asked("bidders for a foreign project", SEARCH + "?project_id={foreign}", 404),
    asked("bidders, no permission", SEARCH, 403, who="nobody"),
    *changed_rules("bidder_search", FACADE + "&radius_km=9&include_outside=true", who="lead"),
]


# A change up the chain to the client, the reports on it and on its agreement, and the statement of a pay application.
async def chained(world: World, today: date, at: datetime) -> None:
    own = world.projects["own"]
    builder = await firm(world, "chain", insurance_expiry_date=date(2026, 1, 31))
    for name, linked in (("Ann", None), ("Bea", UNKNOWN)):
        await world.fill(
            "oe_subcontractors_subcontractor_contact",
            subcontractor_id=builder,
            name=name,
            contact_id=linked,
            primary=False,
        )
    odd = await world.fill("oe_costmodel_budget_line", project_id=own, category="mystery")
    fine = await world.fill("oe_costmodel_budget_line", project_id=own, category="Subcontractor")
    for name, extra in (
        ("chain", {"total_value": Decimal("1000.00"), "retention_percent": Decimal("5.00"), "budget_line_id": fine}),
        (
            "astray",
            {
                "total_value": Decimal("100.00"),
                "retention_percent": Decimal("60.00"),
                "start_date": date(2026, 3, 1),
                "end_date": date(2026, 2, 1),
                "budget_line_id": odd,
            },
        ),
        ("bare", {"total_value": Decimal("0"), "currency": ""}),
    ):
        world.objects[f"ag_{name}"] = await world.fill(
            "oe_subcontractors_agreement",
            **{
                "subcontractor_id": builder,
                "project_id": own,
                "title": f"chain {name}",
                "status": "draft" if name == "bare" else "active",
                "currency": "EUR",
                "created_at": at,
            }
            | extra,
        )
    for i, (name, scope, planned, agreement) in enumerate(
        (
            ("walls", "all of them", "600.00", "chain"),
            ("roof", "tiles", "300.00", "chain"),
            ("doors", " ", "90.00", "astray"),
            ("windows of the whole northern wing and stairs", None, "90.00", "astray"),
        )
    ):
        world.objects[f"wp_{name[:5]}"] = await world.fill(
            "oe_subcontractors_work_package",
            agreement_id=world.objects[f"ag_{agreement}"],
            name=name,
            scope=scope,
            planned_value=Decimal(planned),
            status="planned",
            created_at=at + timedelta(minutes=i),
        )
    for name, status, value, days in (("vo_wait", "draft", "500.00", 2), ("vo_ok", "approved", "100.00", 3)):
        world.objects[name] = await world.fill(
            "oe_variations_order",
            project_id=own,
            code=name.upper(),
            title=name,
            status=status,
            final_cost_impact=Decimal(value),
            final_schedule_days=days,
        )
    world.objects["co_ok"] = await world.fill(
        "oe_changeorders_order",
        project_id=own,
        code="CO-9",
        title="agreed",
        status="approved",
        cost_impact=Decimal("10.00"),
        approved_amount=Decimal("900.00"),
        approved_time_days=10,
    )
    variation, order = "variation_order", "change_order"
    for i, (name, status, amount, owner) in enumerate(
        (
            ("plain", "submitted", "250.50", {}),
            ("free", "submitted", "10.00", {"back_to_back": True}),
            ("wait", "submitted", "20.00", {"owner_change_type": variation, "owner_change_id": "vo_wait"}),
            ("loss", "submitted", "450.00", {"owner_change_type": variation, "owner_change_id": "vo_ok"}),
            ("order", "submitted", "50.00", {"owner_change_type": order, "owner_change_id": "co_ok"}),
            ("gone", "submitted", "50.00", {"owner_change_type": order, "owner_change_id": None}),
            ("done", "approved", "30.00", {"applied_amount": Decimal("30.00")}),
            ("kept", "submitted", "40.00", {"applied_amount": Decimal("40.00")}),
            ("zero", "draft", "0.00", {"back_to_back": True, "code": ""}),
        )
    ):
        if "owner_change_type" in owner:
            named = owner["owner_change_id"]
            owner = owner | {"back_to_back": True, "owner_change_id": world.objects[named] if named else UNKNOWN}
        world.objects[f"up_{name}"] = await world.fill(
            "oe_subcontractors_change",
            **{
                "agreement_id": world.objects["ag_chain"],
                "project_id": own,
                "code": f"UP-{i}",
                "title": name,
                "status": status,
                "amount": Decimal(amount),
                "currency": "EUR",
                "back_to_back": False,
                "time_impact_days": 9 if name == "loss" else 1,
                "markup_pct": Decimal("7.500") if name == "plain" else Decimal("0"),
                "created_at": at + timedelta(minutes=i),
            }
            | owner,
        )
    # Billed above the plan, above the value of the agreement, below nothing, and not yet approved.
    for i, (name, status, lines, reason) in enumerate(
        (
            ("first", "paid", {"walls": "400.00", "roof": "-20.00"}, None),
            ("refused", "rejected", {"walls": "70.00"}, None),
            ("second", "submitted", {"walls": "333.33"}, None),
            ("reasoned", "finance_approved", {"walls": "250.00", "roof": "10.00"}, "Agreed on site"),
            ("third", "submitted", {"walls": "900.00"}, None),
        )
    ):
        gross = sum((Decimal(amount) for amount in lines.values()), Decimal("0"))
        world.objects[f"st_{name}"] = await world.fill(
            "oe_subcontractors_payment_application",
            agreement_id=world.objects["ag_chain"],
            application_number=f"S-{i}",
            status=status,
            gross_amount=gross,
            net_amount=gross,
            approved_gross_amount=gross if status == "paid" else None,
            approved_net_amount=gross - 19 if status == "paid" else None,
            currency="" if name == "second" else "EUR",
            period_start=date(2026, 1, 1) if i else None,
            period_end=date(2026, 1, 31) if i else None,
            submitted_at=at + timedelta(hours=i) if i else None,
            created_at=at,
            metadata=json.dumps({"override_reason": reason} if reason else {}),
        )
        for package, amount in lines.items():
            await world.fill(
                "oe_subcontractors_payment_application_line",
                payment_application_id=world.objects[f"st_{name}"],
                work_package_id=world.objects[f"wp_{package}"],
                claimed_amount=Decimal(amount),
                approved_amount=Decimal(amount) if status in ("paid", "finance_approved") else Decimal("0"),
            )


UP = ROOT + "changes/{up_@}/approve/"
PROVED = ROOT + "changes/{up_@}/validate/"
REPORT = AGREEMENTS + "{ag_@}/validate/"
STATEMENT = PAYMENTS + "{st_@}/statement"
PREVIEW = AGREEMENTS + "{ag_chain}/statement-preview"
RECORD = AGREEMENTS + "{ag_@}/payment-applications/{pa_i1}/deductions"


def broken(*rules: str) -> object:
    """A report in which these rules, and no others, have a finding."""
    return lambda body: (
        {row["rule_id"].removeprefix("subcontract.") for row in body["results"] if not row["passed"]} == set(rules)
    )


def preview(name: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return own("POST", f"preview {name}", PREVIEW, body, expect, **{"leaves": {}} | how)


CASES += [
    own("POST", "approve a change", of(UP, "plain"), {"note": "gut"}, check=is_(status="approved")),
    own("POST", "approve a change without an owner change", of(UP, "free"), {}),
    own("POST", "approve a change above its variation", of(UP, "loss"), {}),
    own("POST", "approve a change under a change order", of(UP, "order"), {"note": "x"}),
    own("POST", "approve a change that is already in the value", of(UP, "kept"), {}, leaves=CHANGED),
    own("POST", "approve an approved change", of(UP, "done"), {"note": "again"}, leaves={}),
    own("POST", "approve a change twice", of(UP, "plain"), {}, again=200),
    own("POST", "approve before the client", of(UP, "wait"), {}, 409, leaves={}),
    own("POST", "approve under an order that is gone", of(UP, "gone"), {}, 409, leaves={}),
    own("POST", "approve a draft", of(UP, "zero"), {}, 409, leaves={}),
    own("POST", "approve without a body", of(UP, "plain"), by="python"),
    own("POST", "approve with a long note", of(UP, "plain"), {"note": "x" * 5001}, 422, by="python"),
    own("POST", "approve no change", ROOT + f"changes/{UNKNOWN}/approve/", {}, 404, by="python"),
    own("POST", "approve a change of somebody else", ROOT + "changes/{sc_foreign_2}/approve/", {}, 404, leaves={}),
    own("POST", "approve a change without the right", of(UP, "plain"), {}, 403, who="viewer", leaves={}),
    asked("check a change", of(PROVED, "plain"), check=broken()),
    asked("check a change without an owner change", of(PROVED, "free"), check=broken("change_owner_linked")),
    asked("check a change before the client", of(PROVED, "wait"), check=broken("change_owner_approved")),
    asked(
        "check a change above its variation",
        of(PROVED, "loss"),
        check=broken("change_within_owner_value", "change_time_within_owner"),
    ),
    asked("check a change under an order", of(PROVED, "order"), check=broken()),
    asked("check a change under an order that is gone", of(PROVED, "gone"), check=broken()),
    asked("check a change of nothing", of(PROVED, "zero"), check=broken("change_owner_linked", "change_amount_set")),
    asked("check a change, German", of(PROVED, "loss"), headers=GERMAN),
    asked("check no change", ROOT + f"changes/{UNKNOWN}/validate/", 404, by="python"),
    asked("check a change of somebody else", ROOT + "changes/{sc_foreign_0}/validate/", 404),
    *changed_rules("subcontract_change", of(PROVED, "plain"), who="lead"),
    asked("check an agreement", of(REPORT, "chain")),
    asked(
        "check an agreement that is astray",
        of(REPORT, "astray"),
        check=broken(
            "package_scope_described",
            "packages_within_value",
            "agreement_dates_ordered",
            "retention_within_bounds",
            "insurance_valid_at_start",
            "contact_linked",
            "agreement_budget_line",
            "required_documents",
        ),
    ),
    asked("check a bare agreement", of(REPORT, "bare")),
    asked("check an agreement that is written twice", of(REPORT, "ww")),
    asked("check an agreement, German", of(REPORT, "astray"), headers=GERMAN),
    *guarded("check an agreement", AGREEMENTS + "@/validate/", missing=404),
    *changed_rules("subcontract", of(REPORT, "chain"), who="lead"),
    asked("the first statement", of(STATEMENT, "first")),
    asked(
        "a statement after another",
        of(STATEMENT, "second"),
        check=lambda b: b["lines"][0]["previous"] == "400.00" and b["lines"][0]["total_completed"] == "733.33",
    ),
    asked("a statement with a reason", of(STATEMENT, "reasoned"), check=is_(override_reason="Agreed on site")),
    asked("a statement above the agreement", of(STATEMENT, "third"), headers=GERMAN),
    asked("a statement without work packages billed", PAYMENTS + "{due_draft}/statement"),
    *paid("a statement", PAYMENTS + "@/statement", missing=404),
    *changed_rules("subcontract_pay_app", of(STATEMENT, "first"), who="lead"),
    preview("nothing", {}),
    preview(
        "lines",
        {
            "lines": [
                {"work_package_id": "{wp_walls}", "claimed_amount": "12.345"},
                {"work_package_id": "{wp_roof}", "this_period_percent": "33.3333"},
                {"work_package_id": "{wp_walls}", "claimed_amount": 1},
            ]
        },
    ),
    preview(
        "too much, with a reason",
        {"lines": [{"work_package_id": "{wp_walls}", "claimed_amount": "5000"}], "overage_reason": "Agreed"},
    ),
    preview("a package of another", {"lines": [{"work_package_id": "{wp_bills}"}]}, 422),
    preview(
        "below nothing",
        {"lines": [{"work_package_id": "{wp_walls}", "claimed_amount": "-1"}]},
        422,
        by="python",
    ),
    own("POST", "preview for no agreement", AGREEMENTS + UNKNOWN + "/statement-preview", {}, 404, by="python"),
    own("POST", "preview for somebody else", AGREEMENTS + "{ag_foreign}/statement-preview", {}, 404, leaves={}),
    # Python of this branch answers 500: it cannot keep the ids of the statement.
    own(
        "POST",
        "keep the deductions",
        of(RECORD, "ilapsed"),
        leaves=one("UPDATE", "payment_application"),
        alone=(200,),
        check=lambda answers: answers[0]["work_value"] == "900.50" and len(answers[0]["levies"]) == 3,
    ),
    own("POST", "keep the deductions of another agreement", of(RECORD, "isound"), None, 404, by="python"),
    own("POST", "keep the deductions without the right", of(RECORD, "ilapsed"), None, 403, who="viewer", leaves={}),
    own(
        "POST",
        "keep the deductions of somebody else",
        AGREEMENTS + "{ag_foreign}/payment-applications/{pa_foreign}/deductions",
        None,
        404,
        who="stranger",
        leaves={},
    ),
]
BODY |= {"POST " + of(UP, "plain"): {"note": "gut"}, "POST " + PREVIEW: {}}
BASE |= {
    "GET " + ROOT + "changes/{change_id}/validate/": of(PROVED, "plain"),
    "GET " + PAYMENTS + "{payment_id}/statement": of(STATEMENT, "first"),
    "POST " + ROOT + "changes/{change_id}/approve/": of(UP, "plain"),
}
READERS |= dict.fromkeys(
    (
        "POST /api/v1/subcontractors/changes/{change_id}/approve/",
        "GET /api/v1/subcontractors/changes/{change_id}/validate/",
        "GET /api/v1/subcontractors/payment-applications/{payment_id}/statement",
        "POST /api/v1/subcontractors/agreements/{agreement_id}/statement-preview",
        "POST /api/v1/subcontractors/agreements/{agreement_id}/payment-applications/{payment_application_id}/deductions",
    ),
    Reader(("lead",), refused=404, by="rust"),
)


# Subcontracts drawn up, changed and signed, and the people of a firm.
async def signed(world: World, at: datetime) -> None:
    own = world.projects["own"]
    for name, blocked in (("signs", False), ("unfit", True)):
        holder = await firm(world, name, is_blocked=blocked, prequalification_status="approved")
        for kind in ("insurance", "license"):
            await paper(world, holder, kind, date(2099, 1, 1), issue_date=date(2026, 1, 1))
    for name, holder, status in (
        ("draft", "signs", "draft"),
        ("live", "signs", "active"),
        ("over", "signs", "completed"),
        ("unfit", "unfit", "draft"),
    ):
        world.objects[f"ag_s{name}"] = await world.fill(
            "oe_subcontractors_agreement",
            subcontractor_id=world.objects[f"firm_{holder}"],
            project_id=own,
            title=f"signs {name}",
            status=status,
            currency="EUR",
            total_value=Decimal("700.00"),
            retention_percent=Decimal("5.00"),
            created_at=at,
        )
    for name, party in (("free", "subcontractor"), ("taken", "subcontractor")):
        world.objects[f"contract_{name}"] = await world.fill(
            "oe_contracts_contract",
            code=f"S-{name}",
            project_id=own,
            contract_type="lump_sum",
            counterparty_type=party,
        )
    world.objects["ag_slinked"] = await world.fill(
        "oe_subcontractors_agreement",
        subcontractor_id=world.objects["firm_signs"],
        project_id=own,
        title="signs linked",
        status="draft",
        contract_id=world.objects["contract_taken"],
        created_at=at,
    )
    world.objects["bl_own"] = await world.fill("oe_costmodel_budget_line", project_id=own, category="Subcontractor")
    world.objects["bl_far"] = await world.fill(
        "oe_costmodel_budget_line", project_id=world.projects["company"], category="Subcontractor"
    )
    manager = world.people["manager"]
    await world.fill(
        "oe_contacts_contact",
        tenant_id=manager,
        created_by=manager,
        contact_type="client",
        primary_email="known@book.example",
        is_active=True,
        module_tags='["crm"]',
    )


SIGNED = AGREEMENTS + "{ag_s@}"
DRAWN = {"subcontractor_id": "{firm_signs}", "project_id": "{own}", "title": " Fassade ", "retention_percent": "7.5"}
AGREEMENT_MADE, AGREEMENT_CHANGED = one("INSERT", "agreement"), one("UPDATE", "agreement")
SOMEBODY = {"subcontractor_id": "{firm_signs}", "name": " Ada Maria Muster "}
PERSON_MADE = one("INSERT", "subcontractor_contact") | one("UPDATE", "subcontractor_contact")


def draw(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    return own("POST", f"draw up {name}", AGREEMENTS, body, expect, **how)


def sign(name: str, agreement: str, body: Any, expect: int = 200, **how: Any) -> Case:
    return own("PATCH", f"agreement: {name}", of(SIGNED, agreement), body, expect, **how)


CASES += [
    draw("an agreement", DRAWN, leaves=AGREEMENT_MADE, check=is_(total_value="0", status="draft", title="Fassade")),
    draw(
        "a whole agreement",
        DRAWN
        | {
            "total_value": "1234.565",
            "currency": "eur",
            "start_date": "2026-02-01",
            "end_date": "2026-12-31",
            "retention_release_event": " taking over ",
            "requires_lien_waiver": True,
            "prime_contract_id": "{contract_prime}",
            "contract_id": "{contract_free}",
            "budget_line_id": "{bl_own}",
            "notes": " n ",
        },
        leaves=AGREEMENT_MADE,
        check=is_(currency="EUR", notes="n"),
    ),
    draw("one agreement twice", DRAWN, again=201),
    draw("an agreement at the usual retention", DRAWN | {"retention_percent": None}, by="python"),
    draw("an agreement for a contract that is taken", DRAWN | {"contract_id": "{contract_taken}"}, 409, leaves={}),
    draw("an agreement for the contract of the client", DRAWN | {"contract_id": "{contract_prime}"}, 422, leaves={}),
    draw("an agreement for a contract elsewhere", DRAWN | {"contract_id": "{contract_far}"}, 422, leaves={}),
    draw("an agreement under a subcontract", DRAWN | {"prime_contract_id": "{contract_sub}"}, 422, leaves={}),
    draw("an agreement under no contract", DRAWN | {"prime_contract_id": UNKNOWN}, 422, leaves={}),
    draw("an agreement on a budget elsewhere", DRAWN | {"budget_line_id": "{bl_far}"}, 422, leaves={}),
    draw("an agreement with no firm", DRAWN | {"subcontractor_id": UNKNOWN}, 404, leaves={}),
    draw("an agreement in no project", DRAWN | {"project_id": UNKNOWN}, 404, leaves={}),
    draw("an agreement in a project of others", DRAWN | {"project_id": "{foreign}"}, 404, leaves={}),
    draw("an agreement below nothing", DRAWN | {"total_value": "-1"}, 422, by="python"),
    draw("an agreement in no currency", DRAWN | {"currency": "E1"}, 422, by="python"),
    draw("an agreement that keeps too much", DRAWN | {"retention_percent": "100.01"}, 422, by="python"),
    draw("an agreement without a title", DRAWN | {"title": "  "}, 422, by="python"),
    draw("an agreement without the right", DRAWN, 403, who="viewer", leaves={}),
    sign("other terms", "draft", {"title": " T ", "total_value": "10.005", "currency": "chf", "notes": None}),
    sign(
        "all the rest",
        "draft",
        {
            "start_date": "2026-01-01",
            "end_date": None,
            "retention_percent": 3,
            "retention_release_event": "x",
            "requires_lien_waiver": True,
            "prime_contract_id": "{contract_prime}",
            "budget_line_id": "{bl_own}",
        },
        leaves=AGREEMENT_CHANGED,
    ),
    sign("nothing", "draft", {}, leaves={}),
    sign("signed", "draft", {"status": "active"}, check=is_(status="active")),
    sign("signed twice", "draft", {"status": "active"}, 200, again=400),
    sign("signed and linked", "draft", {"status": "active", "contract_id": "{contract_free}"}),
    sign("linked", "live", {"contract_id": "{contract_free}"}),
    sign("the same link again", "linked", {"contract_id": "{contract_taken}"}, leaves=AGREEMENT_CHANGED),
    sign("no link", "linked", {"contract_id": None}, leaves=AGREEMENT_CHANGED),
    sign("a link that is taken", "draft", {"contract_id": "{contract_taken}"}, 409, leaves={}),
    sign("a link to the client", "draft", {"contract_id": "{contract_prime}"}, 422, leaves={}),
    sign("under a subcontract", "draft", {"prime_contract_id": "{contract_sub}"}, 422, leaves={}),
    sign("a budget line elsewhere", "draft", {"budget_line_id": "{bl_far}"}, 422, leaves={}),
    sign("completed", "live", {"status": "completed"}, leaves=AGREEMENT_CHANGED),
    sign("terminated", "draft", {"status": "terminated"}, leaves=AGREEMENT_CHANGED),
    sign("a draft completed", "draft", {"status": "completed"}, 400, leaves={}),
    sign("active again", "live", {"status": "active"}, 400, leaves={}),
    sign("reopened", "over", {"status": "active"}, 400, leaves={}),
    sign("signed with a firm that is barred", "unfit", {"status": "active"}, 409, leaves={}),
    sign(
        "signed without its documents",
        "draft",
        {"status": "active"},
        409,
        leaves={},
        before=policy([{"role": "insurance", "signed": False}, {"role": "contract", "signed": True}]),
    ),
    sign("signed, documents only wanted", "draft", {"status": "active"}, before=policy([{"role": "contract"}], "warn")),
    sign("signed, the usual documents", "draft", {"status": "active"}, before=no_policy),
    sign("no status", "draft", {"status": "open"}, 422, by="python"),
    sign("a title of nothing", "draft", {"title": None}, 0, by="python"),
    sign("without the right", "draft", {}, 403, who="viewer", leaves={}),
    own("PATCH", "agreement: none", AGREEMENTS + UNKNOWN, {}, 404, by="python"),
    own("PATCH", "agreement: of somebody else", AGREEMENTS + "{ag_foreign}", {"title": "x"}, 404, leaves={}),
    post("a new contact", CONTACTS, SOMEBODY, 201, leaves=PERSON_MADE, check=is_(contact_id=None, primary=False)),
    post(
        "a new contact with an address",
        CONTACTS,
        SOMEBODY | {"email": "Ada@New.example", "phone": "1", "role": "PM", "primary": True},
        201,
        leaves=PERSON_MADE | BOOKED,
    ),
    post(
        "a new contact who is in the book",
        CONTACTS,
        SOMEBODY | {"email": "KNOWN@book.example", "phone": "+49 1"},
        201,
        leaves=PERSON_MADE | FOUND,
    ),
    post(
        "a new contact with a long number", CONTACTS, SOMEBODY | {"email": "a@n", "phone": "1" * 51}, 201, by="python"
    ),
    post("a new contact of no firm", CONTACTS, SOMEBODY | {"subcontractor_id": UNKNOWN}, 0, by="python"),
    post("a new contact without a name", CONTACTS, SOMEBODY | {"name": " "}, 422, by="python"),
    post("a new contact without the right", CONTACTS, SOMEBODY, 403, who="viewer", leaves={}),
]
BODY |= {
    "POST " + AGREEMENTS: DRAWN,
    "PATCH " + of(SIGNED, "draft"): {"title": "T"},
    "POST " + CONTACTS: SOMEBODY,
}
BASE["PATCH " + AGREEMENTS + "{agreement_id}"] = of(SIGNED, "draft")
READERS |= dict.fromkeys(
    (
        "POST /api/v1/subcontractors/agreements/",
        "PATCH /api/v1/subcontractors/agreements/{agreement_id}",
    ),
    Reader(("lead",), refused=404, by="rust"),
)


# ── lines for the claim to the owner ───────────────────────────────────

LINES = ROOT + "progress-claims/{claim_@}/rollup/suggested-lines"
BASE["GET " + ROOT + "progress-claims/{claim_id}/rollup/suggested-lines"] = of(LINES, "up")
# The other rows of these reads are in a project of a company the roles do not belong to.
BASE["GET " + PAYMENTS + "{payment_id}/insurance-check"] = of(CHECK, "shared")
BASE["GET " + AGREEMENTS + "{agreement_id}/validate/"] = of(REPORT, "chain")
READERS["GET " + AGREEMENTS + "{agreement_id}/validate/"] = Reader(("lead",), refused=404, by="rust")
BASE["GET " + AGREEMENTS + "{agreement_id}/deductions"] = of(DEDUCTIONS, "shared")
READERS["GET " + ROOT + "progress-claims/{claim_id}/rollup/suggested-lines"] = Reader(("lead",), refused=404, by="rust")
RULE = {"tiers": [{"from_percent_complete": 0, "rate": "5"}]}


def agreed(country: str | None = None, rule: Any = None, **fields: Any) -> object:
    """The contract with these JSON fields, in a project of this country."""

    async def change(world: World) -> None:
        contract = world.objects["contract_up"]
        for name, value in fields.items():
            sql = f"UPDATE oe_contracts_contract SET {name} = $2 WHERE id = $1"
            await world.db.execute(sql, contract, json.dumps(value))
        sql = "UPDATE oe_projects_project SET country_code = $2 WHERE id = $1"
        await world.db.execute(sql, world.projects["own"], country)
        if rule is not None:
            await world.fill("oe_contracts_retention_schedule", contract_id=contract, accrual_rule=json.dumps(rule))

    return change


async def bonded(world: World) -> None:
    about = {"guarantee_type": "retention_bond", "replaces_cash_retention": True, "status": "issued"}
    contract = world.objects["contract_up"]
    await world.fill("oe_guarantees_guarantee", project_id=world.projects["own"], contract_id=contract, **about)


CAPPED = {"payment_terms": {"retention_cap_percent": "1"}}
VAT = {"einvoice": {"vat_rate": "19"}}
CASES += [
    asked(
        "lines for a claim",
        of(LINES, "up"),
        check=lambda b: (
            [row["origin"] for row in b["items"]] == ["subcontract", "subcontract", "existing"]
            and b["skipped_unlinked"] == b["skipped_foreign_currency"] == 2
            and b["currency"] == "EUR"
        ),
    ),
    asked("lines for a claim, a viewer", of(LINES, "up"), 404, who="viewer"),
    asked("lines for the first claim", of(LINES, "before")),
    asked("lines for a rejected claim", of(LINES, "back")),
    asked("lines for a claim without any", of(LINES, "roll"), check=is_(items=[], gross="0")),
    asked("lines under a ceiling", of(LINES, "up"), before=agreed(terms=CAPPED)),
    asked(
        "lines under the ceiling of a schedule",
        of(LINES, "up"),
        before=agreed(rule=RULE | {"cap": {"percent_of_contract_sum": 1}}),
    ),
    asked("lines under both ceilings", of(LINES, "up"), before=agreed(terms=CAPPED, rule=RULE | {"cap": None})),
    asked("lines where a bond stands for the retention", of(LINES, "up"), before=bonded, check=is_(retention="0")),
    asked(
        "lines with VAT in the retention",
        of(LINES, "up"),
        before=agreed("DE", metadata=VAT | {"retention_basis": "gross"}),
    ),
    asked("lines on the net after a claim", of(LINES, "up"), before=agreed("DE", metadata=VAT)),
    asked("lines with VAT elsewhere", of(LINES, "up"), before=agreed("FR", metadata=VAT)),
    asked("lines for no claim", of(LINES, "up").replace("{claim_up}", UNKNOWN), 404),
    asked("lines for a claim of somebody else", of(LINES, "rollfar"), 404),
    asked("lines for a claim, a stranger", of(LINES, "up"), 404, who="stranger"),
]


# The payment certificate of a pay application.
HAKEDIS = PAYMENTS + "{hk_@}/hakedis"
ENTRIES, TAXES, FINAL = HAKEDIS + "/lines/", HAKEDIS + "/taxes", HAKEDIS + "/options"
CHOSEN = {
    "vat_withholding": {"state": "selected", "code": "601"},
    "income_withholding": {"state": "selected", "code": "construction_multi_year"},
    "stamp_duty": {"state": "not_applicable", "reason": " paid with the contract "},
    "buyer_is_designated": True,
}


async def certified(world: World, at: datetime) -> None:
    """Three subcontracts with a certificate: one in use, one with a frozen certificate, one that has no work."""
    own = world.projects["own"]
    holder = await firm(
        world,
        "certified",
        trade_name="Certified",
        tax_id="1234567890",
        address=json.dumps({"street": " Main  St 1 ", "postal_code": "06100", "city": "Town", "country": "TR"}),
    )
    own_lines = {"hakedis": {"preset": "TR", "advance_amount": "20.00"}, "agreement_number": "SC-7"}
    # The taxes need the amount above them, so this subcontract says that it adjusts no prices.
    fixed = {"hakedis": {"preset": "TR", "not_applicable": {"price_adjustment": "fixed prices"}}}
    for name, value, metadata in (
        ("used", "1000.00", own_lines),
        ("past", "3000.00", fixed),
        ("idle", "0", {"hakedis": {"preset": "TR"}}),
        ("plain", "10.00", {}),
    ):
        world.objects[f"ag_hk_{name}"] = await world.fill(
            "oe_subcontractors_agreement",
            subcontractor_id=holder,
            project_id=own,
            title=f"certified {name}",
            status="active",
            currency="TRY",
            total_value=Decimal(value),
            retention_percent=Decimal("5.00"),
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            metadata=json.dumps(metadata),
            created_at=at,
        )
    packages: dict[str, list[str]] = {}
    for name, planned in (("used", ("300.00", "700.00", "0.00")), ("past", ("3000.00",))):
        packages[name] = [
            await world.fill(
                "oe_subcontractors_work_package",
                agreement_id=world.objects[f"ag_hk_{name}"],
                name=f"Kısım {i} & co",
                status="planned",
                planned_value=Decimal(value),
                created_at=at + timedelta(minutes=i),
            )
            for i, value in enumerate(planned)
        ]
    # name, agreement, status, end of the period, gross, claimed by package
    for i, (name, agreement, status, ends, gross, claimed) in enumerate(
        (
            ("paid", "used", "paid", date(2026, 1, 31), "100.00", ("33.33", "66.67")),
            ("refused", "used", "rejected", date(2026, 2, 10), "50.00", ("50.00",)),
            ("open", "used", "submitted", date(2026, 2, 28), "345.67", ("100.00", "200.10")),
            ("after", "used", "submitted", date(2026, 3, 31), "1200.00", ("-5.00", "1200.00")),
            ("noend", "used", "submitted", None, "10.00", ()),
            ("first", "past", "paid", date(2026, 1, 31), "1000.00", ("1000.00",)),
            ("next", "past", "foreman_approved", date(2026, 2, 28), "500.00", ("500.00",)),
            ("empty", "idle", "submitted", date(2026, 2, 28), "0", ()),
            ("plain", "plain", "submitted", date(2026, 2, 28), "1.00", ()),
        )
    ):
        settled = status == "paid"
        money = Decimal(gross)
        world.objects[f"hk_{name}"] = await world.fill(
            "oe_subcontractors_payment_application",
            agreement_id=world.objects[f"ag_hk_{agreement}"],
            application_number=f"HK-{i}",
            status=status,
            gross_amount=money,
            net_amount=money,
            retention_amount=Decimal("5.00"),
            approved_gross_amount=money if settled else None,
            approved_net_amount=money if settled else None,
            approved_retention_amount=Decimal("5.00") if settled else None,
            currency="TRY" if i % 2 else "",
            period_start=date(2026, 1, 1) if ends else None,
            period_end=ends,
            submitted_at=at + timedelta(hours=i),
            created_at=at,
        )
        for package, amount in zip(packages.get(agreement, []), claimed, strict=False):
            await world.fill(
                "oe_subcontractors_payment_application_line",
                payment_application_id=world.objects[f"hk_{name}"],
                work_package_id=package,
                claimed_amount=Decimal(amount),
                approved_amount=Decimal(amount) if settled else Decimal("0"),
            )
    await freeze(world, "sub_payment_application", world.objects["hk_first"], own, "1000.00", date(2026, 1, 31))


async def turkish(world: World) -> None:
    sql = "UPDATE oe_projects_project SET country_code = 'TR' WHERE id = $1"
    await world.db.execute(sql, world.projects["own"])


def taxed(status: str) -> object:
    """Taxes on file in this state, computed from other amounts, one of them entered by hand."""

    async def change(world: World) -> None:
        await turkish(world)
        document = world.objects["hk_next"]
        about = {"project_id": world.projects["own"], "source_kind": "sub_payment_application", "source_id": document}
        await world.db.execute("DELETE FROM oe_tax_withholding_statutory_line WHERE source_id = $1", document)
        await world.db.execute("DELETE FROM oe_tax_withholding_statutory_calc WHERE source_id = $1", document)
        calc = await world.fill(
            "oe_tax_withholding_statutory_calc",
            **about,
            direction="withheld_by_us",
            country_code="TR",
            currency_code="TRY",
            document_date=date(2026, 2, 28),
            net_amount=Decimal("400.0000"),
            vat_rate_pct=Decimal("20.000000"),
            work_value_incl_vat=Decimal("6000000.0000"),
            work_value_note="the main work",
            status=status,
        )
        for kind, chosen in (
            ("vat_computed", ""),
            ("vat_withheld", "selected"),
            ("vat_payable", ""),
            ("income_withheld", "selected"),
            ("stamp_duty", "unset"),
        ):
            hand = kind == "income_withheld"
            await world.fill(
                "oe_tax_withholding_statutory_line",
                **about,
                calc_id=calc,
                kind=kind,
                calc_status="held",
                currency_code="TRY",
                reason_key="not_chosen",
                choice_state=chosen,
                choice_code="construction_multi_year" if hand else "601" if chosen == "selected" else "",
                override_amount=Decimal("12.5000") if hand else None,
                override_reason="agreed" if hand else "",
                overridden_by=world.people["lead"] if hand else None,
            )

    return change


def enter(name: str, line: str, body: Any, expect: int = 200, document: str = "open", **how: Any) -> Case:
    return own("PUT", name, of(ENTRIES, document) + line, body, expect, **{"leaves": {}} | how)


def value(amount: str, **more: Any) -> dict[str, Any]:
    return {"state": "value", "amount": amount} | more


def tax(name: str, body: Any, expect: int = 200, document: str = "next", **how: Any) -> Case:
    return own(
        "PUT", name, of(TAXES, document), body, expect, **{"leaves": {}, "before": turkish, "borrowed": True} | how
    )


ENTRY = {"INSERT oe_contracts_certificate_line": 1}
COMPUTED = {
    "INSERT oe_tax_withholding_statutory_calc": 1,
    "UPDATE oe_tax_withholding_statutory_calc": 1,
    "INSERT oe_tax_withholding_statutory_line": 5,
}
RECOMPUTED = {"UPDATE oe_tax_withholding_statutory_calc": 1, "UPDATE oe_tax_withholding_statutory_line": 4}
CASES += [
    *(
        asked(f"the certificate of {name}", of(HAKEDIS, name), check=is_(frozen=name == "first"))
        for name in ("paid", "refused", "open", "after", "first", "next", "empty")
    ),
    *(
        asked(f"the certificate of {name} in {language}", of(HAKEDIS, name) + "?locale=" + language)
        for name in ("open", "first")
        for language in ("en", "tr-en")
    ),
    asked("a certificate, German", of(HAKEDIS, "after"), headers=GERMAN),
    asked("a certificate in Turkey", of(HAKEDIS, "next"), before=turkish, borrowed=True),
    asked("a certificate for the country alone", of(HAKEDIS, "plain") + "?locale=en", before=turkish, borrowed=True),
    asked("a certificate with old taxes", of(HAKEDIS, "next"), before=taxed("confirmed"), borrowed=True),
    asked("a certificate with void taxes", of(HAKEDIS, "next"), before=taxed("void"), borrowed=True),
    asked("a certificate without an end", of(HAKEDIS, "noend"), 409),
    asked("no certificate for this subcontract", of(HAKEDIS, "plain"), 404),
    asked("a certificate in a language it has not", of(HAKEDIS, "open") + "?locale=de", 422, by="python"),
    asked("the certificate of nothing", PAYMENTS + UNKNOWN + "/hakedis", 404),
    asked("the certificate of somebody else", PAYMENTS + "{pa_foreign}/hakedis", 404, who="stranger"),
    enter("enter an amount", "advance_recovery", value("12.5", note=" agreed "), leaves=ENTRY),
    enter("enter an amount twice", "advance_recovery", value("12.5"), leaves=ENTRY, again=200),
    enter("enter a percent", "advance_recovery", {"state": "value", "pct": "2.5"}, leaves=ENTRY),
    enter("enter that it does not apply", "advance_recovery", {"state": "not_applicable", "note": "x"}, leaves=ENTRY),
    enter("take back what was not entered", "advance_recovery", {"state": "unset"}),
    enter("enter the total before", "previous_certificates", value("90"), leaves=ENTRY),
    enter("enter the total before the first", "previous_certificates", value("0"), document="empty", leaves=ENTRY),
    enter("enter a percent before", "previous_certificates", {"state": "value", "pct": "5"}, 422),
    enter("enter the total of a certified one", "previous_certificates", value("90"), 409, document="next"),
    enter("enter the total of an open one", "previous_certificates", value("90"), 409, document="after"),
    enter("enter nothing", "advance_recovery", {"state": "value"}, 422),
    enter("enter both", "advance_recovery", value("1", pct="1"), 422),
    enter("enter a deduction below zero", "advance_recovery", value("-1"), 422),
    enter("enter no reason", "advance_recovery", {"state": "not_applicable", "note": " "}, 422),
    enter("enter into a computed line", "retention", value("1"), 409),
    enter("enter into no line", "nothing", value("1"), 404),
    enter("enter after payment", "advance_recovery", value("1"), 409, document="paid"),
    enter("enter a finer amount", "advance_recovery", value("1.00001"), 422, by="python"),
    enter("enter too much of a percent", "advance_recovery", {"state": "value", "pct": "101"}, 422, by="python"),
    enter("enter an unknown state", "advance_recovery", {"state": "maybe"}, 422, by="python"),
    enter("enter without the right", "advance_recovery", value("1"), 403, who="viewer"),
    own("PUT", "the final certificate", of(FINAL, "open"), {"is_final": True}, leaves=ENTRY, again=200),
    own("PUT", "the final certificate after payment", of(FINAL, "paid"), {"is_final": True}, 409, leaves={}),
    own("PUT", "the final certificate of nothing said", of(FINAL, "open"), {}, 422, by="python", leaves={}),
    own(
        "PUT",
        "the final certificate without the right",
        of(FINAL, "open"),
        {"is_final": True},
        403,
        who="viewer",
        leaves={},
    ),
    tax("compute the taxes", CHOSEN, leaves=COMPUTED),
    tax("compute the taxes twice", CHOSEN, leaves=COMPUTED, again=200),
    tax("compute the taxes on nothing chosen", {}, leaves=COMPUTED),
    tax(
        "compute the taxes for another buyer",
        CHOSEN | {"buyer_is_designated": False, "work_value_incl_vat": "4999999.99", "work_value_note": " main "},
        leaves=COMPUTED,
    ),
    tax("compute the taxes again", {"buyer_is_designated": None}, before=taxed("draft"), leaves=RECOMPUTED),
    tax(
        "compute the taxes without the one entered",
        {"income_withholding": {"state": "unset"}},
        409,
        before=taxed("draft"),
    ),
    tax("compute confirmed taxes", {}, 409, before=taxed("confirmed")),
    tax("compute void taxes", {}, 409, before=taxed("void")),
    tax("compute the taxes on a finer value", CHOSEN | {"work_value_incl_vat": "1.005"}, 422),
    tax("compute the taxes of an unknown total", CHOSEN, 409, document="after"),
    tax("compute the taxes after payment", CHOSEN, 409, document="paid"),
    tax("compute the taxes below nothing", {"work_value_incl_vat": "-1"}, 422, by="python"),
    tax("compute the taxes without the right", CHOSEN, 403, who="viewer"),
    *(
        own(
            "PUT",
            f"{name} of somebody else",
            PAYMENTS + "{pa_foreign}/hakedis/" + path,
            body,
            404,
            who="stranger",
            leaves={},
        )
        for name, path, body in (
            ("an entry", "lines/advance_recovery", {"state": "unset"}),
            ("the final certificate", "options", {"is_final": False}),
            ("the taxes", "taxes", {}),
        )
    ),
]
_DOCUMENT = PAYMENTS + "{payment_id}/hakedis"
BODY |= {
    "PUT " + of(ENTRIES, "open") + "advance_recovery": value("12.5"),
    "PUT " + of(FINAL, "open"): {"is_final": True},
    "PUT " + of(TAXES, "next"): {},
}
BASE |= {
    "GET " + _DOCUMENT: of(HAKEDIS, "open"),
    "PUT " + _DOCUMENT + "/lines/{line_key}": of(ENTRIES, "open") + "advance_recovery",
    "PUT " + _DOCUMENT + "/options": of(FINAL, "open"),
    "PUT " + _DOCUMENT + "/taxes": of(TAXES, "next"),
}
READERS |= dict.fromkeys(
    (
        "GET " + _DOCUMENT,
        "PUT " + _DOCUMENT + "/lines/{line_key}",
        "PUT " + _DOCUMENT + "/options",
        "PUT " + _DOCUMENT + "/taxes",
    ),
    Reader(("lead",), refused=404, by="rust"),
)
