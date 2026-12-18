"""Generated documents print dates in the project country's order.

US projects read MM/DD/YYYY, German ones DD.MM.YYYY; a project with no country
on file keeps ISO on sheets and the order each generator always used on letters.
"""

from __future__ import annotations

import io
from datetime import UTC, date, datetime
from types import SimpleNamespace

from openpyxl import load_workbook
from pypdf import PdfReader

from app.core.regional_format import (
    format_date_text,
    format_timestamp,
    project_country,
)

_AT = datetime(2026, 10, 4, 14, 30, tzinfo=UTC)


def _pdf_text(data: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


class TestHelpers:
    def test_timestamp_follows_the_country(self) -> None:
        assert format_timestamp(_AT, "US") == "10/04/2026 14:30 UTC"
        assert format_timestamp(_AT, "DE") == "04.10.2026 14:30 UTC"

    def test_timestamp_is_iso_without_a_known_country(self) -> None:
        assert format_timestamp(_AT, None) == "2026-10-04 14:30 UTC"
        assert format_timestamp(_AT, "ZZ") == "2026-10-04 14:30 UTC"

    def test_timestamp_is_written_in_utc(self) -> None:
        from datetime import timedelta, timezone

        late = datetime(2026, 10, 4, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
        assert format_timestamp(late, "US") == "10/05/2026 04:30 UTC"

    def test_stored_dates_are_reordered_not_guessed(self) -> None:
        assert format_date_text("2026-10-04", "US") == "10/04/2026"
        assert format_date_text("2026-10-04T08:00:00Z", "DE") == "04.10.2026"
        assert format_date_text(date(2026, 10, 4), "US") == "10/04/2026"

    def test_stored_text_that_is_not_a_date_is_kept(self) -> None:
        assert format_date_text("next Friday", "US") == "next Friday"
        assert format_date_text(None, "US", empty="-") == "-"
        assert format_date_text("  ", "US", empty="-") == "-"

    def test_project_country(self) -> None:
        assert project_country(SimpleNamespace(country_code="US", region=None, currency="USD")) == "US"
        assert project_country(SimpleNamespace(country_code="DE", region=None, currency="EUR")) == "DE"
        assert project_country(None) is None


class TestBoqExcelBlock:
    def test_exported_line_per_country(self) -> None:
        from app.modules.boq.router import _export_details

        assert _export_details(None, "USD", _AT, "US") == ["Currency: USD  |  Exported: 10/04/2026"]
        assert _export_details(None, "EUR", _AT, "DE") == ["Currency: EUR  |  Exported: 04.10.2026"]
        assert _export_details(None, "EUR", _AT) == ["Currency: EUR  |  Exported: 2026-10-04"]


class TestRegisters:
    def _matrix(self, country: str | None):
        from app.modules.commitment_release.export import matrix_document

        return matrix_document([], project_name="P", locale="en", as_of="2026-10-04", country=country)

    def test_commitment_matrix_us(self) -> None:
        doc = self._matrix("US")
        assert doc.date_format == "%m/%d/%Y"
        assert doc.generated.endswith("UTC") and doc.generated[2] == "/"

    def test_commitment_matrix_de(self) -> None:
        doc = self._matrix("DE")
        assert doc.date_format == "%d.%m.%Y"
        assert doc.generated[2] == "."

    def test_commitment_matrix_without_country_is_iso(self) -> None:
        doc = self._matrix(None)
        assert doc.date_format == "%Y-%m-%d"
        assert doc.generated[4] == "-"

    def test_schedule_workbook_has_real_dates_with_a_locale_format(self) -> None:
        from app.modules.engineering_brief.export import render, schedule_document

        class _Catalogue:
            def milestone_kind(self, code: str) -> SimpleNamespace:
                return SimpleNamespace(code=code, label=code)

        rows = [
            {
                "id": "m1",
                "code": "M1",
                "name": "Start",
                "kind_code": "k",
                "planned_date": "2026-10-04",
                "lead_days": 0,
                "successor_id": None,
                "gate_code": None,
            }
        ]
        for country, fmt in (("US", "MM/DD/YYYY"), ("DE", "DD.MM.YYYY")):
            doc = schedule_document(rows, catalogue=_Catalogue(), project_name="P", locale="en", country=country)
            ws = load_workbook(io.BytesIO(render(doc, "xlsx"))).active
            cells = [c for row in ws.iter_rows() for c in row if isinstance(c.value, (date, datetime))]
            assert cells, "the planned date is a date cell, not text"
            assert cells[0].number_format.lower() == fmt.lower()


class TestGantt:
    def test_header_and_columns(self) -> None:
        from app.modules.schedule.gantt_pdf import _day_text as _day

        assert _day(date(2026, 10, 4), "US") == "10/04/2026"
        assert _day(date(2026, 10, 4), "DE") == "04.10.2026"
        assert _day(date(2026, 10, 4), None) == "2026-10-04"


class TestTenderingLetters:
    _KW = dict(
        package_name="Pkg",
        package_ref="ab12",
        project_name="Proj",
        company_name="Acme",
        contact_email="a@example.com",
        awarded_amount="100.00",
        currency="USD",
        awarded_at="2026-10-04T08:00:00Z",
    )

    def test_award_letter_us(self) -> None:
        from app.modules.tendering.pdf_documents import generate_award_letter_pdf

        text = _pdf_text(generate_award_letter_pdf(**self._KW, country="US"))
        assert "10/04/2026" in text
        assert "04.10.2026" not in text

    def test_award_letter_de(self) -> None:
        from app.modules.tendering.pdf_documents import generate_award_letter_pdf

        assert "04.10.2026" in _pdf_text(generate_award_letter_pdf(**self._KW, country="DE"))

    def test_award_letter_without_country_keeps_day_first(self) -> None:
        from app.modules.tendering.pdf_documents import generate_award_letter_pdf

        assert "04.10.2026" in _pdf_text(generate_award_letter_pdf(**self._KW))


class TestMinutes:
    def _pdf(self, country: str | None) -> str:
        from app.modules.meetings.pdf import build_minutes_pdf

        meeting = SimpleNamespace(title="Site", meeting_date="2026-10-04", meeting_number="1")
        minutes = SimpleNamespace(
            content={"meeting_date": "2026-10-04", "next_meeting_date": "2026-10-11"}, status="draft", issued_at=None
        )
        return _pdf_text(build_minutes_pdf(meeting, minutes, "Proj", "en", country))

    def test_us(self) -> None:
        text = self._pdf("US")
        assert "10/04/2026" in text and "10/11/2026" in text

    def test_de(self) -> None:
        text = self._pdf("DE")
        assert "04.10.2026" in text and "11.10.2026" in text
