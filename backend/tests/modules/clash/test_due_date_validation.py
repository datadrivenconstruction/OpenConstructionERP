# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A clash deadline is a calendar day; anything else is refused, never stored."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.modules.clash.schemas import ClashGroupActionRequest, ClashResultUpdate


@pytest.mark.parametrize("schema", [ClashResultUpdate, ClashGroupActionRequest])
@pytest.mark.parametrize("bad", ["tomorrow", "2026-13-01", "2026-02-30", "20261220", "2026-12-20T10:00"])
def test_rejects_a_value_that_is_not_a_calendar_day(schema, bad):
    with pytest.raises(ValidationError):
        schema(due_date=bad)


@pytest.mark.parametrize("schema", [ClashResultUpdate, ClashGroupActionRequest])
def test_accepts_a_day_and_blank_clears(schema):
    assert schema(due_date="2026-12-20").due_date == "2026-12-20"
    assert schema(due_date=" 2026-12-20 ").due_date == "2026-12-20"
    assert schema(due_date="").due_date == ""
    assert schema().due_date is None
