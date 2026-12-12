# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure product-spec logic: compliance, approval rules, exposure math, rules."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.validation.engine import ValidationContext
from app.modules.product_specs.compliance import (
    ApprovalError,
    SpecFigures,
    check_approval,
    check_param,
    compute_exposure,
    evaluate_compliance,
)
from app.modules.product_specs.validators import (
    CandidateCurrencyRule,
    NoncompliantApprovalRule,
    PerformanceWithoutParamsRule,
    PlaceholderPastStageRule,
    SelfApprovalRule,
    UnlinkedSpecRule,
    VarianceOverThresholdRule,
)

# A gypsum board spec: 12.5 mm or thicker, fire class EI30 or EI60, A1/A2 reaction.
PARAMS = [
    {"name": "thickness", "constraint": "min", "value": "12.5", "unit": "mm"},
    {"name": "fire_rating", "constraint": "in", "value": ["EI30", "EI60"], "unit": ""},
    {"name": "reaction_to_fire", "constraint": "equals", "value": "A2", "unit": ""},
]


class TestCompliance:
    def test_compliant_item_passes_every_param(self) -> None:
        specs = {"Thickness": {"value": 15, "unit": "mm"}, "fire_rating": "EI60", "reaction_to_fire": "a2"}
        result = evaluate_compliance(PARAMS, specs)
        assert result["overall"] == "pass"
        assert [p["result"] for p in result["params"]] == ["pass", "pass", "pass"]

    def test_thinner_board_fails(self) -> None:
        specs = {"thickness": "9.5", "fire_rating": "EI30", "reaction_to_fire": "A2"}
        result = evaluate_compliance(PARAMS, specs)
        assert result["overall"] == "fail"
        assert result["params"][0]["result"] == "fail"

    def test_missing_param_is_unknown_not_fail(self) -> None:
        result = evaluate_compliance(PARAMS, {"thickness": "12.5", "fire_rating": "EI30"})
        assert result["overall"] == "unknown"
        assert result["params"][2]["reason"] == "not_stated"

    def test_fail_beats_unknown(self) -> None:
        assert evaluate_compliance(PARAMS, {"thickness": "10"})["overall"] == "fail"

    def test_unit_mismatch_is_unknown(self) -> None:
        row = check_param(PARAMS[0], {"thickness": {"value": "1.5", "unit": "cm"}})
        assert (row["result"], row["reason"]) == ("unknown", "unit_mismatch")

    def test_boundary_is_inclusive_and_decimal_exact(self) -> None:
        assert check_param(PARAMS[0], {"thickness": "12.50"})["result"] == "pass"
        assert check_param({"name": "u", "constraint": "max", "value": "0.1"}, {"u": "0.1000"})["result"] == "pass"

    def test_between_and_exists(self) -> None:
        between = {"name": "density", "constraint": "between", "value": [600, 800]}
        assert check_param(between, {"density": 700})["result"] == "pass"
        assert check_param(between, {"density": 900})["result"] == "fail"
        assert check_param({"name": "ce_mark", "constraint": "exists"}, {"ce_mark": "yes"})["result"] == "pass"

    def test_non_numeric_value_for_min_is_unknown(self) -> None:
        assert check_param(PARAMS[0], {"thickness": "thick"})["reason"] == "not_numeric"

    def test_optional_param_never_decides(self) -> None:
        params = [*PARAMS[:1], {"name": "colour", "constraint": "equals", "value": "white", "mandatory": False}]
        result = evaluate_compliance(params, {"thickness": 15, "colour": "grey"})
        assert result["overall"] == "pass"
        assert result["params"][1]["result"] == "fail"

    def test_no_params_passes(self) -> None:
        assert evaluate_compliance([], {"x": 1})["overall"] == "pass"


