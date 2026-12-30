"""The funding summary of a project is in the project's currency."""

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.funding.service import FundingService


def _returns(value: Any) -> Any:
    async def call(*_args: Any) -> Any:
        return value

    return call


@pytest.mark.asyncio
async def test_amounts_of_another_currency_are_not_added_as_they_are() -> None:
    rows = [
        SimpleNamespace(
            id=uuid.uuid4(),
            programme_id=uuid.uuid4(),
            status="approved",
            currency=code,
            approved_amount=Decimal("100"),
            eligible_cost_base=Decimal("1000"),
        )
        for code in ("USD", "EUR", "CHF")
    ]
    service = FundingService.__new__(FundingService)
    service.session = SimpleNamespace(  # type: ignore[assignment]
        get=_returns(SimpleNamespace(currency="EUR", fx_rates=[{"code": "USD", "rate": "0.9"}]))
    )
    service.applications = SimpleNamespace(list_for_project=_returns(rows))  # type: ignore[assignment]
    service.disbursements = SimpleNamespace(list_for_applications=_returns([]))  # type: ignore[assignment]
    service.obligations = SimpleNamespace(list_for_applications=_returns([]))  # type: ignore[assignment]
    service.programmes = SimpleNamespace(get=_returns(None))  # type: ignore[assignment]

    summary = await service.project_summary(uuid.uuid4())

    assert summary["currency"] == "EUR"
    assert summary["approved_amount"] == Decimal("190")
    assert summary["unconverted_currencies"] == ["CHF"]
    assert summary["approved_fx_missing"] == [{"currency": "CHF", "amount": Decimal("100")}]
    assert summary["approved_by_currency"] == []
