"""The week board prints as a PDF and the daily plan carries phone numbers."""

from __future__ import annotations

import uuid
from datetime import date

from app.modules.dispatch.pdf import render_daily_plan, render_week


def test_week_pdf_renders_cards_and_empty_board() -> None:
    loc = uuid.uuid4()
    days = [
        {"day": date(2026, 12, 7 + i), "placements": [{"location_id": loc, "start_time": "07:00", "label": "Crew <A>"}]}
        for i in range(7)
    ]
    assert render_week(date(2026, 12, 7), ["Site 1"], [loc], days).startswith(b"%PDF")
    assert render_week(date(2026, 12, 7), [], [], days).startswith(b"%PDF")


def test_daily_plan_pdf_accepts_phone_fields() -> None:
    plan = {
        "foreman": "Ali",
        "foreman_phone": "+971 50 000 0000",
        "lines": [{"start_time": "07:00", "location": "A", "who_or_what": "Crew", "operator_phone": "+971 55 111"}],
    }
    assert render_daily_plan(date(2026, 12, 8), [plan]).startswith(b"%PDF")
