"""The measurement export names the sheet, the polygon and the origin of each number."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace as NS

from app.modules.takeoff.router import _render_measurements_csv
from app.modules.takeoff.service import TakeoffService


def _measurement() -> NS:
    return NS(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        document_id="doc-1",
        page=3,
        type="area",
        group_name="Bodenplatte Größe",
        group_color=None,
        annotation="Ñandú 12,5 m²",
        measurement_value=Decimal("125.5"),
        measurement_unit="m2",
        depth=Decimal("0.25"),
        volume=Decimal("31.375"),
        perimeter=None,
        count_value=None,
        scale_pixels_per_unit=42.5,
        scale_source="calibrated",
        linked_boq_position_id=None,
        is_deduction=False,
        points=[{"x": 0.1, "y": 0.2}, {"x": 0.9, "y": 0.2}, {"x": 0.9, "y": 0.8}],
        drawing_number="A-101",
        drawing_title="Grundriss EG",
        drawing_revision="C",
        source="ai_plan_read",
        confidence=0.87,
        review_status="confirmed",
        created_by="u1",
        created_at=datetime(2026, 1, 2, tzinfo=UTC),
    )


class _Repo:
    async def all_for_project(self, project_id):  # noqa: ANN001, ANN201
        return [_measurement()]


def _rows(fmt: str) -> list[dict]:
    service = TakeoffService.__new__(TakeoffService)
    service.measurement_repo = _Repo()
    return asyncio.run(service.export_measurements(uuid.uuid4(), fmt=fmt))


def test_csv_rows_carry_the_polygon_the_sheet_and_the_origin() -> None:
    parsed = list(csv.DictReader(io.StringIO(_render_measurements_csv(_rows("csv")))))[0]

    assert json.loads(parsed["points"]) == _measurement().points
    assert (parsed["drawing_number"], parsed["drawing_revision"]) == ("A-101", "C")
    assert parsed["drawing_title"] == "Grundriss EG"
    assert parsed["scale_source"] == "calibrated"
    assert (parsed["source"], parsed["confidence"], parsed["review_status"]) == ("ai_plan_read", "0.87", "confirmed")
    assert parsed["annotation"] == "Ñandú 12,5 m²"
    assert parsed["volume"] == "31.375"


def test_json_rows_keep_the_polygon_as_a_list() -> None:
    assert _rows("json")[0]["points"] == _measurement().points
