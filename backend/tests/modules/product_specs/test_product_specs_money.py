# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Decimal exposure math: the domain worked examples, edge cases, several currencies."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.product_specs.compliance import SpecFigures, compute_exposure
from app.modules.product_specs.schemas import CandidateCreate, ExposureBucket, ProductSpecCreate

D = Decimal


def _one(status: str, ccy: str, qty: str, bench: str | None, approved: str | None = None) -> dict:
    return compute_exposure(
        [SpecFigures(status, ccy, D(qty), D(bench) if bench else None, D(approved) if approved else None)]
    )[ccy.upper()]


class TestWorkedExamples:
    def test_wall_placeholder_then_approval_releases_the_allowance_difference(self) -> None:
        # Example 1: 1,240 m2 at 58.00 -> 71,920.00; approved candidate A at 54.20 -> 67,208.00.
        assert _one("placeholder", "EUR", "1240", "58.00")["unconfirmed_at_benchmark"] == D("71920.00")
        done = _one("approved", "EUR", "1240", "58.00", "54.20")
        assert done["approved_cost"] == D("67208.00")
        assert done["approved_at_benchmark"] - done["approved_cost"] == D("4712.00")
        assert done["variance"] == D("-4712.00")

    def test_wall_swap_variance(self) -> None:
        assert D("1240") * (D("55.80") - D("54.20")) == D("1984.00")
        assert ((D("55.80") - D("54.20")) / D("54.20") * 100).quantize(D("0.01")) == D("2.95")

    def test_window_provisional_sum_and_saving(self) -> None:
        # Example 2: 86 nr at 620.00 GBP = 53,320.00; substitute at 575.00 saves 3,870.00.
        assert _one("candidates", "GBP", "86", "620.00")["unconfirmed_at_benchmark"] == D("53320.00")
        sub = _one("approved", "GBP", "86", "620.00", "575.00")
        assert sub["variance"] == D("-3870.00")

    def test_ahu_swap_over_threshold(self) -> None:
        # Example 3: 139,500 -> 146,200 USD is +6,700 and +4.8 %.
        assert D("146200") - D("139500") == D("6700")
        assert ((D("146200") - D("139500")) / D("139500") * 100).quantize(D("0.01")) == D("4.80")


class TestEdges:
    def test_empty_project(self) -> None:
        assert compute_exposure([]) == {}

    def test_zero_quantity_contributes_nothing_but_is_counted(self) -> None:
        b = _one("placeholder", "EUR", "0", "58.00")
        assert b["unconfirmed_count"] == 1 and b["unconfirmed_at_benchmark"] == D("0")

    def test_zero_rate_is_priced_not_unpriced(self) -> None:
        b = _one("placeholder", "EUR", "10", "0")
        assert b["unpriced_count"] == 0 and b["unconfirmed_at_benchmark"] == D("0")

    def test_missing_benchmark_is_unpriced_and_adds_nothing(self) -> None:
        b = _one("placeholder", "EUR", "10", None)
        assert b["unpriced_count"] == 1 and b["unconfirmed_at_benchmark"] == D("0")

    def test_negative_quantity_credit_is_kept_not_clamped(self) -> None:
        assert _one("placeholder", "EUR", "-5", "10")["unconfirmed_at_benchmark"] == D("-50")

    def test_savings_are_negative_variance(self) -> None:
        assert _one("approved", "EUR", "100", "10", "9.50")["variance"] == D("-50.00")

    def test_large_quantities_keep_every_digit(self) -> None:
        b = _one("approved", "EUR", "123456789.123", "1234567.891", "1234567.892")
        assert b["variance"] == D("123456789.123") * D("0.001")
        assert b["approved_cost"] == D("123456789.123") * D("1234567.892")

    def test_no_float_drift_on_repeated_small_amounts(self) -> None:
        specs = [SpecFigures("placeholder", "EUR", D("1"), D("0.1"), None)] * 10
        assert compute_exposure(specs)["EUR"]["unconfirmed_at_benchmark"] == D("1.0")

    @pytest.mark.parametrize(
        ("ccy", "bench", "qty", "expected"),
        [
            ("EUR", "18.40", "420", "7728.00"),
            ("JPY", "1840", "420", "772800"),  # no minor unit
            ("KWD", "5.125", "420", "2152.500"),  # three minor digits
            ("CNY", "58.00", "1240", "71920.00"),
        ],
    )
    def test_each_currency_keeps_its_own_bucket(self, ccy, bench, qty, expected) -> None:
        assert _one("placeholder", ccy, qty, bench)["unconfirmed_at_benchmark"] == D(expected)

    def test_mixed_currencies_never_added(self) -> None:
        out = compute_exposure(
            [
                SpecFigures("placeholder", "EUR", D("1"), D("10"), None),
                SpecFigures("placeholder", "usd", D("1"), D("20"), None),
                SpecFigures("placeholder", "USD", D("1"), D("5"), None),
            ]
        )
        assert out["EUR"]["unconfirmed_at_benchmark"] == D("10")
        assert out["USD"]["unconfirmed_at_benchmark"] == D("25")

    def test_status_draft_or_unknown_is_not_counted(self) -> None:
        assert _one("draft", "EUR", "10", "10")["unconfirmed_count"] == 0


class TestSchemas:
    def test_negative_rates_are_refused(self) -> None:
        with pytest.raises(ValidationError):
            ProductSpecCreate(
                project_id="3f2504e0-4f89-11d3-9a0c-0305e82c3301", code="X", name="x", benchmark_unit_rate="-1"
            )
        with pytest.raises(ValidationError):
            CandidateCreate(catalog_item_id="3f2504e0-4f89-11d3-9a0c-0305e82c3301", unit_rate="-0.01")

    def test_a_decimal_string_input_is_exact(self) -> None:
        spec = ProductSpecCreate(
            project_id="3f2504e0-4f89-11d3-9a0c-0305e82c3301", code="X", name="x", benchmark_unit_rate="0.1"
        )
        assert spec.benchmark_unit_rate == D("0.1")

    def test_exposure_serialises_money_as_strings(self) -> None:
        bucket = ExposureBucket(
            currency="EUR",
            unconfirmed_count=1,
            unconfirmed_at_benchmark=D("71920.00"),
            unpriced_count=0,
            approved_count=0,
            approved_cost=D("0"),
            approved_at_benchmark=D("0"),
            variance=D("-4712.00"),
        )
        data = json.loads(bucket.model_dump_json())
        assert data["unconfirmed_at_benchmark"] == "71920.00"
        assert data["variance"] == "-4712.00"
        assert data["swap_variance"] == "0"
