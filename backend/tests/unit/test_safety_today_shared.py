"""Safety dashboard and HSE KPI count "days without" to the same calendar day."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from unittest.mock import patch

from app.modules.hse_advanced.service import days_without_lti
from app.modules.safety._dateutil import incident_today


def test_incident_today_is_the_utc_day() -> None:
    # 23:30 in New York on the 19th is already the 20th in UTC.
    new_york = timezone(timedelta(hours=-5))
    assert incident_today(datetime(2026, 12, 19, 23, 30, tzinfo=new_york)) == date(2026, 12, 20)
    # 00:30 in Tokyo on the 20th is still the 19th in UTC.
    tokyo = timezone(timedelta(hours=9))
    assert incident_today(datetime(2026, 12, 20, 0, 30, tzinfo=tokyo)) == date(2026, 12, 19)
    assert incident_today(datetime(2026, 12, 19, 12, 0)) == date(2026, 12, 19)
    assert incident_today(datetime(2026, 12, 19, 12, 0, tzinfo=UTC)) == date(2026, 12, 19)


def test_hse_days_without_lti_counts_to_the_shared_day() -> None:
    with patch("app.modules.hse_advanced.service.incident_today", return_value=date(2026, 12, 20)):
        assert days_without_lti(["2026-12-15"]) == 5
