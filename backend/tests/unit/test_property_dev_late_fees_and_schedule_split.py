"""Late-fee accrual and milestone splits keep exact money in the contract currency.

Late fees used to accrue on instalments whose milestone had not fired yet, flip
them to overdue past the state machine, stop after the first day (overdue rows
were no longer selected), add a second day when the sweep ran twice, and round
each day to the cent. Milestone splits rounded a yen contract to sen, and a
price matrix rounded its combined multiplier before pricing the unit.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.property_dev.service import PropertyDevService, split_schedule_amounts

pytestmark = pytest.mark.asyncio


class _FakeInstalments:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self.rows = {r.id: r for r in rows}

    async def list_overdue(self, *, today_iso: str) -> list[SimpleNamespace]:
        return [r for r in self.rows.values() if r.status in {"due", "overdue"} and r.due_date < today_iso]

    async def update_fields(self, row_id: uuid.UUID, **fields: Any) -> None:
        for key, value in fields.items():
            setattr(self.rows[row_id], key, value)


class _FakeSchedules:
    def __init__(self, schedule: SimpleNamespace) -> None:
        self.schedule = schedule

    async def get_by_id(self, _id: uuid.UUID) -> SimpleNamespace:
        return self.schedule


def _service(rows: list[SimpleNamespace], *, pct: str = "36.5", grace: int = 0, currency: str = "EUR") -> Any:
    svc = object.__new__(PropertyDevService)
    svc.instalments = _FakeInstalments(rows)
    svc.payment_schedules = _FakeSchedules(
        SimpleNamespace(
            id=uuid.uuid4(), status="active", late_fee_pct=Decimal(pct), grace_period_days=grace, currency=currency
        )
    )
    return svc


def _row(status: str = "due", amount: str = "1000.00", due: str = "2026-03-01") -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        schedule_id=uuid.uuid4(),
        status=status,
        due_date=due,
        amount=Decimal(amount),
        amount_paid=Decimal("0"),
        late_fee_accrued=Decimal("0"),
        metadata_={},
    )


async def test_a_second_run_on_the_same_day_adds_nothing() -> None:
    row = _row()
    svc = _service([row])
    # 36.5 % a year on 1000 is 1.00 a day; 10 days late.
    await svc.accrue_late_fees_daily(today=date(2026, 3, 11))
    assert row.late_fee_accrued == Decimal("10.00")
    again = await svc.accrue_late_fees_daily(today=date(2026, 3, 11))
    assert row.late_fee_accrued == Decimal("10.00")
    assert again["touched_count"] == 0


async def test_an_overdue_instalment_keeps_accruing_on_later_days() -> None:
    row = _row()
    svc = _service([row])
    await svc.accrue_late_fees_daily(today=date(2026, 3, 2))
    assert row.status == "overdue"
    result = await svc.accrue_late_fees_daily(today=date(2026, 3, 5))
    assert row.late_fee_accrued == Decimal("4.00")
    assert result["total_accrued"] == Decimal("3.00")


async def test_a_pending_instalment_is_not_charged_or_made_overdue() -> None:
    row = _row(status="pending")
    svc = _service([row])

    async def _every_row(*, today_iso: str) -> list[SimpleNamespace]:
        return [row]

    svc.instalments.list_overdue = _every_row
    await svc.accrue_late_fees_daily(today=date(2026, 4, 1))
    assert row.status == "pending"
    assert row.late_fee_accrued == Decimal("0")


async def test_the_grace_period_is_not_charged() -> None:
    row = _row()
    svc = _service([row], grace=7)
    await svc.accrue_late_fees_daily(today=date(2026, 3, 8))
    assert row.late_fee_accrued == Decimal("0")
    await svc.accrue_late_fees_daily(today=date(2026, 3, 11))
    assert row.late_fee_accrued == Decimal("3.00")


async def test_daily_runs_are_not_rounded_up_each_day() -> None:
    # 1 % a year on 1000 is 0.0274 a day: rounding each day charged 0.03.
    row = _row()
    svc = _service([row], pct="1")
    for day in range(2, 32):
        await svc.accrue_late_fees_daily(today=date(2026, 3, day))
    exact = Decimal("1000") * Decimal("0.01") / Decimal("365") * 30
    assert row.late_fee_accrued == exact.quantize(Decimal("0.01"))
    assert row.late_fee_accrued == Decimal("0.82")


async def test_a_yen_late_fee_is_whole_yen() -> None:
    row = _row(amount="1000000")
    svc = _service([row], pct="5", currency="JPY")
    await svc.accrue_late_fees_daily(today=date(2026, 3, 4))
    # 1,000,000 * 5 % / 365 * 3 = 410.958...
    assert row.late_fee_accrued == Decimal("411")


def test_a_yen_contract_splits_into_whole_yen_that_sum_to_the_price() -> None:
    lines = split_schedule_amounts(Decimal("33333333"), [Decimal("10"), Decimal("40"), Decimal("50")], "JPY")
    assert lines == [Decimal("3333333"), Decimal("13333333"), Decimal("16666667")]
    assert sum(lines) == Decimal("33333333")


def test_a_euro_contract_still_splits_to_the_cent() -> None:
    lines = split_schedule_amounts(Decimal("100000.01"), [Decimal("10"), Decimal("40"), Decimal("50")], "EUR")
    assert lines == [Decimal("10000.00"), Decimal("40000.00"), Decimal("50000.01")]


def test_a_matrix_price_uses_the_exact_product_of_its_multipliers() -> None:
    from app.modules.property_dev.service import compute_plot_price_breakdown

    plot = SimpleNamespace(area_m2=Decimal("250"), level_in_block=12, orientation="S", metadata_={"view": "sea"})
    matrix = SimpleNamespace(
        base_price_per_m2=Decimal("20000"),
        rules=[
            {"factor_type": "floor", "condition": {"min": 10}, "multiplier": "1.0333"},
            {"factor_type": "view", "condition": {"value": "sea"}, "multiplier": "1.0777"},
            {"factor_type": "orientation", "condition": {"value": "S"}, "multiplier": "0.9777"},
        ],
    )
    out = compute_plot_price_breakdown(plot, matrix, on_date="2026-12-20")
    exact = Decimal("5000000") * Decimal("1.0333") * Decimal("1.0777") * Decimal("0.9777")
    # Rounding the multiplier to 4 dp first priced this unit 227.95 too high.
    assert out["final_price"] == exact.quantize(Decimal("0.01"))
    assert out["combined_multiplier"] == Decimal("1.0888")
