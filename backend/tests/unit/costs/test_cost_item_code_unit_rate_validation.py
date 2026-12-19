# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A catalogue row needs a real code and unit, and a rate a price can be.

Worked example: `" A-1 "` in `" m2 "` is the row `A-1` in `m2`, so it cannot sit beside `A-1`
as a second row; a blank code or unit is refused; a rate of 1e400 is not a price.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.costs.schemas import CostItemCreate, CostItemUpdate


def test_padded_code_and_unit_are_trimmed() -> None:
    item = CostItemCreate(code=" A-1 ", unit=" m2 ", rate="12.50")
    assert (item.code, item.unit) == ("A-1", "m2")
    assert item.rate == Decimal("12.50")


@pytest.mark.parametrize("field", ["code", "unit"])
def test_blank_code_or_unit_is_refused(field) -> None:
    data = {"code": "A-1", "unit": "m2", "rate": "1", field: "   "}
    with pytest.raises(ValidationError):
        CostItemCreate(**data)
    with pytest.raises(ValidationError):
        CostItemUpdate(**{field: "   "})


def test_update_trims_and_leaves_unset_alone() -> None:
    patch = CostItemUpdate(code=" B ", unit=" kg ")
    assert (patch.code, patch.unit) == ("B", "kg")
    assert CostItemUpdate().code is None


@pytest.mark.parametrize("rate", ["1e400", "1e16", "999999999999999999"])
def test_absurd_rate_is_refused(rate) -> None:
    with pytest.raises(ValidationError):
        CostItemCreate(code="A", unit="m", rate=rate)
    with pytest.raises(ValidationError):
        CostItemUpdate(rate=rate)


def test_large_but_real_rate_is_kept() -> None:
    assert CostItemCreate(code="A", unit="m", rate="250000000").rate == Decimal("250000000")


@pytest.mark.parametrize(
    "field", ["code", "description", "unit", "rate", "currency", "tags", "components", "is_active"]
)
def test_update_with_explicit_null_is_a_422_not_a_database_error(field) -> None:
    with pytest.raises(ValidationError):
        CostItemUpdate(**{field: None})


def test_update_with_null_region_still_clears_it() -> None:
    assert CostItemUpdate(region=None).model_dump(exclude_unset=True) == {"region": None}
