# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""An unknown depreciation method is refused when the unit is written, not when its value is read."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.modules.equipment.schemas import EquipmentCreate, EquipmentUpdate


def _create(**extra: object) -> EquipmentCreate:
    return EquipmentCreate(code="EX-1", name="Excavator", **extra)


@pytest.mark.parametrize("method", ["linear", "straight_line", "declining_balance", "double_declining"])
def test_every_method_the_valuation_works_out_is_accepted(method: str) -> None:
    assert _create(depreciation_method=method).depreciation_method == method
    assert EquipmentUpdate(depreciation_method=method).depreciation_method == method


def test_a_method_is_read_without_regard_to_case_or_padding() -> None:
    assert _create(depreciation_method=" Declining_Balance ").depreciation_method == "declining_balance"


def test_the_default_is_linear_and_an_update_may_leave_it_out() -> None:
    assert _create().depreciation_method == "linear"
    assert EquipmentUpdate().depreciation_method is None


@pytest.mark.parametrize("method", ["sum_of_years", "", "units_of_production"])
def test_an_unknown_method_fails_validation_so_the_api_answers_422(method: str) -> None:
    with pytest.raises(ValidationError):
        _create(depreciation_method=method)
    with pytest.raises(ValidationError):
        EquipmentUpdate(depreciation_method=method)
