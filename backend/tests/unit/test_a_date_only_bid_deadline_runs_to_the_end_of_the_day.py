"""A bid package deadline entered as a date (the form sends one) runs to the end of that day.

Read as midnight, every submission made on the deadline day was late and failed bid opening.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from app.modules.bid_management.service import validate_late_submission, validate_submission_pre_open


def _package(deadline: str) -> SimpleNamespace:
    return SimpleNamespace(submission_deadline=deadline)


def _submission(at: str) -> SimpleNamespace:
    return SimpleNamespace(submitted_at=at)


def test_a_submission_on_the_deadline_day_is_not_late() -> None:
    assert validate_late_submission(_submission("2026-12-19T15:30:00+00:00"), _package("2026-12-19")) is False


def test_a_submission_the_next_day_is_late() -> None:
    assert validate_late_submission(_submission("2026-12-20T00:05:00+00:00"), _package("2026-12-19")) is True


def test_a_deadline_with_a_time_is_kept_as_entered() -> None:
    package = _package("2026-12-19T12:00:00+00:00")
    assert validate_late_submission(_submission("2026-12-19T15:30:00+00:00"), package) is True


def test_pre_open_validation_accepts_a_deadline_day_submission() -> None:
    submission = SimpleNamespace(
        submitted_at="2026-12-19T15:30:00+00:00", total_amount="100", currency="EUR", id="s", completeness_score=100
    )
    _ok, errors = validate_submission_pre_open(
        submission, _package("2026-12-19"), [], [], now=datetime(2026, 12, 20, tzinfo=UTC)
    )
    assert "submission_after_deadline" not in errors
