"""Pareto / ABC ranking of a bill's positions."""

from __future__ import annotations

from decimal import Decimal

from app.modules.boq.abc_report import build_abc_report


def _row(i: int, total: str) -> dict:
    return {"id": f"p{i}", "ordinal": str(i), "description": f"Item {i}", "unit": "m", "total": total}


def test_the_position_crossing_eighty_percent_stays_in_class_a() -> None:
    report = build_abc_report([_row(1, "75"), _row(2, "10"), _row(3, "10"), _row(4, "5")])
    assert [p.abc_class for p in report.positions] == ["A", "A", "B", "C"]
    assert report.positions[0].share_pct == Decimal("75.00")
    assert report.positions[-1].cumulative_pct == Decimal("100.00")
    assert report.grand_total == Decimal("100.00")
    assert {c.abc_class: c.positions for c in report.classes} == {"A": 2, "B": 1, "C": 1}


def test_ranking_is_by_total_and_unpriced_positions_are_left_out() -> None:
    report = build_abc_report([_row(1, "5"), _row(2, "0"), _row(3, "95")])
    assert [p.position_id for p in report.positions] == ["p3", "p1"]


def test_an_unpriced_bill_gives_an_empty_report() -> None:
    report = build_abc_report([_row(1, "0")])
    assert report.positions == []
    assert report.grand_total == Decimal("0.00")
    assert all(c.share_pct == Decimal("0") for c in report.classes)


def test_the_report_route_is_mounted_on_the_bill() -> None:
    from app.modules.boq.router import router

    assert any(getattr(r, "path", "").endswith("/boqs/{boq_id}/abc-report/") for r in router.routes)