class TestApproval:
    def _call(self, **kw: object) -> None:
        args = {
            "spec_status": "candidates",
            "compliance_overall": "pass",
            "candidate_decision": "pending",
            "override_reason": None,
            "change_reason": None,
            "is_supplier_change": False,
        }
        args.update(kw)
        check_approval(**args)  # type: ignore[arg-type]

    def test_compliant_candidate_approves(self) -> None:
        self._call()

    @pytest.mark.parametrize("overall", ["fail", "unknown"])
    def test_noncompliant_needs_override(self, overall: str) -> None:
        with pytest.raises(ApprovalError) as exc:
            self._call(compliance_overall=overall)
        assert exc.value.code == "override_required"
        self._call(compliance_overall=overall, override_reason="Engineer accepted EI45 by test report")

    def test_blank_override_is_no_override(self) -> None:
        with pytest.raises(ApprovalError):
            self._call(compliance_overall="fail", override_reason="   ")

    def test_supplier_change_needs_reason(self) -> None:
        with pytest.raises(ApprovalError) as exc:
            self._call(spec_status="approved", is_supplier_change=True)
        assert exc.value.code == "change_reason_required"
        self._call(spec_status="approved", is_supplier_change=True, change_reason="Lead time 12 weeks")

    def test_substitution_after_order_needs_reason(self) -> None:
        with pytest.raises(ApprovalError) as exc:
            self._call(spec_status="procured", is_supplier_change=True)
        assert exc.value.code == "change_reason_required"
        self._call(spec_status="procured", is_supplier_change=True, change_reason="Manufacturer delay")

    def test_proposer_never_approves(self) -> None:
        with pytest.raises(ApprovalError) as exc:
            self._call(proposer_id="u1", approver_id="u1")
        assert exc.value.code == "self_approval"
        self._call(proposer_id="u1", approver_id="u2")
        self._call(proposer_id=None, approver_id="u2")

    def test_rejected_candidate_cannot_be_approved(self) -> None:
        with pytest.raises(ApprovalError) as exc:
            self._call(candidate_decision="rejected")
        assert exc.value.code == "candidate_rejected"


class TestExposure:
    def test_worked_example(self) -> None:
        # 420 m2 board at benchmark 18.40 still open; 120 m2 tiles approved at 31.15
        # against a 29.00 benchmark; one placeholder without any benchmark.
        specs = [
            SpecFigures("placeholder", "EUR", Decimal("420"), Decimal("18.40"), None),
            SpecFigures("approved", "EUR", Decimal("120"), Decimal("29.00"), Decimal("31.15")),
            SpecFigures("candidates", "eur", Decimal("10"), None, None),
            SpecFigures("procured", "EUR", Decimal("3"), None, Decimal("100")),
        ]
        out = compute_exposure(specs)
        eur = out["EUR"]
        assert eur["unconfirmed_count"] == 2
        assert eur["unpriced_count"] == 1
        assert eur["unconfirmed_at_benchmark"] == Decimal("7728.000")
        assert eur["approved_count"] == 2
        assert eur["approved_cost"] == Decimal("4038.00")
        assert eur["approved_at_benchmark"] == Decimal("3480.00")
        # The procured spec has no benchmark: it adds cost but never variance.
        assert eur["variance"] == Decimal("258.00")

    def test_currencies_are_not_summed_together(self) -> None:
        out = compute_exposure(
            [
                SpecFigures("placeholder", "EUR", Decimal("1"), Decimal("10"), None),
                SpecFigures("placeholder", "USD", Decimal("1"), Decimal("10"), None),
            ]
        )
        assert set(out) == {"EUR", "USD"}

    def test_no_float_drift(self) -> None:
        out = compute_exposure([SpecFigures("placeholder", "EUR", Decimal("3"), Decimal("0.1"), None)])
        assert out["EUR"]["unconfirmed_at_benchmark"] == Decimal("0.3")


def _ctx(data: dict) -> ValidationContext:
    return ValidationContext(data=data)


def _failed(results: list) -> list:
    return [r for r in results if not r.passed]


