"""T10 (pure part): a position fed by a measurement follows the shape, and the change is decided exactly."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from app.modules.boq.measurement_link import (
    CHANGED,
    SKIPPED_NO_VALUE,
    SKIPPED_UNIT,
    SKIPPED_UNLINKED,
    UNCHANGED,
    measurement_quantity,
    plan_change,
    plan_change_many,
    short_description,
)


def _m(**kw):
    base = {
        "type": "area",
        "measurement_value": Decimal("120.5"),
        "measurement_unit": "m2",
        "is_deduction": False,
        "annotation": "Lawn north",
        "group_name": "Softscape",
        "drawing_number": "L-101",
        "page": 2,
        "volume": None,
        "count_value": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_an_area_reads_its_measured_value() -> None:
    assert measurement_quantity(_m()) == Decimal("120.5")


def test_a_count_of_zero_is_a_real_count() -> None:
    assert measurement_quantity(_m(type="count", count_value=0, measurement_value=None)) == Decimal("0")


def test_a_volume_prefers_the_volume_column() -> None:
    assert measurement_quantity(_m(type="volume", volume=Decimal("8.25"))) == Decimal("8.25")


def test_a_deduction_or_an_empty_measurement_has_no_quantity() -> None:
    assert measurement_quantity(_m(is_deduction=True)) is None
    assert measurement_quantity(_m(measurement_value=None)) is None


def test_editing_the_shape_changes_the_quantity() -> None:
    first = plan_change("0", "m2", _m(measurement_value=Decimal("100")))
    assert (first.outcome, first.old_quantity, first.new_quantity) == (CHANGED, "0", "100")
    second = plan_change("100", "m2", _m(measurement_value=Decimal("112.4")))
    assert (second.outcome, second.old_quantity, second.new_quantity) == (CHANGED, "100", "112.4")


def test_the_same_figure_is_not_a_change() -> None:
    assert plan_change("120.5", "m2", _m()).outcome == UNCHANGED
    assert plan_change("120.50", "m2", _m()).outcome == UNCHANGED


def test_the_value_is_restated_in_the_position_unit() -> None:
    change = plan_change("0", "ft2", _m(measurement_value=Decimal("10")))
    assert change.outcome == CHANGED
    assert Decimal(change.new_quantity) > Decimal("107")  # 10 m2 is about 107.64 sf


def test_incompatible_units_leave_the_position_alone() -> None:
    assert plan_change("5", "m3", _m()).outcome == SKIPPED_UNIT


def test_a_measurement_without_value_never_zeroes_a_quantity() -> None:
    assert plan_change("5", "m2", _m(measurement_value=None)).outcome == SKIPPED_NO_VALUE


def test_a_short_description_names_the_label_and_the_sheet() -> None:
    assert short_description(_m()) == "Lawn north (L-101)"
    assert short_description(_m(annotation="", drawing_number="")) == "Softscape (p. 2)"
    assert short_description(_m(annotation="", group_name="", drawing_number="", page=None)) == "Area"


def test_a_position_fed_by_two_shapes_takes_their_sum() -> None:
    change = plan_change_many("500", "m2", [_m(measurement_value=Decimal("30")), _m(measurement_value=Decimal("4.84"))])
    assert (change.outcome, change.old_quantity, change.new_quantity) == (CHANGED, "500", "34.84")


def test_one_shape_without_value_leaves_the_position_alone_and_is_named() -> None:
    change = plan_change_many("5", "m2", [_m(measurement_value=Decimal("7")), _m(id="blank", measurement_value=None)])
    assert (change.outcome, change.blocked_by, change.new_quantity) == (SKIPPED_NO_VALUE, "blank", "")


def test_an_opening_next_to_a_shape_is_left_out_of_the_sum() -> None:
    shapes = [_m(measurement_value=Decimal("7")), _m(measurement_value=Decimal("2"), is_deduction=True)]
    assert plan_change_many("5", "m2", shapes).new_quantity == "7"
    assert plan_change_many("5", "m2", shapes[1:]).outcome == SKIPPED_UNLINKED


def test_one_incompatible_shape_leaves_the_position_alone() -> None:
    change = plan_change_many("5", "m2", [_m(), _m(type="volume", volume=Decimal("2"), measurement_unit="m3")])
    assert change.outcome == SKIPPED_UNIT


def test_a_single_shape_plans_like_plan_change() -> None:
    assert plan_change_many("100", "m2", [_m()]) == plan_change("100", "m2", _m())
