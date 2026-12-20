"""2026 and 2027 holiday sets held to the published official lists.

Sources: GOV.UK bank-holidays.json (England and Wales); OPM federal holidays
(US); DoPT O.M. 12/2/2023-JCA of 03.07.2025 and 16.07.2026 (India, Delhi
closed holidays); UAE Cabinet Resolution No. 27 of 2024 and the MOHRE
announcement of 26-29 May 2026, the u.ae list and the 2026 FAHR/MOHRE
announcements; Austrian Feiertagsruhegesetz section 7.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.core import calendar as cal
from app.core.calendar import _get_holidays, add_working_days, is_working_day


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    cal._holiday_cache.clear()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (
            2026,
            {
                date(2026, 1, 1),
                date(2026, 4, 3),
                date(2026, 4, 6),
                date(2026, 5, 4),
                date(2026, 5, 25),
                date(2026, 8, 31),
                date(2026, 12, 25),
                date(2026, 12, 28),  # Boxing Day (substitute day)
            },
        ),
        (
            2027,
            {
                date(2027, 1, 1),
                date(2027, 3, 26),
                date(2027, 3, 29),
                date(2027, 5, 3),
                date(2027, 5, 31),
                date(2027, 8, 30),
                date(2027, 12, 27),  # Christmas Day (substitute day)
                date(2027, 12, 28),  # Boxing Day (substitute day)
            },
        ),
    ],
)
def test_uk_bank_holidays_match_gov_uk(year: int, expected: set[date]) -> None:
    assert _get_holidays("GB", year) == expected


@pytest.mark.unit
def test_uk_substitute_day_moves_a_working_day_deadline() -> None:
    # Thursday 24 Dec 2026 + 1 working day: 25th Christmas, weekend, 28th substitute -> Tue 29th.
    assert is_working_day(date(2026, 12, 28), "GB") is False
    assert add_working_days(date(2026, 12, 24), 1, "GB") == date(2026, 12, 29)


@pytest.mark.unit
def test_us_new_year_2028_is_observed_on_31_december_2027() -> None:
    assert date(2027, 12, 31) in _get_holidays("US", 2027)
    assert is_working_day(date(2027, 12, 31), "US") is False
    # Never filed into the wrong year's set.
    assert all(d.year == 2022 for d in _get_holidays("US", 2022))
    assert date(2021, 12, 31) in _get_holidays("US", 2021)


@pytest.mark.unit
def test_us_2026_independence_day_observed_on_friday() -> None:
    assert date(2026, 7, 3) in _get_holidays("US", 2026)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("day", "label"),
    [
        (date(2026, 3, 4), "Holi 2026"),
        (date(2026, 11, 8), "Diwali 2026"),
        (date(2027, 3, 23), "Holi 2027"),
        (date(2027, 10, 29), "Diwali 2027"),
    ],
)
def test_india_lunisolar_days_match_dopt(day: date, label: str) -> None:
    assert day in _get_holidays("IN", day.year), label


@pytest.mark.unit
def test_india_holi_2027_is_not_the_day_before() -> None:
    assert date(2027, 3, 22) not in _get_holidays("IN", 2027)


@pytest.mark.unit
def test_uae_2026_arafah_and_eid_al_adha_match_mohre() -> None:
    holidays = _get_holidays("AE", 2026)
    for day in (26, 27, 28, 29):
        assert date(2026, 5, day) in holidays
    assert date(2026, 5, 30) not in holidays  # 13 Dhu al-Hijjah is not a holiday


@pytest.mark.unit
def test_uae_eid_span_is_sourced() -> None:
    assert cal._EID_SPANS["AE"].sourced is True
    assert "AE" not in cal._PLACEHOLDER_SPANS


@pytest.mark.unit
def test_austria_has_its_own_holidays_not_germanys() -> None:
    at = _get_holidays("AT", 2026)
    assert date(2026, 10, 3) not in at  # German Unity Day is a working day in Austria
    assert date(2026, 4, 3) not in at  # Good Friday is not a statutory day since 2019
    for day in (
        date(2026, 1, 6),
        date(2026, 6, 4),  # Corpus Christi
        date(2026, 8, 15),
        date(2026, 10, 26),
        date(2026, 11, 1),
        date(2026, 12, 8),
    ):
        assert day in at
    assert is_working_day(date(2026, 10, 26), "AT") is False
    assert is_working_day(date(2026, 10, 2), "AT") is True
    assert len(_get_holidays("AT", 2027)) == 13


@pytest.mark.unit
def test_uae_2026_matches_the_announced_holidays() -> None:
    expected = {
        date(2026, 1, 1),
        *(date(2026, 3, d) for d in (19, 20, 21, 22)),  # Ramadan day 30 and Eid al-Fitr
        *(date(2026, 5, d) for d in (26, 27, 28, 29)),  # Arafah and Eid al-Adha
        date(2026, 6, 15),  # Hijri New Year, moved to Monday
        date(2026, 8, 28),  # Prophet's Birthday, moved to Friday
        date(2026, 12, 2),
        date(2026, 12, 3),
    }
    assert _get_holidays("AE", 2026) == expected


@pytest.mark.unit
def test_uae_has_no_separate_commemoration_day() -> None:
    for year in (2026, 2027):
        assert date(year, 12, 1) not in _get_holidays("AE", year)
