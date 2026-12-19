"""UAE data: FTA late-payment penalty history and the 2026 public holidays."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import app.modules.i18n_foundation as _i18n
from app.modules.property_dev.tax_engine import compute_late_interest

_SEED = Path(_i18n.__file__).parent / "seed_data" / "work_calendars.json"


def test_penalty_is_14_percent_simple_from_the_amendment_date() -> None:
    # 100,000 x 14 % x 73 / 365 = 2,800.00
    got = compute_late_interest(Decimal("100000"), "AE", due_date=date(2026, 5, 1), paid_date=date(2026, 7, 13))
    assert got == Decimal("2800.00")


def test_accrual_ending_before_the_amendment_keeps_the_old_placeholder() -> None:
    # 100,000 x 9 % x 73 / 365 = 1,800.00
    got = compute_late_interest(Decimal("100000"), "AE", due_date=date(2026, 1, 1), paid_date=date(2026, 3, 15))
    assert got == Decimal("100000") * Decimal("0.09") * 73 / 365


def test_penalty_switches_on_the_amendment_day() -> None:
    before = compute_late_interest(Decimal("36500"), "AE", days_overdue=10, effective_on=date(2026, 4, 13))
    after = compute_late_interest(Decimal("36500"), "AE", days_overdue=10, effective_on=date(2026, 4, 14))
    assert (before, after) == (Decimal("90.00"), Decimal("140.00"))


def _ae_exceptions() -> dict[str, dict]:
    rows = json.loads(_SEED.read_text(encoding="utf-8"))
    ae = next(r for r in rows if r["country_code"] == "AE" and r["year"] == "2026")
    return {e["date"]: e for e in ae["exceptions"]}


def test_uae_2026_has_no_commemoration_day() -> None:
    assert "2026-11-30" not in _ae_exceptions()


def test_uae_2026_eid_al_fitr_break_is_19_to_22_march() -> None:
    ex = _ae_exceptions()
    march = sorted(d for d in ex if d.startswith("2026-03"))
    assert march == ["2026-03-19", "2026-03-20", "2026-03-21", "2026-03-22"]
    assert "Ramadan Day 30" in ex["2026-03-19"]["name"]["en"]
    assert ex["2026-03-20"]["name"]["en"] == "Eid al-Fitr Day 1"
    assert ex["2026-03-22"]["name"]["en"] == "Eid al-Fitr Day 3"
