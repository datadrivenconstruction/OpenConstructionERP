"""A bill can declare its prices already contain the sales tax or VAT.

Without the flag an untaxed bill prints a zero tax row. With it the row says the
tax is included, and a tax markup on the same bill is flagged as a double count.
"""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pypdf
import pytest

from app.core.validation.engine import ValidationContext
from app.core.validation.messages import available_locales, is_key_present
from app.modules.boq.pdf_export import _PDF_LABELS, generate_boq_pdf, generate_boq_pdf_simple, tax_included_in_prices
from app.modules.boq.schemas import BOQResponse, BOQUpdate
from app.modules.boq.validators import TaxIncludedAndTaxMarkup
from tests.unit.test_boq_pdf_sell_price_bill_names_no_cost import _sell_only


def _text(data: bytes) -> str:
    return "\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(data)).pages)


def _bill(*, flag: bool | None, tax: bool = False) -> Any:
    boq = _sell_only()
    boq.metadata = {} if flag is None else {"tax_included_in_prices": flag}
    if tax:
        boq.markups = [
            SimpleNamespace(
                id=uuid.uuid4(),
                name="Sales Tax",
                markup_type="percentage",
                category="tax",
                percentage=8.0,
                fixed_amount=0,
                apply_to="direct_cost",
                sort_order=1,
                is_active=True,
                amount=boq.direct_cost,
            )
        ]
        boq.net_total = boq.grand_total = boq.direct_cost * 2
    return boq


def _pdfs(boq: Any, country: str = "US", locale: str = "en") -> list[str]:
    return [
        _text(
            gen(boq, project_name="Patio", currency="USD", prepared_by="Estimator", country_code=country, locale=locale)
        )
        for gen in (generate_boq_pdf, generate_boq_pdf_simple)
    ]


def test_flag_replaces_the_zero_tax_row_with_an_included_row() -> None:
    for text in _pdfs(_bill(flag=True)):
        assert "Sales Tax included in prices" in text, text
        assert "Sales Tax 0%" not in text, text


def test_without_the_flag_the_zero_row_stays() -> None:
    for flag in (None, False):
        for text in _pdfs(_bill(flag=flag)):
            assert "Sales Tax 0%" in text, text
            assert "included in prices" not in text, text


def test_levy_name_follows_the_country_and_document_language() -> None:
    assert "VAT included in prices" in _pdfs(_bill(flag=True), country="")[0]
    german = _pdfs(_bill(flag=True), country="DE", locale="de")[0]
    assert "MwSt." in german and "in den Preisen enthalten" in german, german


def test_a_tax_markup_wins_over_the_flag() -> None:
    for text in _pdfs(_bill(flag=True, tax=True)):
        assert "included in prices" not in text, text
        assert "Sales Tax" in text, text


def test_flag_reads_only_a_real_true() -> None:
    assert tax_included_in_prices(SimpleNamespace(metadata={"tax_included_in_prices": True}))
    assert not tax_included_in_prices(SimpleNamespace(metadata={"tax_included_in_prices": "yes"}))
    assert not tax_included_in_prices(SimpleNamespace())


def _response(meta: dict[str, Any]) -> BOQResponse:
    now = datetime.now(UTC)
    return BOQResponse.model_validate(
        SimpleNamespace(
            id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            name="B",
            description="",
            status="draft",
            metadata_=meta,
            created_at=now,
            updated_at=now,
        ),
        from_attributes=True,
    )


def test_response_exposes_the_flag_and_defaults_false() -> None:
    assert _response({}).tax_included_in_prices is False
    assert _response({"tax_included_in_prices": True}).tax_included_in_prices is True
    assert _response({"tax_included_in_prices": True}).model_dump()["tax_included_in_prices"] is True


def test_update_accepts_the_flag_and_leaves_it_unset_by_default() -> None:
    assert BOQUpdate().model_dump(exclude_unset=True) == {}
    assert BOQUpdate(tax_included_in_prices=True).model_dump(exclude_unset=True) == {"tax_included_in_prices": True}


@pytest.mark.asyncio
async def test_update_boq_stores_the_flag_in_metadata_and_keeps_other_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.modules.boq.service as service_mod

    boq = SimpleNamespace(metadata_={"keep": 1}, status="draft")
    captured: dict[str, Any] = {}

    class _Repo:
        async def update_fields(self, _id: Any, **fields: Any) -> None:
            captured.update(fields)

    async def _get(_id: Any) -> Any:
        return boq

    async def _noop(*_a: Any, **_k: Any) -> None:
        return None

    svc = service_mod.BOQService.__new__(service_mod.BOQService)
    svc.boq_repo = _Repo()  # type: ignore[assignment]
    svc.session = None  # type: ignore[assignment]
    svc.get_boq = _get  # type: ignore[method-assign]
    monkeypatch.setattr(service_mod, "_safe_publish", _noop)

    await svc.update_boq(uuid.uuid4(), BOQUpdate(tax_included_in_prices=True))

    assert captured == {"metadata_": {"keep": 1, "tax_included_in_prices": True}}


def _ctx(flag: Any, markups: list[dict[str, Any]]) -> ValidationContext:
    return ValidationContext(
        data={"positions": [], "markups": markups, "tax_included_in_prices": flag}, metadata={"locale": "en"}
    )


def _tax(active: bool = True) -> dict[str, Any]:
    return {"id": "t", "name": "Sales Tax", "category": "tax", "percentage": "8", "is_active": active, "sort_order": 1}


@pytest.mark.asyncio
async def test_rule_warns_when_flag_and_active_tax_markup_meet() -> None:
    results = await TaxIncludedAndTaxMarkup().validate(_ctx(True, [_tax()]))
    assert len(results) == 1 and not results[0].passed
    assert "Sales Tax" in results[0].message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("flag", "markups"),
    [
        (False, [_tax()]),
        (None, [_tax()]),
        (True, []),
        (True, [_tax(active=False)]),
        (True, [{"name": "OH", "category": "overhead"}]),
    ],
)
async def test_rule_is_quiet_otherwise(flag: Any, markups: list[dict[str, Any]]) -> None:
    assert await TaxIncludedAndTaxMarkup().validate(_ctx(flag, markups)) == []


def test_pdf_label_present_in_every_pdf_language() -> None:
    assert all("{tax}" in table["tax_included_in_prices"] for table in _PDF_LABELS.values())
    assert {"en", "de", "ru", "fr"} <= set(_PDF_LABELS)


def test_message_keys_exist_in_every_locale() -> None:
    for locale in available_locales():
        for leaf in ("fail", "suggestion"):
            assert is_key_present(f"boq_markup.tax_included_and_tax_markup.{leaf}", locale), (locale, leaf)
