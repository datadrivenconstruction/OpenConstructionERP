"""Weather is stored metric and prints in the project's unit system.

An imperial project's diary shows F, mph and inches, a metric one stays as
stored, and the shared helper agrees with the frontend twin.
"""

from __future__ import annotations

import io
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pypdf import PdfReader

from app.core.weather_units import (
    relabel,
    to_display,
    to_display_rounded,
    unit_label,
    unit_system_of,
    weather_system_of,
    with_unit_template,
)
from app.modules.daily_diary.pdf_export import generate_diary_pdf
from app.modules.daily_diary.pdf_translations import weather_summary_text


def test_conversions_match_the_frontend_twin() -> None:
    assert to_display("temperature", 20, "imperial") == Decimal(68)
    assert to_display("temperature", -40, "imperial") == Decimal(-40)
    assert to_display_rounded("wind", "16.09344", "imperial") == Decimal(10)
    assert to_display_rounded("precipitation", 25.4, "imperial") == Decimal("1.00")
    assert to_display("visibility", 10, "imperial").quantize(Decimal("0.1")) == Decimal("6.2")


def test_metric_and_junk_pass_through() -> None:
    assert to_display_rounded("temperature", 20.5, "metric") == 20.5
    assert to_display_rounded("wind", None, "imperial") is None
    assert to_display("wind", "n/a", "imperial") is None


def test_project_metadata_names_the_system() -> None:
    assert unit_system_of({"unit_system": "imperial"}) == "imperial"
    assert unit_system_of({"unit_system": "furlongs"}) == "metric"
    assert unit_system_of(None) == "metric"


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"unit_system": "imperial", "weather_units": "metric"}, "metric"),
        ({"unit_system": "metric", "weather_units": "imperial"}, "imperial"),
        ({"unit_system": "imperial", "weather_units": "project"}, "imperial"),
        ({"unit_system": "imperial"}, "imperial"),
        ({}, "metric"),
        (None, "metric"),
    ],
)
def test_weather_can_be_read_apart_from_the_project_units(metadata: dict | None, expected: str) -> None:
    assert weather_system_of(metadata) == expected


def test_only_known_weather_units_are_saved() -> None:
    from app.modules.projects.schemas import ProjectUpdate

    assert ProjectUpdate(metadata={"weather_units": "project"}).metadata == {"weather_units": "project"}
    with pytest.raises(ValueError, match="weather_units"):
        ProjectUpdate(metadata={"weather_units": "kelvin"})


def test_translated_headers_and_templates_swap_only_the_unit() -> None:
    assert relabel("Wind (km/h)", "wind", "imperial") == "Wind (mph)"
    assert relabel("Ветер (км/ч)", "wind", "imperial") == "Ветер (mph)"
    assert relabel("Wind (km/h)", "wind", "metric") == "Wind (km/h)"
    assert with_unit_template("wind {value} km/h", "wind", "imperial") == "wind {value} mph"
    assert unit_label("precipitation", "imperial") == "in"


def test_summary_line_prints_imperial() -> None:
    summary = {"temp_c": 20, "wind_kmh": 16.09344, "precipitation_mm": 25.4}
    assert weather_summary_text(summary, "en", "imperial") == "68 °F, wind 10 mph, precipitation 1 in"
    assert weather_summary_text(summary, "en") == "20 °C, wind 16.1 km/h, precipitation 25.4 mm"


def _pdf_text(unit_system: str) -> str:
    diary = SimpleNamespace(
        diary_date="2026-08-30",
        status="open",
        labour_count=0,
        equipment_count=0,
        weather_summary=None,
        notes="",
        site_supervisor_id=None,
    )
    record = SimpleNamespace(
        captured_at=datetime(2026, 8, 30, 9, 0, tzinfo=UTC),
        source="manual",
        temperature_c=Decimal("20"),
        wind_speed_kmh=Decimal("16.09344"),
        precipitation_mm=Decimal("25.4"),
        conditions_text="Clear",
    )
    pdf = generate_diary_pdf(diary, project_name="Pier 9", weather_records=[record], unit_system=unit_system)
    return " ".join((page.extract_text() or "") for page in PdfReader(io.BytesIO(pdf)).pages)


@pytest.mark.parametrize(
    ("system", "present", "absent"),
    [
        ("imperial", ["(mph)", "(in)", "68"], ["(km/h)", "16.1"]),
        ("metric", ["(km/h)", "(mm)", "20", "25.4"], ["(mph)"]),
    ],
)
def test_the_diary_pdf_weather_table_follows_the_project_units(
    system: str, present: list[str], absent: list[str]
) -> None:
    text = _pdf_text(system)
    for token in present:
        assert token in text, token
    for token in absent:
        assert token not in text, token
