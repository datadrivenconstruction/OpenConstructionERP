# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The payment application's column C, its PDF and its workbook, without a database."""

from __future__ import annotations

import io
import random
import re
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pypdf
from openpyxl import load_workbook

from app.modules.contracts.pay_application import build_change_summary, build_g702_summary, build_g703
from app.modules.contracts.seed import build_schedule_of_values
from app.modules.us_pack.aia_pdf import render_aia_application_pdf
from app.modules.us_pack.aia_xlsx import render_aia_application_xlsx

D = Decimal


def _sheet(values: list[Decimal], contract_sum: Decimal) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        SimpleNamespace(id=i, code=f"{i:02d}", description=f"Line {i}", total_value=v) for i, v in enumerate(values, 1)
    ]
    rows = build_g703(lines, {}, retainage_percent=D("10"), currency="USD")
    return rows, build_g702_summary(rows, original_contract_sum=contract_sum, currency="USD")


def test_a_schedule_with_fractions_of_a_cent_prints_the_contract_sum() -> None:
    """Ten thirds of a cent: each rounds down alone and the column came out short."""
    rows, summary = _sheet([D("10.0033"), D("10.0033"), D("10.0034")], D("30.01"))
    assert sum(r["scheduled_value"] for r in rows) == D("30.01")
    assert summary["schedule_difference"] == D("0.00")


def test_every_seeded_schedule_reconciles_at_the_reported_contract_sum() -> None:
    total = D("211774620.00")
    for seed in range(25):
        for kind in ("lump_sum", "remeasurement"):
            schedule = build_schedule_of_values(total, kind, random.Random(seed))
            rows, summary = _sheet([ln.total_value for ln in schedule], total)
            assert summary["schedule_of_values_total"] == total, (seed, kind)
            for row, line in zip(rows, schedule, strict=True):
                assert abs(row["scheduled_value"] - line.total_value) < D("0.01")


def test_a_line_in_whole_cents_never_moves_and_a_real_difference_is_stated() -> None:
    rows, summary = _sheet([D("10.00"), D("19.995"), D("0.01")], D("30.01"))
    assert [rows[0]["scheduled_value"], rows[2]["scheduled_value"]] == [D("10.00"), D("0.01")]
    _rows, off = _sheet([D("10.00"), D("19.99")], D("30.00"))
    assert off["schedule_difference"] == D("-0.01")
    assert summary["schedule_of_values_total"] == sum(r["scheduled_value"] for r in rows)


def test_a_change_before_the_period_is_previous_even_with_a_gap_between_periods() -> None:
    changes = build_change_summary(
        [(D("10"), date(2026, 3, 31)), (D("-4"), date(2026, 4, 5)), (D("7"), None)],
        net=D("13"),
        period_from=date(2026, 4, 5),
        period_to=date(2026, 4, 30),
        currency="USD",
    )
    assert changes["previous"]["additions"] == D("10.00")
    assert changes["this_period"]["deductions"] == D("4.00")
    assert changes["undated"]["additions"] == D("7.00")
    assert changes["net"] == D("13.00")


def payload() -> dict[str, Any]:
    lines = [
        SimpleNamespace(id=1, code="01", description="=Substructure", total_value=D("60000")),
        SimpleNamespace(id=2, code="02", description="Frame", total_value=D("41000")),
    ]
    claim_line = SimpleNamespace(
        period_completed_value=D("12000"), prior_completed_value=D("24000"), materials_stored_value=D("5000")
    )
    rows = build_g703(
        lines,
        {1: claim_line},
        retainage_percent=D("10"),
        prior_without_schedule=D("1000"),
        out_of_schedule_label="Outside",
        currency="USD",
    )
    return {
        "application_number": "PC-2",
        "claim_date": "2026-04-30",
        "period_start": "2026-04-01",
        "period_end": "2026-04-30",
        "currency": "USD",
        "summary": build_g702_summary(
            rows,
            original_contract_sum=D("100000"),
            change_orders_net=D("1000"),
            previous_certificates_total=D("22500"),
            currency="USD",
        ),
        "lines": rows,
        "document": {
            "country_code": "US",
            "project_name": "Riverside School",
            "owner": "Dayton Schools",
            "contractor": "Field Builders",
            "contract_date": "2026-02-10",
        },
        "certification": {"certified_by": "Ada Field", "certified_at": "2026-05-06", "certified_amount": "15300"},
        "change_order_summary": build_change_summary(
            [(D("1500"), date(2026, 3, 5)), (D("-500"), date(2026, 4, 5))],
            net=D("1000"),
            period_from=date(2026, 4, 1),
            period_to=date(2026, 4, 30),
            currency="USD",
        ),
    }


