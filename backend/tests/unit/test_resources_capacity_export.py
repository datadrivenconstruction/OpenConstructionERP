# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""EAC and the capacity CSV."""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.modules.resources.capacity_export import CSV_COLUMNS, capacity_csv, capacity_xlsx
from app.modules.resources.effort import effort_summary, estimate_at_completion

D = Decimal


def test_eac_is_actual_plus_etc() -> None:
    assert estimate_at_completion(D("80"), D("40")) == D("120")
    assert estimate_at_completion(None, D("40")) == D("40")


def test_blank_remaining_hours_give_no_forecast() -> None:
    assert estimate_at_completion(D("80"), None) is None


def _effort(planned: str | None, actual: str, remaining: str | None, status: str = "in_progress") -> dict:
    return effort_summary(
        status=status,
        planned_h=None if planned is None else D(planned),
        actual_h=D(actual),
        remaining_h=None if remaining is None else D(remaining),
    )


def test_worked_example_planned_100_actual_80_remaining_40() -> None:
    out = _effort("100", "80", "40")
    assert (out["forecast_h"], out["difference_h"], out["difference_pct"]) == (D("120"), D("20"), D("20.0"))
    assert out["warnings"] == ["effort_over_plan"]


def test_worked_example_with_remaining_blank() -> None:
    out = _effort("100", "80", None)
    assert out["actual_h"] == D("80")
    assert (out["remaining_h"], out["forecast_h"], out["difference_h"], out["difference_pct"]) == (None,) * 4
    assert out["warnings"] == ["effort_remaining_missing"]


def test_worked_example_with_planned_blank() -> None:
    out = _effort(None, "80", "40")
    assert out["forecast_h"] == D("120")
    assert out["difference_h"] is None and out["difference_pct"] is None and out["warnings"] == []


@pytest.mark.parametrize(
    ("args", "warnings"),
    [
        (("100", "110", None), ["effort_remaining_missing", "effort_over_plan"]),
        (("100", "80", "20"), []),
        (("100", "0", None, "confirmed"), []),
        (("100", "80", "5", "completed"), ["effort_left_on_completed"]),
        (("100", "120", None, "cancelled"), []),
    ],
)
def test_effort_warnings(args: tuple, warnings: list[str]) -> None:
    assert _effort(*args)["warnings"] == warnings


def test_finished_work_with_blank_remaining_is_final_and_a_zero_plan_has_no_percentage() -> None:
    assert _effort("100", "80", None, "completed")["forecast_h"] == D("80")
    zero = _effort("0", "8", "0")
    assert zero["difference_h"] == D("8") and zero["difference_pct"] is None


def _payload(name: str) -> dict:
    return {
        "start": datetime(2026, 12, 7, tzinfo=UTC),
        "end": datetime(2026, 12, 14, tzinfo=UTC),
        "buckets": [{"index": 0, "start": datetime(2026, 12, 7, tzinfo=UTC), "label": "W50"}],
        "resources": [
            {
                "code": "R1",
                "name": name,
                "resource_type": "person",
                "cells": [
                    {
                        "bucket_index": 0,
                        "allocation_percent": 120,
                        "capacity_percent": 80,
                        "over_allocated": True,
                        "overload_days": 2,
                        "available_days": 4,
                        "projects": [{"project_name": "A", "allocation_percent": 120}],
                    }
                ],
            }
        ],
    }


def test_csv_rows_match_grid_and_formulas_are_neutralised() -> None:
    rows = list(csv.reader(io.StringIO(capacity_csv(_payload("=cmd|' /C calc'!A0")))))
    assert len(rows) == 2
    assert rows[1][1].startswith("'=")
    assert rows[1][5] == "120" and rows[1][6] == "80" and rows[1][7] == "yes"
    assert rows[1][10] == "A 120%"


def _sheet(content: bytes) -> tuple[list[list], list[str]]:
    ws = load_workbook(io.BytesIO(content)).active
    rows = [list(r) for r in ws.iter_rows()]
    header = next(i for i, r in enumerate(rows) if r[0].value == "Code")
    above = [str(c.value) for r in rows[:header] for c in r if c.value is not None]
    return rows[header + 1 :], above


def test_excel_has_the_csv_values_as_numbers_with_period_and_as_of() -> None:
    payload = _payload("=1+1")
    payload["resources"][0]["cells"][0]["projects"] = [
        {"project_id": None, "project_name": None, "masked": True, "inactive": False, "allocation_percent": 120}
    ]
    data, above = _sheet(capacity_xlsx(payload, as_of=datetime(2026, 12, 7, 9, 30, tzinfo=UTC)))
    (cells,) = data
    row = dict(zip(CSV_COLUMNS, cells, strict=True))
    csv_row = dict(
        zip(CSV_COLUMNS, list(csv.reader(io.StringIO(capacity_csv(payload))))[1], strict=True),
    )
    for key in ("allocation_percent", "capacity_percent", "overload_days", "available_days"):
        assert row[key].data_type == "n"
        assert str(row[key].value) == csv_row[key]
    assert row["bucket_start"].value.date() == date(2026, 12, 7)
    assert row["projects"].value == csv_row["projects"] == "Restricted project 120%"
    assert row["resource_name"].data_type == "s"
    text = " ".join(above)
    assert "2026-12-07 - 2026-12-13" in text and "2026-12-07 09:30 UTC" in text


def test_unknown_capacity_stays_blank_in_both_files() -> None:
    payload = _payload("Ann")
    payload["resources"][0]["cells"][0]["capacity_percent"] = None
    data, _ = _sheet(capacity_xlsx(payload))
    assert data[0][CSV_COLUMNS.index("capacity_percent")].value is None
    assert list(csv.reader(io.StringIO(capacity_csv(payload))))[1][CSV_COLUMNS.index("capacity_percent")] == ""
