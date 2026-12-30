"""A plain day as date_to includes the photos taken on that day."""

from datetime import datetime

from pydantic import TypeAdapter

from app.modules.daily_diary.router import DayInclusive


def test_plain_day_runs_to_its_last_moment() -> None:
    adapter = TypeAdapter(DayInclusive)

    assert adapter.validate_python("2026-03-31") == datetime(2026, 3, 31, 23, 59, 59, 999999)
    assert adapter.validate_python("2026-03-31T00:00:00") == datetime(2026, 3, 31)
