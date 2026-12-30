# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The company's registration number for a tax prints on an invoice that charges only that tax."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.company_profile import write_company_profile
from app.modules.finance.invoice_taxes import single_tax


def _invoice(**over: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "invoice_direction": "receivable",
        "tax_components": [],
        "amount_subtotal": "1000.00",
        "tax_amount": "50.00",
        "currency_code": "CAD",
        "line_items": [],
    }
    return SimpleNamespace(**{**values, **over})


@pytest.fixture(autouse=True)
def _numbers(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OE_DATA_DIR", str(tmp_path))
    write_company_profile({"legal_name": "Builder", "tax_registrations": "GST 111"})


def test_the_one_tax_is_named_by_the_rate_it_charges() -> None:
    named = [("HST", "13"), ("GST", "5")]
    assert single_tax(_invoice(), named) == ("GST", "5", Decimal("50.00"))
    lines = [SimpleNamespace(vat_rate=Decimal("5.00"))]
    assert single_tax(_invoice(line_items=lines), named) == ("GST", "5", Decimal("50.00"))


@pytest.mark.parametrize(
    "over",
    [{"invoice_direction": "payable"}, {"tax_amount": "0"}, {"line_items": [SimpleNamespace(vat_rate=Decimal("13"))]}],
)
def test_no_number_where_the_tax_is_not_ours_to_name(over: dict[str, object]) -> None:
    assert single_tax(_invoice(**over), [("GST", "5")]) is None


def test_a_tax_without_a_number_keeps_the_plain_row() -> None:
    assert single_tax(_invoice(), [("VAT", "5")]) is None
