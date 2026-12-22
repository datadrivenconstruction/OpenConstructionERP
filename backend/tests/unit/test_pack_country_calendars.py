"""Working week and public holidays for the pack countries that had no calendar."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from app.core.calendar import _HOLIDAY_FUNCS, _WORKING_WEEK, _get_holidays, is_working_day

NEW = ("BE", "HR", "GR", "HK", "ID", "IE", "RO", "SN", "SG")
SEED = Path(__file__).resolve().parents[2] / "app/modules/i18n_foundation/seed_data/work_calendars.json"


@pytest.mark.parametrize("code", NEW)
def test_registered_in_both_registries_with_a_monday_to_friday_week(code: str) -> None:
    assert code in _HOLIDAY_FUNCS
    assert _WORKING_WEEK[code] == frozenset({0, 1, 2, 3, 4})


@pytest.mark.parametrize(
    ("code", "holiday"),
    [
        ("BE", date(2026, 7, 21)),
        ("BE", date(2026, 5, 14)),  # Ascension
        ("IE", date(2026, 2, 2)),  # St Brigid's Day
        ("IE", date(2026, 10, 26)),  # last Monday of October
        ("GR", date(2026, 4, 10)),  # Orthodox Good Friday
        ("RO", date(2026, 4, 13)),  # Orthodox Easter Monday
        ("HR", date(2026, 5, 30)),
        ("HK", date(2026, 2, 18)),
        ("HK", date(2026, 4, 7)),  # day after Ching Ming, chained past Easter Monday
        ("SG", date(2026, 11, 9)),  # Deepavali on a Sunday moves to Monday
        ("ID", date(2026, 8, 17)),
        ("SN", date(2026, 4, 4)),
    ],
)
def test_known_holiday_is_not_a_working_day(code: str, holiday: date) -> None:
    assert holiday in _get_holidays(code, 2026)
    assert not is_working_day(holiday, code)


@pytest.mark.parametrize("code", NEW)
def test_weekend_and_an_ordinary_day(code: str) -> None:
    assert not is_working_day(date(2026, 9, 5), code)  # Saturday
    assert is_working_day(date(2026, 9, 2), code)  # an ordinary Wednesday


@pytest.mark.parametrize("code", NEW)
def test_seed_row_matches_the_engine(code: str) -> None:
    rows = [r for r in json.loads(SEED.read_text(encoding="utf-8")) if r["country_code"] == code]
    assert len(rows) == 1
    assert rows[0]["work_days"] == [1, 2, 3, 4, 5]
    seeded = {date.fromisoformat(e["date"]) for e in rows[0]["exceptions"]}
    assert seeded == set(_get_holidays(code, 2026))
