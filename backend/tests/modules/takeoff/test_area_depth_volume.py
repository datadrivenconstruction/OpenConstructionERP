"""Area measurements with a depth report a volume, unit-aware."""

from types import SimpleNamespace

import pytest

from app.modules.takeoff.service import (
    _basis_value,
    depth_in_area_units,
    effective_takeoff_quantity,
    quantity_basis,
    recompute_volume_value,
    volume_unit_for_area,
)

# 100 x 100 px square; at 10 px per unit that is 100 unit2.
SQUARE = [{"x": 0, "y": 0}, {"x": 100, "y": 0}, {"x": 100, "y": 100}, {"x": 0, "y": 100}]


def _area(**kw):
    base = {
        "type": "area",
        "measurement_unit": "m2",
        "measurement_value": 100.0,
        "volume": None,
        "perimeter": 40.0,
        "depth": None,
        "is_deduction": False,
        "metadata_": {},
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_area_without_scale_uses_stored_area_and_depth_in_feet() -> None:
    # 375 sf at 0.667 ft deep: the case that used to return no volume.
    vol = recompute_volume_value(
        measurement_type="area",
        points=[],
        scale_pixels_per_unit=None,
        depth=0.667,
        client_volume=None,
        area_unit="sf",
        base_area=375.0,
    )
    assert vol == pytest.approx(250.125)


def test_area_depth_in_inches_converts_to_feet() -> None:
    vol = recompute_volume_value(
        measurement_type="area",
        points=SQUARE,
        scale_pixels_per_unit=10.0,
        depth=8,
        client_volume=None,
        area_unit="ft2",
        depth_unit="in",
    )
    assert vol == pytest.approx(100 * 8 / 12)


def test_metric_area_with_cm_depth() -> None:
    vol = recompute_volume_value(
        measurement_type="area",
        points=SQUARE,
        scale_pixels_per_unit=10.0,
        depth=20,
        client_volume=999.0,
        area_unit="m2",
        depth_unit="cm",
    )
    assert vol == pytest.approx(20.0)


def test_area_without_depth_has_no_volume() -> None:
    vol = recompute_volume_value(
        measurement_type="area",
        points=SQUARE,
        scale_pixels_per_unit=10.0,
        depth=None,
        client_volume=50.0,
        area_unit="m2",
    )
    assert vol is None


def test_volume_type_unchanged_without_depth_unit() -> None:
    vol = recompute_volume_value(
        measurement_type="volume",
        points=SQUARE,
        scale_pixels_per_unit=10.0,
        depth=0.5,
        client_volume=None,
    )
    assert vol == pytest.approx(50.0)


def test_unit_helpers() -> None:
    assert volume_unit_for_area("sf") == "ft3"
    assert volume_unit_for_area("m²") == "m3"
    assert depth_in_area_units(20, "cm", "m2") == pytest.approx(0.2)
    assert depth_in_area_units(0.5, None, "ft2") == 0.5


def test_volume_basis_reports_cubic_unit_with_wastage() -> None:
    m = _area(measurement_unit="m2", volume=20.0, metadata_={"wastage_pct": 10})
    value, unit = effective_takeoff_quantity(m, "volume")
    assert unit == "m3"
    assert value == pytest.approx(22.0)


def test_stored_basis_and_perimeter() -> None:
    m = _area(measurement_unit="ft2", metadata_={"quantity_basis": "perimeter"})
    assert quantity_basis(m) == "perimeter"
    assert effective_takeoff_quantity(m) == (40.0, "ft")


def test_volume_basis_without_volume_has_no_quantity() -> None:
    assert effective_takeoff_quantity(_area(), "volume") == (None, None)


def test_default_basis_keeps_area() -> None:
    assert effective_takeoff_quantity(_area()) == (100.0, "m2")
    assert _basis_value(_area(), None) == (None, None, None)
