# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Where the currency of a captured invoice comes from, and that an assumed one is shown as assumed."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.finance import invoice_capture_logic as logic
from app.modules.finance.invoice_capture_service import InvoiceCaptureService


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Invoice 7\nTotal $124.59\nBank transfers from EUR accounts add 3 days", None),
        ("Invoice 7\nAmount (USD)\nTotal $124.59\nEUR accounts add 3 days", "USD"),
        ("Total USD 124.59\nIBAN payments in EUR accepted", "USD"),
        ("Currency: CAD\nTotal $88.00", "CAD"),
        ("Total US$ 88.00", "USD"),
        ("Total C$ 88.00", "CAD"),
        ("TOTAL FOR ALL 3,000.00", None),
        ("TOP COAT 40.00\nTotal 40.00 PLN", "PLN"),
        ("Total 1.250,00 TRY", "TRY"),
        ("Total $ 88.00 / 80.00 EUR", None),
    ],
)
def test_what_stands_beside_the_amount_decides(text: str, expected: str | None) -> None:
    assert logic.detect_currency(text) == expected


def test_a_shared_symbol_limits_the_assumption() -> None:
    dollars = logic.currency_hint("Total $124.59")
    assert dollars is not None
    assert {"USD", "CAD"} <= dollars
    assert "EUR" not in dollars
    assert logic.currency_hint("Total 124.59") is None
    pick = logic.pick_assumed_currency
    assert pick([("supplier", "eur"), ("project", "USD")], dollars) == ("USD", "project")
    assert pick([("supplier", "eur"), ("project", "USD")], None) == ("EUR", "supplier")
    assert pick([("supplier", None), ("project", ""), ("company", "EUR")], dollars) == ("", None)


def test_findings_name_the_source_and_block_a_blank_currency_only_at_booking() -> None:
    [assumed] = logic.currency_findings("USD", {"source": "project"})
    assert (assumed.severity, assumed.code, assumed.params) == (
        "warning",
        "currency_assumed",
        {"currency": "USD", "source": "project"},
    )
    assert logic.currency_findings("USD", {"source": "document"}) == []
    assert logic.currency_findings("USD", None) == []
    assert logic.currency_findings("", None)[0].severity == "warning"
    assert logic.currency_findings("", None, required=True)[0].is_error


def _service(candidates: list[tuple[str, str | None]]) -> InvoiceCaptureService:
    service = InvoiceCaptureService.__new__(InvoiceCaptureService)
    service.session = SimpleNamespace()

    async def _candidates(*_a: Any) -> list[tuple[str, str | None]]:
        return candidates

    service._currency_candidates = _candidates  # type: ignore[method-assign]
    return service


def _row(**kw: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": uuid.uuid4(),
        "currency_code": "",
        "extracted_text": "",
        "metadata_": {"source": "email"},
        "supplier_contact_id": None,
    }
    return SimpleNamespace(**{**base, **kw})


async def test_the_fallback_goes_supplier_project_company_and_is_recorded() -> None:
    row = _row(extracted_text="Total $124.59")
    await _service([("supplier", None), ("project", "USD"), ("company", "EUR")])._fill_currency(row, None)
    assert row.currency_code == "USD"
    assert row.metadata_ == {"source": "email", "currency": {"source": "project"}}

    row = _row(currency_code="cad")
    await _service([("project", "USD")])._fill_currency(row, None)
    assert (row.currency_code, row.metadata_["currency"]) == ("CAD", {"source": "document"})

    row = _row()
    await _service([("supplier", None), ("project", None), ("company", None)])._fill_currency(row, None)
    assert row.currency_code == ""
    assert "currency" not in row.metadata_


async def test_picking_a_supplier_refreshes_an_assumed_currency_but_never_a_confirmed_one() -> None:
    service = _service([("supplier", "CAD"), ("project", "USD")])
    row = _row(currency_code="USD", metadata_={"currency": {"source": "project"}})
    await service._update_currency(row, {"supplier_contact_id": "c1", "currency_code": "USD"}, None)
    assert (row.currency_code, row.metadata_["currency"]["source"]) == ("CAD", "supplier")

    await service._update_currency(row, {"currency_confirmed": True}, None)
    assert row.metadata_["currency"]["source"] == "user"
    service = _service([("supplier", "EUR")])
    await service._update_currency(row, {"supplier_contact_id": "c2"}, None)
    assert (row.currency_code, row.metadata_["currency"]["source"]) == ("CAD", "user")

    await service._update_currency(row, {"currency_code": "eur"}, None)
    assert (row.currency_code, row.metadata_["currency"]["source"]) == ("EUR", "user")
