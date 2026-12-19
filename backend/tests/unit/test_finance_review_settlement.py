"""Settling an invoice: currency places, refunds, empty payments, dashboard rounding, claim access."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from app.modules.finance import router as finance_router
from app.modules.finance.schemas import ClaimInvoiceRequest, InvoiceCreate, RecordClaimPaymentRequest
from app.modules.finance.service import _settled_totals, compute_payment_withholding
from tests.unit.test_finance_service import _make_service

# ── The split is rounded at the invoice currency's own places ──────────────


def test_a_dinar_payment_keeps_its_fils() -> None:
    assert compute_payment_withholding(Decimal("100.125"), withholding_amount=Decimal("0"), currency="KWD") == (
        Decimal("100.125"),
        Decimal("0.000"),
    )


def test_a_yen_payment_withholds_whole_yen() -> None:
    pay, held = compute_payment_withholding(Decimal("350.526"), withholding_amount=Decimal("17.526"), currency="JPY")
    assert (pay, held) == (Decimal("333"), Decimal("18"))


def test_a_blank_currency_keeps_two_places() -> None:
    assert compute_payment_withholding(Decimal("10.005"), withholding_amount=Decimal("0")) == (
        Decimal("10.01"),
        Decimal("0.00"),
    )


# ── Refunds reopen what they give back ─────────────────────────────────────


def _row(amount: str, withholding: str = "0", *, refund: bool = False) -> SimpleNamespace:
    return SimpleNamespace(amount=Decimal(amount), withholding_amount=Decimal(withholding), is_refund=refund)


def test_a_refund_reopens_the_amount_it_returns() -> None:
    settled, held = _settled_totals([_row("900", "100"), _row("200", refund=True)])
    assert (settled, held) == (Decimal("800"), Decimal("100"))


async def _settleable(service: Any, *, currency: str = "EUR") -> Any:
    invoice = await service.create_invoice(
        InvoiceCreate(
            project_id=uuid.uuid4(),
            invoice_direction="payable",
            invoice_date="2026-04-01",
            amount_subtotal="1000",
            tax_amount="0",
            currency_code=currency,
        )
    )

    async def _settled(invoice_id: uuid.UUID) -> tuple[Decimal, Decimal]:
        return _settled_totals([p for p in service.payments_repo.rows if p.invoice_id == invoice_id])

    service._settled_on_invoice = _settled
    return invoice


def _payment(invoice_id: uuid.UUID, amount: str, *, refund: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        invoice_id=invoice_id,
        amount=Decimal(amount),
        withholding_amount=Decimal("0"),
        is_refund=refund,
        idempotency_key=None,
    )


@pytest.mark.asyncio
async def test_settling_the_rest_after_a_refund_pays_the_refunded_part() -> None:
    service = _make_service()
    inv = await _settleable(service)
    service.payments_repo.rows += [_payment(inv.id, "1000"), _payment(inv.id, "250", refund=True)]
    paid = await service.record_payment_with_withholding(inv.id, RecordClaimPaymentRequest(payment_date="2026-04-09"))
    assert paid.amount == Decimal("250.00")


# ── A payment that moves nothing is refused, not written ───────────────────


@pytest.mark.asyncio
async def test_settling_a_fully_paid_invoice_writes_no_empty_payment() -> None:
    service = _make_service()
    inv = await _settleable(service)
    service.payments_repo.rows.append(_payment(inv.id, "1000"))
    with pytest.raises(HTTPException) as exc:
        await service.record_payment_with_withholding(inv.id, RecordClaimPaymentRequest(payment_date="2026-04-09"))
    assert exc.value.status_code == 409
    assert "settle nothing" in exc.value.detail
    assert len(service.payments_repo.rows) == 1


@pytest.mark.asyncio
async def test_an_explicit_zero_payment_is_refused() -> None:
    service = _make_service()
    inv = await _settleable(service)
    with pytest.raises(HTTPException) as exc:
        await service.record_payment_with_withholding(
            inv.id, RecordClaimPaymentRequest(payment_date="2026-04-09", amount="0", withholding_amount="0")
        )
    assert exc.value.status_code == 409
    assert service.payments_repo.rows == []


# ── Dashboard figures round half up at the dashboard currency's places ─────


async def _dashboard(monkeypatch: pytest.MonkeyPatch, currency: str, payable: str) -> dict[str, Any]:
    from app.modules.finance import cost_position

    service = _make_service()

    async def _position(*_a: Any, **_k: Any) -> cost_position.CostPosition:
        return cost_position.CostPosition(committed={}, actual={}, invoiced={}, paid={}, paid_net={})

    monkeypatch.setattr(cost_position, "load_cost_position", _position)

    async def _inv_agg(**_k: Any) -> dict[str, Any]:
        return {
            "payable_by_currency": {currency: Decimal(payable)},
            "receivable_by_currency": {},
            "overdue_by_currency": {},
            "overdue_count": 0,
            "status_counts": {"draft": 0, "pending": 0, "approved": 1, "paid": 0},
            "currency": currency,
        }

    async def _budget_agg(**_k: Any) -> dict[str, Any]:
        return {
            "original_by_currency": {},
            "revised_by_currency": {},
            "committed_by_currency": {},
            "actual_by_currency": {},
            "outturn_by_currency": {},
            "currency": currency,
        }

    async def _payments(**_k: Any) -> dict[str, Decimal]:
        return {}

    service.invoices.aggregate_for_dashboard = _inv_agg
    service.budgets.aggregate_for_dashboard = _budget_agg
    service.payments_repo.aggregate_by_currency = _payments
    return await service.get_dashboard(project_id=uuid.uuid4())


@pytest.mark.asyncio
async def test_dashboard_keeps_a_dinar_totals_third_decimal(monkeypatch: pytest.MonkeyPatch) -> None:
    dash = await _dashboard(monkeypatch, "KWD", "1.125")
    assert dash["total_payable"] == Decimal("1.125")


@pytest.mark.asyncio
async def test_dashboard_rounds_a_half_cent_up(monkeypatch: pytest.MonkeyPatch) -> None:
    dash = await _dashboard(monkeypatch, "", "2.345")
    assert dash["total_payable"] == Decimal("2.35")


# ── Raising an invoice from a claim checks access before writing ───────────


@pytest.mark.asyncio
async def test_claim_invoice_is_not_written_for_a_project_the_caller_cannot_see(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_project = uuid.uuid4()
    writes: list[uuid.UUID] = []

    class _Service:
        async def project_of_claim(self, claim_id: uuid.UUID) -> uuid.UUID:
            return other_project

        async def get_receivable_for_claim(self, claim_id: uuid.UUID) -> None:
            writes.append(claim_id)

        async def create_receivable_from_claim(self, claim_id: uuid.UUID, **_k: Any) -> None:
            writes.append(claim_id)

    async def _deny(session: Any, project_id: uuid.UUID | None, user_id: str | None) -> None:
        assert project_id == other_project
        raise HTTPException(status_code=404, detail="Project not found")

    monkeypatch.setattr(finance_router, "_require_project_access", _deny)
    with pytest.raises(HTTPException) as exc:
        await finance_router.create_invoice_from_claim(
            ClaimInvoiceRequest(claim_id=uuid.uuid4()),
            str(uuid.uuid4()),
            None,
            SimpleNamespace(status_code=201),
            None,
            _Service(),
        )
    assert exc.value.status_code == 404
    assert writes == []


# ── A refund is weighed against what was paid in its own currency ──────────


@pytest.mark.asyncio
async def test_a_refund_in_another_currency_finds_no_headroom() -> None:
    from app.modules.finance.schemas import PaymentCreate

    service = _make_service()
    inv = await _settleable(service)
    await service.create_payment(
        PaymentCreate(
            invoice_id=inv.id,
            payment_date="2026-04-05",
            amount="1000",
            currency_code="USD",
            exchange_rate_snapshot="0.9",
        )
    )
    with pytest.raises(HTTPException) as exc:
        await service.create_payment(
            PaymentCreate(
                invoice_id=inv.id, payment_date="2026-04-06", amount="500", currency_code="EUR", is_refund=True
            )
        )
    assert exc.value.status_code == 400
    refund = await service.create_payment(
        PaymentCreate(
            invoice_id=inv.id,
            payment_date="2026-04-06",
            amount="500",
            currency_code="USD",
            exchange_rate_snapshot="0.9",
            is_refund=True,
        )
    )
    assert refund.is_refund is True


# ── Net cash flow is money that moved, not open balances ───────────────────


@pytest.mark.asyncio
async def test_net_cash_flow_is_received_less_paid(monkeypatch: pytest.MonkeyPatch) -> None:
    service_dash = await _dashboard_with_cash(
        monkeypatch,
        receivable_open="25000",
        cash={"receivable": {"EUR": Decimal("300")}, "payable": {"EUR": Decimal("1000")}},
    )
    assert service_dash["cash_flow_net"] == -700


async def _dashboard_with_cash(
    monkeypatch: pytest.MonkeyPatch, *, receivable_open: str, cash: dict[str, dict[str, Decimal]]
) -> dict[str, Any]:
    from app.modules.finance import cost_position

    service = _make_service()

    async def _position(*_a: Any, **_k: Any) -> cost_position.CostPosition:
        return cost_position.CostPosition(committed={}, actual={}, invoiced={}, paid={}, paid_net={})

    monkeypatch.setattr(cost_position, "load_cost_position", _position)

    async def _inv_agg(**_k: Any) -> dict[str, Any]:
        return {
            "payable_by_currency": {},
            "receivable_by_currency": {"EUR": Decimal(receivable_open)},
            "overdue_by_currency": {},
            "overdue_count": 0,
            "status_counts": {"draft": 0, "pending": 0, "approved": 1, "paid": 0},
            "currency": "EUR",
        }

    async def _budget_agg(**_k: Any) -> dict[str, Any]:
        return {
            "original_by_currency": {},
            "revised_by_currency": {},
            "committed_by_currency": {},
            "actual_by_currency": {},
            "outturn_by_currency": {},
            "currency": "EUR",
        }

    async def _payments(**_k: Any) -> dict[str, Decimal]:
        return {}

    async def _cash(**_k: Any) -> dict[str, dict[str, Decimal]]:
        return cash

    service.invoices.aggregate_for_dashboard = _inv_agg
    service.budgets.aggregate_for_dashboard = _budget_agg
    service.payments_repo.aggregate_by_currency = _payments
    service.payments_repo.aggregate_net_cash_by_direction = _cash
    return await service.get_dashboard(project_id=uuid.uuid4())
