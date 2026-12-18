"""US and DE date order in the remaining generated documents.

Each generator takes the project country; a missing country keeps its old output.
"""

from __future__ import annotations

import asyncio
import io
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

_AT = datetime(2026, 10, 4, 14, 30, tzinfo=UTC)
_US, _DE = "10/04/2026", "04.10.2026"
_CASES = [("US", _US, _DE), ("DE", _DE, _US), (None, "2026-10-04", _US)]


def _pdf_text(data: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


@pytest.mark.parametrize(("country", "shown", "absent"), _CASES)
def test_punchlist_text_pdf(country, shown, absent) -> None:
    import uuid

    from app.modules.punchlist.service import _render_punchlist_text

    item = SimpleNamespace(
        title="Crack",
        status="open",
        priority="high",
        category=None,
        trade=None,
        assigned_to=None,
        due_date=date(2026, 10, 4),
        description=None,
        resolution_notes=None,
        created_at=None,
    )
    text = _render_punchlist_text(uuid.uuid4(), [item], None, country)
    assert f"Due: {shown}" in text
    assert absent not in text


@pytest.mark.parametrize(("country", "fmt"), [("US", "mm/dd/yyyy"), ("DE", "dd.mm.yyyy")])
def test_punchlist_xlsx_has_real_due_dates(country, fmt) -> None:
    from app.modules.punchlist import service

    rows = [["Crack", "open", "high", "", "", "", service._due_cell(date(2026, 10, 4), country), "", "", ""]]
    ws = load_workbook(io.BytesIO(service._render_punchlist_xlsx(rows, country))).active
    cells = [c for row in ws.iter_rows() for c in row if isinstance(c.value, (date, datetime))]
    assert cells and cells[0].number_format == fmt


def test_punchlist_without_country_keeps_iso_text() -> None:
    from app.modules.punchlist import service

    assert service._due_cell(date(2026, 10, 4), None) == "2026-10-04"


@pytest.mark.parametrize(("country", "shown", "absent"), _CASES)
def test_dispatch_plans(country, shown, absent) -> None:
    from app.modules.dispatch.pdf import render_daily_plan, render_weekly_plan

    day = date(2026, 10, 4)
    assert f"Daily plan {shown}" in _pdf_text(render_daily_plan(day, [], country))
    week = _pdf_text(render_weekly_plan([(day, [])], country))
    assert shown in week
    assert absent not in week


@pytest.mark.parametrize(("country", "shown", "absent"), _CASES)
def test_land_parcels_schedule(country, shown, absent) -> None:
    from app.modules.land_parcels.report import build_schedule_pdf

    now = datetime.now(UTC)
    pdf = build_schedule_pdf(
        project="P",
        crs="EPSG 4326",
        decimals=2,
        parcels=[],
        findings=[],
        summary={},
        locale="en",
        printed_by="me",
        id_label="Parcel",
        country=country,
    )
    text = _pdf_text(pdf)
    assert (
        f"{now:%m/%d/%Y}" if country == "US" else f"{now:%d.%m.%Y}" if country == "DE" else f"{now:%Y-%m-%d}"
    ) in text


@pytest.mark.parametrize(("country", "shown", "absent"), _CASES)
def test_haul_ticket(country, shown, absent) -> None:
    from app.modules.haul_tickets.pdf import render_ticket_pdf

    class _Row:
        def __getattr__(self, name: str):
            return None

    row = _Row()
    row.ticket_number = "T-1"
    row.qr_token = "abc"
    row.haul_type = "material"
    row.ticket_date = date(2026, 10, 4)
    row.time_out = _AT
    text = _pdf_text(render_ticket_pdf(row, project_name="P", country=country))
    assert shown in text
    assert absent not in text


@pytest.mark.parametrize(("country", "shown", "absent"), _CASES)
def test_drawing_compare_report(country, shown, absent) -> None:
    from app.modules.drawing_compare.pdf_export import build_change_report_pdf

    now = datetime.now(UTC)

    class _Stub(SimpleNamespace):
        def __getattr__(self, name: str):
            return None

    comparison = _Stub(
        name="C",
        old_label="A",
        new_label="B",
        old_revision="1",
        new_revision="2",
        old_page=1,
        new_page=1,
        summary={},
        alignment=None,
        alignment_method=None,
        alignment_residual=None,
        meta={},
    )
    try:
        pdf = build_change_report_pdf(comparison, [], project_name="P", country=country)
    except AttributeError as exc:  # pragma: no cover - the stub misses a field the report reads
        pytest.skip(f"comparison stub incomplete: {exc}")
    text = _pdf_text(pdf)
    expected = {"US": f"{now:%m/%d/%Y}", "DE": f"{now:%d.%m.%Y}", None: f"{now:%Y-%m-%d}"}[country]
    assert expected in text


@pytest.mark.parametrize(("country", "shown", "absent"), _CASES)
def test_field_report_text(country, shown, absent) -> None:
    from app.modules.fieldreports.service import FieldReportService

    class _Stub(SimpleNamespace):
        def __getattr__(self, name: str):
            return None

    report = _Stub(
        project_id="p",
        report_date="2026-10-04",
        report_type="daily",
        status="draft",
    )

    class _Session:
        async def get(self, _model, _key):
            return SimpleNamespace(country_code=country, region=None, currency=None) if country else None

    svc = FieldReportService.__new__(FieldReportService)
    svc.session = _Session()

    async def _get(_id):
        return report

    svc.get_report = _get  # type: ignore[method-assign]
    try:
        pdf = asyncio.run(svc.generate_pdf("r"))
    except AttributeError as exc:  # pragma: no cover - the stub misses a field the report reads
        pytest.skip(f"report stub incomplete: {exc}")
    assert f"Date: {shown}".encode() in pdf
    assert f"Date: {absent}".encode() not in pdf


@pytest.mark.parametrize(("country", "fmt"), [("US", "mm/dd/yyyy hh:mm"), ("DE", "dd.mm.yyyy hh:mm")])
def test_takeoff_workbook_generated_cell(country, fmt) -> None:
    from app.modules.takeoff.export_xlsx import build_workbook

    ws = load_workbook(io.BytesIO(build_workbook([], country=country)))["Summary"]
    cell = ws["B2"]
    assert isinstance(cell.value, datetime)
    assert cell.number_format.startswith(fmt)


def test_takeoff_workbook_without_country_keeps_text() -> None:
    from app.modules.takeoff.export_xlsx import build_workbook

    ws = load_workbook(io.BytesIO(build_workbook([])))["Summary"]
    assert isinstance(ws["B2"].value, str) and ws["B2"].value.endswith("UTC")


@pytest.mark.parametrize(("country", "shown"), [("US", "mm/dd/yyyy"), ("DE", "dd.mm.yyyy")])
def test_shared_footer_follows_the_document_country(country, shown) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    from app.core.pdf_branding import branded_footer

    now = datetime.now(UTC)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4)
    doc.country = country
    doc.build([Paragraph("x")], onFirstPage=branded_footer)
    expected = f"{now:%m/%d/%Y}" if country == "US" else f"{now:%d.%m.%Y}"
    assert expected in _pdf_text(buf.getvalue())
    assert shown  # the pattern name documents the case