def _evaluate(workbook: Any) -> dict[tuple[str, str], Any]:
    """Work the sheets' formulas out, with the handful of functions they use."""

    def value(sheet: str, ref: str) -> Any:
        raw = workbook[sheet][ref].value
        if not (isinstance(raw, str) and raw.startswith("=") and workbook[sheet][ref].data_type == "f"):
            return D(str(raw)) if isinstance(raw, int | float) else (raw if raw is not None else D("0"))
        text = raw[1:].replace("MAX(", "max(").replace("IF(", "_if(")
        text = re.sub(
            r"SUM\(([A-Z])(\d+):\1(\d+)\)",
            lambda m: "(" + "+".join(f"{m[1]}{n}" for n in range(int(m[2]), int(m[3]) + 1)) + ")",
            text,
        )
        names: dict[str, Any] = {}

        def bind(match: re.Match[str]) -> str:
            name = f"v{len(names)}"
            names[name] = value(match[1] or sheet, match[2])
            return name

        text = re.sub(r"(?:([A-Za-z]+)!)?\b([A-Z]\d+)\b", bind, text)
        return eval(text, {"max": max, "_if": lambda c, a, b: a if c else b}, names)  # noqa: S307

    return {
        (ws.title, cell.coordinate): value(ws.title, cell.coordinate)
        for ws in workbook
        for row in ws.iter_rows()
        for cell in row
        if cell.value is not None
    }


def test_the_workbook_formulas_arrive_at_the_figures_the_pdf_prints() -> None:
    app = payload()
    workbook = load_workbook(io.BytesIO(render_aia_application_xlsx(app)))
    assert workbook.sheetnames == ["Summary", "Continuation"]
    values = _evaluate(workbook)
    labels = {cell.value: cell.row for cell in workbook["Summary"]["A"] if isinstance(cell.value, str)}
    summary = app["summary"]
    for label, key in (
        ("2. Net change by change orders", "change_orders_net"),
        ("3. Contract sum to date (1 + 2)", "contract_sum_to_date"),
        ("4. Total completed and stored to date", "total_completed_stored"),
        ("5. Retainage", "retainage"),
        ("   b. of stored material", "retainage_stored_materials"),
        ("6. Total earned less retainage (4 - 5)", "total_earned_less_retainage"),
        ("8. Current payment due", "current_payment_due"),
        ("9. Balance to finish including retainage", "balance_to_finish"),
        ("Schedule of values less line 3", "schedule_difference"),
    ):
        cell = workbook["Summary"].cell(row=labels[label], column=2)
        assert cell.data_type == "f", label
        assert values["Summary", cell.coordinate] == summary[key], label

    sheet = workbook["Continuation"]
    assert sheet["B5"].value == "=Substructure"
    assert sheet["B5"].data_type == "s"
    assert sheet["F5"].value == 5000
    assert sheet["F5"].number_format == "#,##0.00"
    assert values["Continuation", "G5"] == D("41000")
    assert (sheet["C7"].value, sheet["H7"].value, sheet["I7"].value) == (None, None, None)


def test_the_workbook_dates_are_dates_in_the_country_order() -> None:
    sheet = load_workbook(io.BytesIO(render_aia_application_xlsx(payload())))["Summary"]
    rows = {sheet.cell(row=r, column=1).value: sheet.cell(row=r, column=2) for r in range(1, sheet.max_row + 1)}
    assert rows["Period from"].value.date() == date(2026, 4, 1)
    assert rows["Period to"].number_format == "mm/dd/yyyy"
    assert rows["Architect / engineer"].value is None


def test_the_face_names_the_parties_the_period_and_the_certificate() -> None:
    document = pypdf.PdfReader(io.BytesIO(render_aia_application_pdf(payload())))
    face = " ".join(document.pages[0].extract_text().split())
    for expected in (
        "Riverside School",
        "Dayton Schools",
        "Field Builders",
        "Architect / engineer",
        "04/01/2026",
        "04/30/2026",
        "02/10/2026",
        "Ada Field",
        "05/06/2026",
        "USD 15,300.00",
        "Approved in previous periods",
        "1,500.00",
        "Notary public",
        "Commission expires",
    ):
        assert expected in face, expected


def test_an_uncertified_application_leaves_the_amount_blank() -> None:
    app = payload()
    app["certification"] = {}
    text = pypdf.PdfReader(io.BytesIO(render_aia_application_pdf(app))).pages[0].extract_text()
    assert "Amount certified" in text
    assert "USD 0.00" not in text


def test_a_schedule_that_misses_the_contract_sum_says_by_how_much_on_the_face() -> None:
    app = payload()
    app["summary"] |= {"schedule_of_values_total": D("100990.00"), "schedule_difference": D("-10.00")}
    text = " ".join(pypdf.PdfReader(io.BytesIO(render_aia_application_pdf(app))).pages[0].extract_text().split())
    assert "USD -10.00 from line 3" in text


def test_a_nine_figure_total_is_not_broken_across_two_lines() -> None:
    app = payload()
    for line in app["lines"][:2]:
        line["scheduled_value"] = D("105887310.00")
    text = "".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(render_aia_application_pdf(app))).pages)
    assert "211,774,620.00" in text
