"""Pay-application lines suggested from measured progress (pure rules)."""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.modules.contracts.service import CONTRACT_CLAUSE_TEMPLATES
from app.modules.subcontractors import progress_suggestion as ps

WP = str(uuid.uuid4())


def _pkg(**kw):
    base = {
        "id": WP,
        "name": "Slab",
        "planned_value": Decimal("10000"),
        "contract_line_id": uuid.uuid4(),
        "has_position": True,
        "percent": Decimal("40"),
    }
    return {**base, **kw}


def test_suggests_earned_value_less_prior_billing() -> None:
    out = ps.suggest_lines([_pkg()], {WP: Decimal("1500")})
    item = out["items"][0]
    assert item["earned_to_date"] == Decimal("4000.00")
    assert item["suggested_amount"] == Decimal("2500.00")
    assert out["total_suggested"] == Decimal("2500.00")
    assert item["over_billed"] is False


def test_over_billed_package_suggests_zero_and_is_flagged() -> None:
    item = ps.suggest_lines([_pkg()], {WP: Decimal("5000")})["items"][0]
    assert item["suggested_amount"] == Decimal("0")
    assert item["over_billed"] is True


def test_percent_is_clamped_to_100() -> None:
    item = ps.suggest_lines([_pkg(percent=Decimal("140"))], {})["items"][0]
    assert item["earned_to_date"] == Decimal("10000.00")


def test_unlinked_packages_are_skipped_with_a_reason() -> None:
    cases = {
        ps.SKIP_NO_SOV_LINE: _pkg(contract_line_id=None),
        ps.SKIP_NO_POSITION: _pkg(has_position=False),
        ps.SKIP_NO_PROGRESS: _pkg(percent=None),
        ps.SKIP_NO_VALUE: _pkg(planned_value=Decimal("0")),
    }
    for reason, pkg in cases.items():
        out = ps.suggest_lines([pkg], {})
        assert out["items"] == []
        assert out["skipped"][0]["reason"] == reason


def test_billed_counts_approved_when_approved_and_skips_rejected() -> None:
    line = lambda c, a: {"work_package_id": WP, "claimed_amount": c, "approved_amount": a}  # noqa: E731
    apps = [
        {"id": "a1", "status": "paid", "lines": [line(1000, 900)]},
        {"id": "a2", "status": "submitted", "lines": [line(500, 0)]},
        {"id": "a3", "status": "rejected", "lines": [line(700, 0)]},
        {"id": "a4", "status": "submitted", "lines": [line(300, 0)]},
    ]
    assert ps.billed_by_package(apps)[WP] == Decimal("1700")
    assert ps.billed_by_package(apps, exclude_application_id="a4")[WP] == Decimal("1400")


def test_vob_and_fidic_2017_templates_are_registered() -> None:
    for code in ("vob_b_2016", "fidic_red_2017", "fidic_yellow_2017", "fidic_silver_2017"):
        assert CONTRACT_CLAUSE_TEMPLATES[code]["key_clauses"]
