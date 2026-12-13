"""The suite clock: a marked test sees SUITE_CLOCK, an unmarked one sees the real clock."""

from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.calendar_day import utc_today
from tests.conftest import SUITE_CLOCK


@pytest.mark.frozen_clock
def test_marked_test_sees_the_suite_clock_everywhere():
    now = datetime.now(UTC)
    assert SUITE_CLOCK <= now < SUITE_CLOCK + timedelta(minutes=5)
    assert now.date() == SUITE_CLOCK.date()
    assert utc_today() == SUITE_CLOCK.date()
    assert date.today() == SUITE_CLOCK.astimezone().date()  # noqa: DTZ011
    assert abs(time.time() - SUITE_CLOCK.timestamp()) < 300


@pytest.mark.frozen_clock
def test_the_clock_keeps_ticking():
    first = datetime.now(UTC)
    time.sleep(0.02)
    assert datetime.now(UTC) > first


def test_unmarked_test_sees_the_real_clock():
    assert abs((datetime.now(UTC) - datetime.fromtimestamp(time.time(), UTC)).total_seconds()) < 5
    assert datetime.now(UTC).year >= 2026
    assert utc_today() == datetime.now(UTC).date()