class TestValidationRules:
    async def test_noncompliant_approval_without_override(self) -> None:
        data = {
            "specs": [
                {"id": "a", "code": "GB-01", "status": "approved", "approved_compliance": "fail", "position_count": 1},
                {
                    "id": "b",
                    "code": "GB-02",
                    "status": "approved",
                    "approved_compliance": "fail",
                    "override_reason": "Accepted by engineer",
                    "position_count": 1,
                },
                {"id": "c", "code": "GB-03", "status": "approved", "approved_compliance": "pass", "position_count": 1},
            ]
        }
        failed = _failed(await NoncompliantApprovalRule().validate(_ctx(data)))
        assert [r.element_ref for r in failed] == ["a"]

    async def test_placeholder_past_stage(self) -> None:
        specs = [
            {"id": "a", "code": "A", "status": "placeholder", "position_count": 2},
            {"id": "b", "code": "B", "status": "approved", "position_count": 2},
            {"id": "c", "code": "C", "status": "candidates", "position_count": 0},
        ]
        late = {"specs": specs, "project_phase": "construction", "placeholder_cutoff_stage": "tender"}
        assert [r.element_ref for r in _failed(await PlaceholderPastStageRule().validate(_ctx(late)))] == ["a"]
        early = {**late, "project_phase": "design"}
        assert _failed(await PlaceholderPastStageRule().validate(_ctx(early))) == []
        unknown_phase = {**late, "project_phase": "Phase 3b"}
        assert _failed(await PlaceholderPastStageRule().validate(_ctx(unknown_phase))) == []

    async def test_unlinked_spec(self) -> None:
        data = {"specs": [{"id": "a", "code": "A", "position_count": 0}, {"id": "b", "code": "B", "position_count": 3}]}
        assert [r.element_ref for r in _failed(await UnlinkedSpecRule().validate(_ctx(data)))] == ["a"]

    async def test_candidate_currency_mismatch(self) -> None:
        data = {
            "specs": [
                {
                    "id": "a",
                    "code": "A",
                    "currency": "EUR",
                    "candidates": [
                        {"id": "c1", "item_sku": "X", "currency": "eur"},
                        {"id": "c2", "item_sku": "Y", "currency": "USD"},
                    ],
                }
            ]
        }
        assert [r.element_ref for r in _failed(await CandidateCurrencyRule().validate(_ctx(data)))] == ["c2"]

    async def test_performance_without_params(self) -> None:
        data = {
            "specs": [
                {"id": "a", "code": "A", "spec_type": "performance", "mandatory_param_count": 0},
                {"id": "b", "code": "B", "spec_type": "descriptive", "mandatory_param_count": 0},
                {"id": "c", "code": "C", "spec_type": "performance", "mandatory_param_count": 2},
            ]
        }
        assert [r.element_ref for r in _failed(await PerformanceWithoutParamsRule().validate(_ctx(data)))] == ["a"]

    async def test_self_approval(self) -> None:
        data = {
            "specs": [
                {"id": "a", "code": "A", "approved_by": "u1", "approved_proposer": "u1"},
                {"id": "b", "code": "B", "approved_by": "u1", "approved_proposer": "u2"},
            ]
        }
        assert [r.element_ref for r in _failed(await SelfApprovalRule().validate(_ctx(data)))] == ["a"]

    async def test_variance_over_threshold(self) -> None:
        # DOMAIN examples: wall swap +2.95 % stays quiet, AHU swap +4.80 % warns at 3 %.
        data = {
            "swaps": [
                {"spec_id": "w", "code": "W-01", "variance_pct": "2.95"},
                {"spec_id": "h", "code": "AHU-01", "variance_pct": "4.80"},
            ]
        }
        assert [r.element_ref for r in _failed(await VarianceOverThresholdRule().validate(_ctx(data)))] == ["h"]
        loose = {**data, "variance_threshold_pct": "5"}
        assert _failed(await VarianceOverThresholdRule().validate(_ctx(loose))) == []

    async def test_empty_payload_passes(self) -> None:
        for rule in (NoncompliantApprovalRule(), UnlinkedSpecRule(), CandidateCurrencyRule()):
            results = await rule.validate(_ctx({}))
            assert results and all(r.passed for r in results)
