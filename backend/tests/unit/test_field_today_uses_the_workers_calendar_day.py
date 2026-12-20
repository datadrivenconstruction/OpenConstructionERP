"""The field Today screen picks the worker's calendar day, not the UTC one."""

from __future__ import annotations

from datetime import date

import pytest

from app.modules.field_diary.router import _field_today_iso

UTC_DAY = date(2026, 12, 20)


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        ("2026-12-21", "2026-12-21"),  # Sydney morning: UTC is still the 20th
        ("2026-12-19", "2026-12-19"),  # California evening: UTC is already the 20th
        ("2026-12-20", "2026-12-20"),
        (None, "2026-12-20"),
        ("", "2026-12-20"),
        ("not-a-day", "2026-12-20"),
        ("2026-12-25", "2026-12-20"),  # a phone clock days off falls back to UTC
    ],
)
def test_today_follows_the_phone_within_a_day_of_utc(sent: str | None, expected: str) -> None:
    assert _field_today_iso(sent, UTC_DAY) == expected