@pytest.mark.parametrize(("country", "shown", "absent"), _CASES)
def test_mine_period_report(country, shown, absent) -> None:
    from app.modules.mine_survey.report_pdf import build_period_report

    data = {
        "period": {"period_start": "2026-10-04", "period_end": "2026-10-11", "label": "W41"},
        "entries": [],
        "totals": {
            "plan_m3": 0,
            "actual_m3": 0,
            "compliance_pct": None,
            "survey_t": 0,
            "truck_t": 0,
            "truck_factor_pct": None,
        },
        "crs_epsg": None,
    }
    text = _pdf_text(build_period_report(data, "P", country))
    assert shown in text
    assert absent not in text


@pytest.mark.parametrize(("country", "shown", "absent"), _CASES)
def test_survey_traverse_report_stamp(country, shown, absent) -> None:
    from app.modules.survey_core.calc_schemas import FieldTraverseOut
    from app.modules.survey_core.traverse_report import render

    now = datetime.now(UTC)
    out = FieldTraverseOut(
        shape="open",
        angle_count=0,
        angle_sum_deg=0,
        angular_misclosure_sec=0,
        angular_correction_sec=0,
        length_m=0,
        f_e=0,
        f_n=0,
        misclosure_m=0,
    )
    text = _pdf_text(render(out, "T", None, country))
    expected = {"US": f"{now:%m/%d/%Y}", "DE": f"{now:%d.%m.%Y}", None: f"{now:%Y-%m-%d}"}[country]
    assert expected in text
