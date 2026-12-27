# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A quantity certified below the submitted one certifies the claim for less.

Five lines, 10 % retention. Submitted 21 100; B certified at 3 of 5 (10 000 to
6 000) and C at zero of 100 (3 000 to 0), so 14 100 is certified: retention
1 410, net 12 690. The next claim bills what was cut and nothing twice.
"""

from __future__ import annotations

import io
import uuid
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pypdf import PdfReader
from sqlalchemy import select

from app.core.audit_log import ActivityLog
from app.modules.contracts import router
from app.modules.contracts.models import Contract, ContractLine, ProgressClaim, ProgressClaimLine
from app.modules.contracts.schemas import (
    AutoGenerateClaimRequest,
    PaymentApplicationResponse,
    ProgressClaimCertify,
    ProgressClaimLineQuantities,
)
from app.modules.contracts.service import ContractsService
from app.modules.contracts.valuation_grid import build_claim_grid
from app.modules.finance.service import FinanceService
from app.modules.payment_release.billing import load_billing
from app.modules.projects.models import Project
from app.modules.us_pack.aia_pdf import render_aia_application_pdf
from app.modules.users.models import User
from tests._pg import transactional_session
from tests.pg import test_hakedis_progress_claims as certificate
from tests.pg.test_hakedis_progress_claims import rates  # noqa: F401 - a fixture of the certificate session

pytestmark = pytest.mark.asyncio

D = Decimal
OWNER_ID = certificate.OWNER_ID
USER = str(OWNER_ID)
WHY = "Axis C not built, two units of B rejected"

# code, contract quantity, rate, quantity of claims 1 and 2.
BILL = (
    ("A", "100", "100", "50", "0"),
    ("B", "10", "2000", "5", "4"),
    ("C", "200", "30", "100", "100"),
    ("D", "40", "250", "8", "0"),
    ("E", "1000", "5.5", "200", "0"),
)

certificate_session = certificate.session


@pytest_asyncio.fixture
async def session():
    from app.modules.contracts.validators import register_contracts_validation_rules

    register_contracts_validation_rules()
    async with transactional_session() as s:
        s.add(User(id=OWNER_ID, email=f"cut-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x", role="admin"))
        await s.flush()
        yield s


async def _contract(session, *, currency="USD", country="US", counterparty="client", bill=BILL, kind="unit_price"):
    project = Project(id=uuid.uuid4(), name="Works", owner_id=OWNER_ID, currency=currency, country_code=country)
    session.add(project)
    await session.flush()
    total = sum(D(qty) * D(rate) for _code, qty, rate, *_ in bill)
    contract = Contract(
        id=uuid.uuid4(),
        code=f"C-{uuid.uuid4().hex[:8]}",
        title="Main works",
        project_id=project.id,
        contract_type=kind,
        counterparty_type=counterparty,
        currency=currency,
        total_value=total,
        original_contract_value=total,
        retention_percent=D("10"),
        status="active",
        terms={},
    )
    session.add(contract)
    await session.flush()
    lines = {}
    for index, (code, qty, rate, *_claimed) in enumerate(bill):
        lines[code] = ContractLine(
            id=uuid.uuid4(),
            contract_id=contract.id,
            code=code,
            description=f"Line {code}",
            unit="m3",
            quantity=D(qty),
            unit_rate=D(rate),
            total_value=D(qty) * D(rate),
            order_index=index,
            metadata_={},
        )
    session.add_all(lines.values())
    await session.flush()
    return contract, lines


async def _claim(
    session, contract, lines, number: int, quantities: dict[str, str], *, to: str = "approved", percent: bool = False
):
    claim = ProgressClaim(
        id=uuid.uuid4(),
        contract_id=contract.id,
        claim_number=f"PC-{number}",
        period_start=f"2026-{number + 2:02d}-01",
        period_end=f"2026-{number + 2:02d}-28",
        period_from=date(2026, number + 2, 1),
        period_to=date(2026, number + 2, 28),
        claim_date=f"2026-{number + 2:02d}-28",
        status="draft",
        currency=contract.currency,
    )
    session.add(claim)
    await session.flush()
    svc = ContractsService(session)
    entered = {str(lines[code].id): D(q) for code, q in quantities.items() if D(q)}
    await svc.auto_generate_claim_lines(
        claim.id, AutoGenerateClaimRequest(**{"completion" if percent else "measurements": entered})
    )
    for target in ("submitted", "approved"):
        if to != "draft":
            claim = await ContractsService(session).transition_claim(claim.id, target, actor_id=USER)
    return claim


def _of_claim(number: int) -> dict[str, str]:
    return {row[0]: row[2 + number] for row in BILL}


async def _lines(session, claim, lines) -> dict[str, ProgressClaimLine]:
    rows = (
        await session.execute(select(ProgressClaimLine).where(ProgressClaimLine.progress_claim_id == claim.id))
    ).scalars()
    code_of = {line.id: code for code, line in lines.items()}
    return {code_of[row.contract_line_id]: row for row in rows}


async def _record(session, claim, lines, **certified: str) -> None:
    by_code = await _lines(session, claim, lines)
    for code, quantity in certified.items():
        await router.update_claim_line_quantities(
            by_code[code].id, ProgressClaimLineQuantities(certified_qty=D(quantity)), session, USER, None
        )


async def _certify(session, claim, *, reason: str | None = WHY, basis: str = "submitted_quantities"):
    return await router.certify_claim(
        claim.id, session, USER, ProgressClaimCertify(valuation_basis=basis, reduction_reason=reason), None
    )


def _money(claim) -> tuple[Decimal, Decimal, Decimal]:
    return claim.gross_amount, claim.retention_amount, claim.net_due


async def _reduced(session, *, counterparty: str = "client"):
    contract, lines = await _contract(session, counterparty=counterparty)
    claim = await _claim(session, contract, lines, 1, _of_claim(1))
    assert _money(claim) == (D("21100"), D("2110"), D("18990"))
    await _record(session, claim, lines, B="3", C="0")
    return contract, lines, claim


async def test_the_reviewer_sees_the_difference_before_anything_changes(session) -> None:
    _contract_row, lines, claim = await _reduced(session)
    for blank in (None, "  "):
        with pytest.raises(HTTPException) as caught:
            await _certify(session, claim, reason=blank)
        detail = caught.value.detail
        assert (caught.value.status_code, detail["error"]) == (422, "certified_valuation_open")
        assert [f["code"] for f in detail["findings"]] == ["reduction_reason_required"]
        shown = detail["reduction"]
        assert shown["basis"] == "submitted_quantities"
        assert {
            row["label"]: (D(row["submitted"]), D(row["certified"]), D(row["difference"])) for row in shown["lines"]
        } == {
            "B": (D("10000"), D("6000"), D("-4000")),
            "C": (D("3000"), D("0"), D("-3000")),
        }
        assert {name: tuple(map(D, figures.values())) for name, figures in shown["totals"].items()} == {
            "gross_amount": (D("21100"), D("14100"), D("-7000")),
            "retention_amount": (D("2110"), D("1410"), D("-700")),
            "net_due": (D("18990"), D("12690"), D("-6300")),
        }
        assert (claim.status, claim.submitted_net_due) == ("approved", None)
        assert _money(claim) == (D("21100"), D("2110"), D("18990"))
        stored = await _lines(session, claim, lines)
        assert (stored["B"].period_completed_value, stored["B"].submitted_qty) == (D("10000"), None)
        assert stored["A"].certified_recorded is False


async def test_the_claim_is_certified_for_the_certified_quantities(session) -> None:
    contract, lines, claim = await _reduced(session)
    done = await _certify(session, claim)
    assert done.status == "certified"
    assert (done.gross_amount, done.retention_amount, done.net_due) == (D("14100"), D("1410"), D("12690"))
    assert (done.submitted_gross_amount, done.submitted_net_due) == (D("21100"), D("18990"))
    assert (claim.completed_stored_to_date, claim.retention_held_to_date) == (D("14100"), D("1410"))
    assert D(claim.metadata_["certified_amount"]) == D("12690")

    stored = await _lines(session, claim, lines)
    b, c = stored["B"], stored["C"]
    assert (b.period_completed_qty, b.period_completed_value, b.period_completed_pct) == (D("3"), D("6000"), D("30"))
    assert (b.submitted_qty, b.submitted_value, b.submitted_pct) == (D("5"), D("10000"), D("50"))
    assert (c.period_completed_qty, c.period_completed_value, c.cumulative_completed_value) == (0, 0, 0)
    assert (c.submitted_qty, c.submitted_value) == (D("100"), D("3000"))
    assert stored["A"].submitted_qty is None

    note = (
        await session.execute(select(ActivityLog).where(ActivityLog.action == "claim_reduced_at_certification"))
    ).scalar_one()
    assert (note.entity_id, note.reason) == (str(claim.id), WHY)
    assert D(note.metadata_["totals"]["net_due"]["difference"]) == D("-6300")

    grid = await build_claim_grid(session, claim)
    row = next(r for r in grid["rows"] if r["id"] == str(b.id))
    figures = {stage: row["stages"][stage] for stage in ("submitted", "certified")}
    assert {stage: (D(f["qty"]["value"]), D(f["amount"]["value"])) for stage, f in figures.items()} == {
        "submitted": (D("5"), D("10000")),
        "certified": (D("3"), D("6000")),
    }


async def test_the_invoice_is_the_certificate(session) -> None:
    contract, _lines_, claim = await _reduced(session)
    contract.metadata_ = {"einvoice": {"vat_rate": "20"}}
    await _certify(session, claim)
    invoice = await FinanceService(session).create_receivable_from_claim(claim.id)
    subtotal, tax, held = D(invoice.amount_subtotal), D(invoice.tax_amount), D(invoice.retention_amount)
    assert (subtotal, tax, held) == (D("14100"), D("2820"), D("1410"))
    assert D(invoice.amount_total) == D("16920")
    assert subtotal - held == claim.net_due == D("12690")
    assert sum(D(item.amount) for item in invoice.line_items) == D("14100")


async def test_the_certificate_document_shows_both_amounts(session) -> None:
    _contract_row, _lines_, claim = await _reduced(session)
    await _certify(session, claim)
    app = await ContractsService(session).build_form_application("aia-application", claim.id, locale="en")
    PaymentApplicationResponse.model_validate(app)
    assert D(app["certification"]["certified_amount"]) == D("12690")
    assert app["certification"]["submitted_amount"] == D("18990")
    pages = PdfReader(io.BytesIO(render_aia_application_pdf(app, "en"))).pages
    text = " ".join(" ".join(page.extract_text() for page in pages).split())
    assert "12,690.00" in text
    assert "Amount submitted" in text
    assert "18,990.00" in text
    assert "Axis C not built" in text


async def test_the_next_claim_picks_up_the_remainder_once(session) -> None:
    contract, lines, first = await _reduced(session)
    await _certify(session, first)
    second = await _claim(session, contract, lines, 2, _of_claim(2))
    # B 4 x 2 000 and C 100 x 30: the 7 000 cut in March and 4 000 of new work.
    assert _money(second) == (D("11000"), D("1100"), D("9900"))
    assert second.prior_claims_total == D("12690")
    assert (second.completed_stored_to_date, second.retention_held_to_date) == (D("25100"), D("2510"))
    stored = await _lines(session, second, lines)
    assert (stored["B"].prior_completed_value, stored["B"].cumulative_completed_value) == (D("6000"), D("14000"))
    assert (stored["C"].prior_completed_value, stored["C"].cumulative_completed_value) == (D("0"), D("3000"))
    await _certify(session, second, reason=None)
    app = await ContractsService(session).build_form_application("aia-application", second.id, locale="en")
    assert D(str(app["summary"]["previous_certificates_total"])) == D("12690")
    assert first.net_due + second.net_due == D("25100") - D("2510")


@pytest.mark.parametrize("state", ["draft", "approved"])
async def test_an_open_later_claim_follows_the_reduced_certificate(session, state: str) -> None:
    contract, lines, first = await _reduced(session)
    second = await _claim(session, contract, lines, 2, _of_claim(2), to=state)
    await _certify(session, first)
    await session.refresh(second)
    assert second.status == state
    assert _money(second) == (D("11000"), D("1100"), D("9900"))
    assert second.prior_claims_total == D("12690")
    assert (second.completed_stored_to_date, second.retention_held_to_date) == (D("25100"), D("2510"))
    stored = await _lines(session, second, lines)
    assert (stored["B"].prior_completed_value, stored["B"].cumulative_completed_value) == (D("6000"), D("14000"))


async def test_a_certificate_already_built_on_the_claim_is_not_restated(session) -> None:
    contract, lines, first = await _reduced(session)
    second = await _claim(session, contract, lines, 2, _of_claim(2))
    await _certify(session, second, reason=None)
    before = _money(second)
    with pytest.raises(HTTPException) as caught:
        await _certify(session, first)
    assert (caught.value.status_code, caught.value.detail["error"]) == (409, "later_claim_certified")
    assert "PC-2" in caught.value.detail["message"]
    assert (_money(first), _money(second)) == ((D("21100"), D("2110"), D("18990")), before)


async def test_more_than_submitted_is_still_refused(session) -> None:
    contract, lines = await _contract(session)
    claim = await _claim(session, contract, lines, 1, _of_claim(1))
    await _record(session, claim, lines, B="6", C="0")
    with pytest.raises(HTTPException) as caught:
        await _certify(session, claim)
    detail = caught.value.detail
    assert [f["code"] for f in detail["findings"]] == ["quantity_differs"]
    assert "B" in detail["message"]
    assert "reduction" not in detail
    assert _money(claim) == (D("21100"), D("2110"), D("18990"))


async def test_an_unrecorded_line_still_asks_even_beside_a_reduction(session) -> None:
    _contract_row, _lines_, claim = await _reduced(session)
    with pytest.raises(HTTPException) as caught:
        await _certify(session, claim, basis="lines")
    detail = caught.value.detail
    assert [f["code"] for f in detail["findings"]] == ["not_recorded"]
    # A recorded reduction contradicts the amount, so certifying by amount is not offered.
    assert detail["choices"] == ["submitted_quantities"]


async def test_a_claim_certified_before_keeps_its_figures(session) -> None:
    contract, lines, claim = await _reduced(session)
    # Certified while a reduction was only stored beside the amount.
    claim.status = "certified"
    await session.flush()
    before = (*_money(claim), claim.completed_stored_to_date, claim.retention_held_to_date)
    paid = await ContractsService(session).transition_claim(claim.id, "paid", actor_id=USER)
    second = await _claim(session, contract, lines, 2, {"A": "10"})
    assert (*_money(paid), paid.completed_stored_to_date, paid.retention_held_to_date) == before
    assert paid.submitted_net_due is None
    assert second.prior_claims_total == D("18990")
    invoice = await FinanceService(session).create_receivable_from_claim(claim.id)
    assert D(invoice.amount_subtotal) == D("21100")


async def test_a_currency_without_minor_units_certifies_whole_amounts(session) -> None:
    bill = (("A", "10", "101", "3.3333"), ("B", "5", "1000", "2"))
    contract, lines = await _contract(session, currency="JPY", country="JP", bill=bill)
    claim = await _claim(session, contract, lines, 1, {row[0]: row[3] for row in bill})
    await _record(session, claim, lines, A="2.5")
    await _certify(session, claim)
    # 2.5 x 101 = 252.5, so 253; with B 2 253, retention 225.3 is 225.
    assert _money(claim) == (D("2253"), D("225"), D("2028"))
    invoice = await FinanceService(session).create_receivable_from_claim(claim.id)
    assert D(invoice.amount_total) - D(invoice.retention_amount) == D("2028")


async def test_payment_release_measures_the_certified_quantities(session) -> None:
    contract, lines, claim = await _reduced(session, counterparty="subcontractor")
    # A recorded zero counts as zero already before the certificate, not as the submitted 100.
    measured = (await load_billing(session, contract.project_id)).contract(str(contract.id)).measured
    assert measured[str(lines["C"].id)].quantity == D("0")
    await _certify(session, claim)
    record = (await load_billing(session, contract.project_id)).contract(str(contract.id))
    assert record.measured[str(lines["B"].id)].quantity == D("3")
    assert record.measured[str(lines["C"].id)].value == D("0")
    assert record.measured_value == D("14100")


# ── A stipulated sum billed against its schedule of values ───────────────

# code, quantity, rate: three lump sums and two unit lines, 100 000 in all.
SCHEDULE = (
    ("M", "1", "20000"),
    ("F", "1", "30000"),
    ("R", "1", "10000"),
    ("W", "200", "100"),
    ("P", "400", "50"),
)
# Percent to date in the first application: 10 000 + 24 000 + 5 000 + 10 000 + 5 000 = 54 000.
FIRST = {"M": "50", "F": "80", "R": "50", "W": "50", "P": "25"}


async def _application(session, kind: str):
    contract, lines = await _contract(session, bill=SCHEDULE, kind=kind)
    claim = await _claim(session, contract, lines, 1, FIRST, percent=True)
    assert _money(claim) == (D("54000"), D("5400"), D("48600"))
    # F: 0.6 of the lump sum instead of 0.8. W: nothing of the 100 units.
    await _record(session, claim, lines, F="0.6", W="0")
    return contract, lines, claim


def _column(app: dict, name: str) -> dict[str, Decimal]:
    return {row["description"].split()[-1]: D(str(row[name])) for row in app["lines"]}


@pytest.mark.parametrize("kind", ["lump_sum", "gmp", "design_build"])
async def test_a_stipulated_sum_is_reduced_line_by_line_and_still_adds_up(session, kind: str) -> None:
    contract, lines, first = await _application(session, kind)
    await _certify(session, first)
    # 54 000 less 6 000 on F and 10 000 on W.
    assert _money(first) == (D("38000"), D("3800"), D("34200"))
    stored = await _lines(session, first, lines)
    f = stored["F"]
    assert (f.period_completed_qty, f.period_completed_value, f.period_completed_pct) == (D("0.6"), D("18000"), D("60"))
    assert (f.submitted_qty, f.submitted_value, f.submitted_pct) == (D("0.8"), D("24000"), D("80"))

    svc = ContractsService(session)
    app = await svc.build_form_application("aia-application", first.id, locale="en")
    assert _column(app, "this_period_value") == {
        "M": D("10000"),
        "F": D("18000"),
        "R": D("5000"),
        "W": D("0"),
        "P": D("5000"),
    }
    scheduled, left = _column(app, "scheduled_value"), _column(app, "balance_to_finish")
    done, kept = _column(app, "total_completed_stored"), _column(app, "retainage")
    assert {code: done[code] + left[code] for code in done} == scheduled
    assert (left["F"], left["W"]) == (D("12000"), D("20000"))
    assert sum(kept.values()) == D("3800")
    summary = {key: value for key, value in app["summary"].items() if isinstance(value, Decimal)}
    assert D("38000") in summary.values()
    assert D("34200") in summary.values()

    invoice = await FinanceService(session).create_receivable_from_claim(first.id)
    assert (D(invoice.amount_total), D(invoice.retention_amount)) == (D("38000"), D("3800"))
    assert sum(D(item.amount) for item in invoice.line_items) == D("38000")

    second = await _claim(session, contract, lines, 2, dict.fromkeys(FIRST, "100"), percent=True)
    assert _money(second) == (D("62000"), D("6200"), D("55800"))
    assert second.prior_claims_total == D("34200")
    rest = await _lines(session, second, lines)
    assert (rest["F"].period_completed_qty, rest["F"].period_completed_value) == (D("0.4"), D("12000"))
    assert (rest["W"].period_completed_qty, rest["W"].period_completed_value) == (D("200"), D("20000"))
    await _certify(session, second, reason=None)
    app = await svc.build_form_application("aia-application", second.id, locale="en")
    assert set(_column(app, "balance_to_finish").values()) == {D("0")}
    assert _column(app, "total_completed_stored") == scheduled
    assert first.net_due + second.net_due == D("100000") - D("10000")


async def test_a_percent_to_date_on_an_open_application_drops_what_was_cut(session) -> None:
    contract, lines, first = await _application(session, "lump_sum")
    second = await _claim(session, contract, lines, 2, {**FIRST, "F": "90"}, percent=True)
    before = await _lines(session, second, lines)
    assert (before["F"].period_completed_value, before["F"].period_completed_pct) == (D("3000"), D("90"))
    with pytest.raises(HTTPException):
        await _certify(session, first, reason=None)
    assert (before["F"].prior_completed_value, before["F"].period_completed_pct) == (D("24000"), D("90"))
    await _certify(session, first)
    after = await _lines(session, second, lines)
    # It applied for 3 000, on top of 18 000 certified: 21 000 of 30 000.
    assert (after["F"].period_completed_value, after["F"].cumulative_completed_value) == (D("3000"), D("21000"))
    assert after["F"].period_completed_pct == D("70")
    assert (after["M"].period_completed_pct, second.net_due) == (D("50"), D("2700"))


async def test_a_line_billed_by_value_alone_can_be_reduced_or_kept(session) -> None:
    contract, lines = await _contract(session, bill=SCHEDULE, kind="lump_sum")
    claim = await _claim(session, contract, lines, 1, FIRST, percent=True, to="draft")
    by_code = await _lines(session, claim, lines)
    by_code["F"].period_completed_qty = D("0")
    await session.flush()
    for target in ("submitted", "approved"):
        claim = await ContractsService(session).transition_claim(claim.id, target, actor_id=USER)
    await _record(session, claim, lines, F="0")
    with pytest.raises(HTTPException) as caught:
        await _certify(session, claim, reason=None)
    detail = caught.value.detail
    assert detail["choices"] == ["amount"]
    assert detail["reduction"]["lines"][0]["submitted_qty"] == ""
    await _record(session, claim, lines, F="0.6")
    await _certify(session, claim)
    assert _money(claim) == (D("48000"), D("4800"), D("43200"))


@pytest.mark.parametrize("basis", ["cost", "milestone"])
async def test_an_agreed_gross_is_not_reduced_by_a_quantity(session, basis: str) -> None:
    _contract_row, _lines_, claim = await _application(session, "lump_sum")
    claim.gross_basis = basis
    await session.flush()
    with pytest.raises(HTTPException) as caught:
        await _certify(session, claim)
    assert [f["code"] for f in caught.value.detail["findings"]] == ["quantity_differs"]
    assert _money(claim) == (D("54000"), D("5400"), D("48600"))


# ── The certificate with statutory taxes ─────────────────────────────────


async def _taxed_claim(session, monkeypatch, *, confirmed: bool = True):
    rows = tuple((code, f"Line {code}", "m", qty, rate, one, two, "0") for code, qty, rate, one, two in BILL)
    monkeypatch.setattr(certificate, "BILL", rows)
    contract = await certificate._contract(session, await certificate._project(session))
    lines = await certificate._bill(session, contract)
    svc = ContractsService(session)
    claim = await certificate._measure(svc, await certificate._claim(session, contract, 1), lines, 1)
    await certificate._enter_manual_lines(svc, claim.id, advance="1000.00")
    await svc.save_hakedis_taxes(claim.id, certificate.TAX_CHOICES, USER)
    if confirmed:
        await certificate._confirm_taxes(session, claim.id)
    for target in ("submitted", "approved"):
        claim = await svc.transition_claim(claim.id, target, actor_id=USER)
    await _record(session, claim, {line.code: line for line in lines}, B="3", C="0")
    return claim


async def test_confirmed_taxes_follow_the_certified_amount(certificate_session, monkeypatch) -> None:
    session = certificate_session
    claim = await _taxed_claim(session, monkeypatch)
    svc = ContractsService(session)
    before = certificate._amounts(await svc.hakedis_view(claim.id, locale="en"))
    assert (before["vat"], before["income_tax"]) == (D("4220"), D("844"))
    done = await svc.transition_claim(
        claim.id, "certified", actor_id=USER, valuation_basis="submitted_quantities", reduction_reason=WHY
    )
    assert _money(done) == (D("14100"), D("1410"), D("12690"))
    view = await svc.hakedis_view(claim.id, locale="en")
    after = certificate._amounts(view)
    # VAT 20 % and income tax 4 % of 14 100, stamp duty 0.25 % of it less the advance.
    assert (after["vat"], after["income_tax"], after["stamp_duty"]) == (D("2820"), D("564"), D("32.75"))
    assert (view["frozen"], view["taxes"]["status"]) == (True, "confirmed")
    invoice = await FinanceService(session).create_receivable_from_claim(claim.id)
    assert (D(invoice.amount_subtotal), D(invoice.tax_amount)) == (D("14100"), D("2820"))


async def test_taxes_nobody_confirmed_are_not_confirmed_by_a_reduction(certificate_session, monkeypatch) -> None:
    session = certificate_session
    claim = await _taxed_claim(session, monkeypatch, confirmed=False)
    with pytest.raises(HTTPException) as caught:
        await ContractsService(session).transition_claim(
            claim.id, "certified", actor_id=USER, valuation_basis="submitted_quantities", reduction_reason=WHY
        )
    assert caught.value.detail["error"] == "hakedis_not_ready"
    assert "hakedis.taxes_confirmed" in {f["rule_id"] for f in caught.value.detail["findings"]}
