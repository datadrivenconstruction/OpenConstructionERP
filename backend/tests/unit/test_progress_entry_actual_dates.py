"""The 4D progress entry checks its actual dates like the v1 progress update does.

Free text such as ``12/05/2026`` was stored and then compared as a string when
the earliest start and latest finish were rolled onto the activity.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.modules.schedule.router_4d import ProgressEntryRequest


@pytest.mark.parametrize("field", ["actual_start_date", "actual_finish_date"])
def test_non_iso_actual_date_is_refused(field: str) -> None:
    with pytest.raises(ValidationError):
        ProgressEntryRequest(progress_percent=10, **{field: "12/05/2026"})


def test_finish_before_start_is_refused() -> None:
    with pytest.raises(ValidationError):
        ProgressEntryRequest(progress_percent=100, actual_start_date="2026-05-10", actual_finish_date="2026-05-01")


def test_timestamp_is_reduced_to_its_day() -> None:
    body = ProgressEntryRequest(
        progress_percent=100, actual_start_date="2026-05-01T08:00:00Z", actual_finish_date="2026-05-03"
    )
    assert (body.actual_start_date, body.actual_finish_date) == ("2026-05-01", "2026-05-03")
