# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Planned billing by month: every line shared out to the last cent."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal as D

from app.modules.contracts.sov_spend_plan import PlanLine, as_payload, days_by_month, plan_months

P1, P2 = uuid.uuid4(), uuid.uuid4()
JAN = (date(2027, 1, 1), date(2027, 1, 31))
OVER = (date(2027, 1, 22), date(2027, 2, 10))
CENT = D("0.01")


def test_worked_example() -> None:
    plan = plan_months([PlanLine("A", D(500), [(P1, D(100)), (P2, D(150))])], {P1: [JAN], P2: [OVER]}, CENT)
    assert plan.months == {"2027-01": D("350"), "2027-02": D("150")}
    assert plan.undated == 0


def test_days_cross_a_year_and_a_milestone_counts_one_day() -> None:
    assert days_by_month([(date(2026, 12, 31), date(2027, 1, 2))]) == {"2026-12": 1, "2027-01": 2}
    assert days_by_month([(date(2027, 1, 5), date(2027, 1, 5))]) == {"2027-01": 1}


def test_a_remainder_is_never_lost() -> None:
    spans = {P1: [(date(2027, 1, 1), date(2027, 3, 31))]}
    plan = plan_months([PlanLine("A", D("100.01"), [(P1, D(7))])], spans, CENT)
    assert plan.total == D("100.01")
    assert len(plan.months) == 3


def test_what_has_no_dates_stays_visible() -> None:
    lines = [PlanLine("A", D(100), [(P1, D(1)), (P2, D(3))]), PlanLine("INS", D(40))]
    plan = plan_months(lines, {P1: [JAN]}, CENT)
    assert plan.months == {"2027-01": D(25)}
    assert (plan.undated, plan.undated_lines, plan.total) == (D(115), ["A", "INS"], D(140))


def test_a_credit_line_and_an_unpriced_position() -> None:
    plan = plan_months(
        [PlanLine("CR", D("-60"), [(P1, D("-60"))]), PlanLine("Z", D(10), [(P1, D(0))])], {P1: [JAN]}, CENT
    )
    assert plan.months == {"2027-01": D("-50")}


def test_payload_runs_the_total() -> None:
    plan = plan_months([PlanLine("A", D(500), [(P1, D(100)), (P2, D(150))])], {P1: [JAN], P2: [OVER]}, CENT)
    assert [m["cumulative"] for m in as_payload(plan, "EUR")["months"]] == ["350.0000", "500.0000"]
