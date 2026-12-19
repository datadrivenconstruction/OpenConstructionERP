"""Transmittal cover sheet and BI report files follow the requested language."""

from __future__ import annotations

import io
import os
import uuid
from datetime import UTC, datetime

import pypdf
import pytest

from app.modules.bi_dashboards.report_builder import CATALOGUE as BI_CATALOGUE
from app.modules.bi_dashboards.report_builder import build_pdf_report, build_xlsx_report
from app.modules.file_transmittals.models import (
    FileTransmittal,
    FileTransmittalItem,
    FileTransmittalRecipient,
)
from app.modules.file_transmittals.service import (
    COVER_CATALOGUE,
    _build_cover_pdf,
    _build_cover_text,
    _cover_snapshot,
)


def _transmittal() -> FileTransmittal:
    row = FileTransmittal(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        number="TR-1",
        subject="Issue",
        reason_code="for_construction",
        sent_at=datetime(2026, 3, 14, 9, 30, tzinfo=UTC),
        status="sent",
        notes=None,
    )
    row.items = [
        FileTransmittalItem(
            file_kind="drawing", file_id="f", file_version_snapshot="C", canonical_name_snapshot="A.pdf"
        )
    ]
    row.recipients = [FileTransmittalRecipient(email="a@example.com", display_name="A", role="contractor")]
    return row


def _pdf_text(data: bytes) -> str:
    return "\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(data)).pages)


def test_cover_text_english_and_german() -> None:
    row = _transmittal()
    english = _build_cover_text(row).decode()
    german = _build_cover_text(row, "de").decode()
    assert "TRANSMITTAL COVER SHEET" in english
    assert "Sent at: 2026-03-14 09:30 UTC" in english
    assert "DECKBLATT DER ÜBERMITTLUNG" in german
    assert "Gesendet am: 14.03.2026 09:30 UTC" in german
    assert "Empfänger" in german


def test_cover_pdf_german() -> None:
    snapshot = _cover_snapshot(_transmittal())
    text = _pdf_text(_build_cover_pdf(snapshot, (595.0, 842.0), "de") or b"")
    assert "Übermittlung TR-1" in text
    assert "Betreff" in text
    assert "Empfänger" in text
    assert "Subject" not in text


def test_cover_pdf_defaults_to_english() -> None:
    text = _pdf_text(_build_cover_pdf(_cover_snapshot(_transmittal()), (595.0, 842.0)) or b"")
    assert "Transmittal TR-1" in text
    assert "Recipients" in text


def test_catalogues_cover_five_languages() -> None:
    for catalogue in (COVER_CATALOGUE, BI_CATALOGUE):
        assert {"en", "de", "ru", "fr", "es"} <= set(catalogue.supported)


@pytest.mark.parametrize(("locale", "expected"), [(None, "(no data)"), ("de", "(keine Daten)"), ("ru", "(нет данных)")])
def test_empty_bi_pdf_says_so_in_the_language(locale: str | None, expected: str) -> None:
    path, _ = build_pdf_report(report_name=f"empty_{uuid.uuid4().hex[:6]}", rows=[], locale=locale)
    try:
        assert expected in pypdf.PdfReader(path).pages[0].extract_text()
    finally:
        os.remove(path)


def test_empty_bi_xlsx_placeholder_follows_the_language() -> None:
    from openpyxl import load_workbook

    path, _ = build_xlsx_report(report_name=f"empty_{uuid.uuid4().hex[:6]}", rows=[], locale="fr")
    try:
        assert load_workbook(path).active["A1"].value == "(aucune ligne)"
    finally:
        os.remove(path)
