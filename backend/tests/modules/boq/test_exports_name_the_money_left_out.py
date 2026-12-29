# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Every export says, in the document language, what its total leaves out."""

from __future__ import annotations

import io
import json
import re
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pypdf
import pytest
import pytest_asyncio
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.document_forms_i18n import LOCALES_DIR
from app.modules.boq.exchange_fidelity import KINDS, analyze_bc3_export, analyze_gaeb_export
from app.modules.boq.exporters.bc3 import build_bc3
from app.modules.boq.importers.excel import ExcelImporter, summary_label_kind
from app.modules.boq.pdf_export import _PDF_LABELS, generate_boq_pdf, generate_boq_pdf_simple
from app.modules.boq.router import _build_csv_export, _build_excel_export, build_gaeb_xml
from app.modules.boq.service import BOQService
from app.modules.boq.total_notes import left_out_notes, sheet_note_labels
from app.modules.projects.models import Project
from tests._pg import transactional_session
from tests.modules.boq._bills import add_line, add_markup, make_boq, make_project

LANGUAGES = sorted(path.stem for path in LOCALES_DIR.glob("*.json"))
NOTE_KEYS = ("left_out_fx", "left_out_blended", "left_out_markup", "left_out_lines")


def _flags(**extra: Any) -> dict[str, Any]:
    return {
        "fx_missing": [SimpleNamespace(currency="GBP", amount=Decimal("1500.50"), position_count=2)],
        "blended_currencies": [],
        "unresolved_markups": [SimpleNamespace(name="Risk", reason="percentage", detail="abc")],
        "unreadable_lines": ["01.007"],
        **extra,
    }


def _bill(**flags: Any) -> Any:
    total = Decimal("1000.00")
    line = SimpleNamespace(
        id=uuid.uuid4(),
        boq_id=uuid.uuid4(),
        ordinal="01.001",
        description="Concrete wall",
        unit="m3",
        quantity=Decimal("10"),
        unit_rate=Decimal("100"),
        total=total,
        classification={},
        metadata={},
    )
    section = SimpleNamespace(id=uuid.uuid4(), ordinal="01", description="Shell", positions=[line], subtotal=total)
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="Shell works",
        description="",
        status="draft",
        currency="EUR",
        sections=[section],
        positions=[],
        markups=[],
        direct_cost=total,
        net_total=total,
        grand_total=total,
        metadata={},
        **flags,
    )


def _pdf_text(data: bytes) -> str:
    return "".join("".join(page.extract_text().split()) for page in pypdf.PdfReader(io.BytesIO(data)).pages)


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_language_words_the_notes_and_none_reads_as_a_total_row(language: str) -> None:
    own = json.loads((LOCALES_DIR / f"{language}.json").read_text(encoding="utf-8"))
    strings = own["document_forms"]["boq_pdf"]["strings"]
    english = sheet_note_labels("en")
    for key in NOTE_KEYS:
        assert re.findall(r"\{\w+\}", strings[key]) == re.findall(r"\{\w+\}", english[key])
        assert language == "en" or strings[key] != english[key]

    notes = left_out_notes(SimpleNamespace(**_flags(blended_currencies=["EUR", "USD"])), sheet_note_labels(language))
    assert len(notes) == 4
    assert [note for note in notes if summary_label_kind(note)] == []


def test_a_whole_total_has_no_note() -> None:
    assert left_out_notes(SimpleNamespace(), sheet_note_labels("de-DE")) == []


@pytest.mark.parametrize("render", [generate_boq_pdf, generate_boq_pdf_simple])
def test_the_pdf_names_the_money_in_the_document_language(render: Any) -> None:
    kwargs = {"project_name": "Project", "currency": "EUR", "prepared_by": "Estimator", "locale": "de"}
    text = _pdf_text(render(_bill(**_flags()), **kwargs))
    assert "NichtinderSumme,keinWechselkurs:1.500,50GBP" in text
    assert "Zuschlagnichtlesbar:Risk" in text
    assert "Betragnichtlesbar:01.007" in text

    assert "NichtinderSumme" not in _pdf_text(render(_bill(), **kwargs))


