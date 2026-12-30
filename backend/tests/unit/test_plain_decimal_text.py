"""A whole number of tens reads as 10, never as 1E+1."""

from decimal import Decimal
from types import SimpleNamespace

from app.modules.rebar_schedule.bbs import totals_by_diameter
from app.modules.takeoff.materials.templates import _fmt


def test_rebar_totals_write_the_diameter_plainly() -> None:
    row = SimpleNamespace(
        diameter_mm=Decimal("10.0"), members_count=1, bars_per_member=2, total_length_m="3", weight_kg="1.85"
    )

    assert str(totals_by_diameter([row])[0]["diameter_mm"]) == "10"


def test_material_parameter_is_written_plainly() -> None:
    assert str(_fmt(Decimal("100.00"))) == "100"
