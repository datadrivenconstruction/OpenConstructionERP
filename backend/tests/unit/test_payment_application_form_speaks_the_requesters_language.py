# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The payment application's PDF and workbook print in the language the reader asked for.

Pure: no database. Labels come from ``document_forms.payment_application`` in the
locale files; amounts and dates follow the document language, English as before.
"""

from __future__ import annotations

import io

import pypdf
import pytest
from openpyxl import load_workbook

from app.core.document_forms_i18n import form_strings, load_document_forms
from app.core.i18n import SUPPORTED_LOCALES
from app.modules.us_pack import aia_wording
from app.modules.us_pack.aia_pdf import render_aia_application_pdf
from app.modules.us_pack.aia_xlsx import render_aia_application_xlsx
from tests.unit.test_payment_application_sheets import payload


def _pdf_text(locale: str | None) -> str:
    reader = pypdf.PdfReader(io.BytesIO(render_aia_application_pdf(payload(), locale)))
    return " ".join(" ".join(page.extract_text().split()) for page in reader.pages)


def test_english_is_the_default_and_keeps_its_separators_and_date_order() -> None:
    text = _pdf_text(None)
    assert "Application and Certificate for Payment" in text
    assert "Application No. PC-2" in text
    assert "Period to 04/30/2026" in text
    assert "USD 100,000.00" in text
    assert _pdf_text("en") == text


def test_a_german_request_gets_german_labels_amounts_and_dates() -> None:
    text = _pdf_text("de")
    assert "Zahlungsantrag und Zahlungsbescheinigung" in text
    assert "Antrag Nr. PC-2" in text
    assert "Zeitraum bis 30.04.2026" in text
    assert "USD 100.000,00" in text
    assert "Fortsetzungsblatt" in text
    assert "Application and Certificate for Payment" not in text
    assert "Continuation sheet" not in text


def test_a_russian_request_gets_russian_labels() -> None:
    text = _pdf_text("ru")
    assert "Заявка и свидетельство на оплату" in text
    assert "Ведомость продолжения" in text
    assert "USD 100 000,00" in text


def test_a_language_the_form_does_not_hold_prints_english() -> None:
    assert _pdf_text("sw") == _pdf_text("en")
    assert aia_wording.resolve_locale("de-AT", None) == "de"
    assert aia_wording.resolve_locale("sw", "ru,en;q=0.8") == "ru"
    assert aia_wording.resolve_locale(None, None) == "en"


def test_the_workbook_labels_and_dates_follow_the_language() -> None:
    book = load_workbook(io.BytesIO(render_aia_application_xlsx(payload(), "de")))
    summary = book["Summary"]
    cells = {str(c.value) for row in summary.iter_rows() for c in row if c.value is not None}
    assert {"Zahlungsantrag und Zahlungsbescheinigung", "Antrag Nr.", "Zeitraum bis", "Nettoänderung"} <= cells
    assert "Application No." not in cells
    assert "Zeitraum bis" in cells
    period_end = next(row[1] for row in summary.iter_rows() if row[0].value == "Zeitraum bis")
    assert period_end.number_format == "DD.MM.YYYY".replace("DD", "dd").replace("YYYY", "yyyy").replace("MM", "mm")
    sheet = book["Continuation"]
    assert sheet["A2"].value == "Antrag Nr. PC-2"
    assert "Gesamtsumme" in {c.value for row in sheet.iter_rows() for c in row}


def test_the_english_workbook_is_unchanged() -> None:
    book = load_workbook(io.BytesIO(render_aia_application_xlsx(payload())))
    assert book["Continuation"]["A2"].value == "Application No. PC-2"
    cells = {str(c.value) for row in book["Summary"].iter_rows() for c in row if c.value is not None}
    assert {"Application and Certificate for Payment", "Period to", "Net change"} <= cells


def test_every_translated_language_keeps_the_english_keys_and_placeholders() -> None:
    english = form_strings("payment_application")["en"]
    assert {"en", "de", "ru"} <= set(aia_wording.SUPPORTED_LOCALES)
    for code in SUPPORTED_LOCALES:
        own = (load_document_forms(code).get("payment_application") or {}).get("strings", {})
        assert set(own) <= set(english), code
        for key, text in own.items():
            assert ("{total}" in text) == ("{total}" in english[key]), (code, key)
            assert ("{difference}" in text) == ("{difference}" in english[key]), (code, key)


async def test_the_routes_pick_the_language_and_declare_it(monkeypatch: pytest.MonkeyPatch) -> None:
    import uuid
    from typing import Any

    from app.modules.contracts import router as contracts_router

    async def _allowed(*_args: Any, **_kwargs: Any) -> None:
        return None

    asked: list[str] = []

    class _Service:
        def __init__(self, _session: Any) -> None:
            pass

        async def build_form_application(self, _slug: str, _claim_id: uuid.UUID, *, locale: str) -> dict[str, Any]:
            asked.append(locale)
            return payload()

    monkeypatch.setattr(contracts_router, "_verify_claim_access", _allowed)
    monkeypatch.setattr(contracts_router, "ContractsService", _Service)
    claim = uuid.uuid4()

    pdf = await contracts_router.export_form_application_pdf(  # type: ignore[arg-type]
        claim, "aia-application", None, "user", locale=None, accept_language="de-DE,de;q=0.9"
    )
    assert pdf.headers["content-language"] == "de"
    xlsx = await contracts_router.export_form_application_xlsx(  # type: ignore[arg-type]
        claim, "aia-application", None, "user", locale="ru", accept_language="de"
    )
    assert xlsx.headers["content-language"] == "ru"
    fallback = await contracts_router.export_form_application_pdf(  # type: ignore[arg-type]
        claim, "aia-application", None, "user", locale="sw", accept_language=None
    )
    assert fallback.headers["content-language"] == "en"
    assert asked == ["de", "ru", "en"]