def test_the_pdf_draws_the_notes_of_every_language_it_prints() -> None:
    assert all(set(NOTE_KEYS) <= set(labels) for labels in _PDF_LABELS.values())


def test_gaeb_reports_the_money_and_keeps_it_out_of_the_file() -> None:
    bill = _bill(**_flags())
    trace: list[dict[str, Any]] = []
    xml = build_gaeb_xml(bill, project_name="P", project_currency="EUR", gaeb_format="x84", trace=trace)
    items = [i for i in analyze_gaeb_export(bill, trace, variant="x84").items if i.kind == "amount_not_in_total"]

    assert [(i.field, i.position_ref, i.original, i.count) for i in items] == [
        ("currency", "GBP", "1500.50 GBP", 2),
        ("markup", "Risk", "abc", 1),
        ("total", "01.007", None, 1),
    ]
    written = xml if isinstance(xml, str) else xml.decode("utf-8")
    assert "1500.50" not in written
    assert "GBP" not in written


def test_a_gaeb_call_for_bids_prints_no_total_and_reports_none_missing() -> None:
    bill = _bill(**_flags())
    trace: list[dict[str, Any]] = []
    build_gaeb_xml(bill, project_name="P", project_currency="EUR", gaeb_format="x83", trace=trace)
    kinds = {i.kind for i in analyze_gaeb_export(bill, trace, variant="x83").items}
    assert "amount_not_in_total" not in kinds


def test_bc3_reports_the_money_and_keeps_it_out_of_the_file() -> None:
    trace: list[dict[str, Any]] = []
    bill = _bill(**_flags())
    data, charset = build_bc3(bill, project_name="Obra", project_currency="EUR", trace=trace)
    items = [i for i in analyze_bc3_export(bill, trace).items if i.kind == "amount_not_in_total"]
    assert [i.position_ref for i in items] == ["GBP", "Risk", "01.007"]
    assert "GBP" not in data.decode(charset)

    whole = _bill()
    trace = []
    build_bc3(whole, project_name="Obra", project_currency="EUR", trace=trace)
    assert not [i for i in analyze_bc3_export(whole, trace).items if i.kind == "amount_not_in_total"]


def test_the_new_kind_has_a_label_in_every_language() -> None:
    assert "amount_not_in_total" in KINDS
    for language in LANGUAGES:
        catalogue = json.loads((LOCALES_DIR / f"{language}.json").read_text(encoding="utf-8"))
        assert catalogue["boq"]["fidelity"]["kind"]["amount_not_in_total"], language


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt", ["xlsx", "csv"])
async def test_a_german_sheet_names_the_money_in_german_and_reads_back(session: AsyncSession, fmt: str) -> None:
    project_id = await make_project(session)
    (await session.get(Project, project_id)).locale = "de"
    boq_id = await make_boq(session, project_id)
    await add_line(session, boq_id, "1", "1", "100")
    await add_line(session, boq_id, "2", "2", "250", currency="GBP")
    await add_markup(session, boq_id, "Overhead", "10")
    await session.flush()

    service = BOQService(session)
    if fmt == "xlsx":
        raw = (await _build_excel_export(session, service, boq_id, None, user_id=uuid.uuid4())).content
        rows = load_workbook(io.BytesIO(raw))["BOQ"].iter_rows(values_only=True)
        text = "\n".join(str(cell) for row in rows for cell in row if cell is not None)
    else:
        raw = (await _build_csv_export(service, boq_id, None)).content
        text = raw.decode("utf-8-sig")
    assert "Nicht in der Summe, kein Wechselkurs: 500.00 GBP" in text

    imported = await ExcelImporter.parse(raw)
    assert [p.ordinal for p in imported.positions] == ["1", "2"]
    assert [m["name"] for m in imported.metadata["markup_items"]] == ["Overhead"]
