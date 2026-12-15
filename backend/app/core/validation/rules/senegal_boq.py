# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The ``senegal`` rule set: a Senegalese bill read for its VAT, its CFA franc and its item numbering.

A Senegalese estimate is a DQE (detail quantitatif et estimatif) priced from a
BPU (bordereau des prix unitaires), in CFA francs (XOF), with the TVA added at
the end. Four checks the bill can answer without any price list:

* ``senegal.tva_line_present`` - a bill that carries markups carries a TVA line.
* ``senegal.tva_rate_known`` - that line charges the 18 percent standard rate or
  the 10 percent reduced rate of the Code general des impots (the pack's
  ``TVA`` and ``TVA_RED`` seed rows); a slip such as 81 is caught. Which of the
  two applies is for the person confirming the bill: construction works are
  taxed at the standard rate.
* ``senegal.xof_whole_amounts`` - in XOF no amount has a fractional part, since
  the franc has no minor unit in use. Runs only on a bill that states XOF.
* ``senegal.dqe_item_numbering`` - each priced line is numbered chapter.item
  (1.1, 2.3.1), the way a DQE lists its prices. Practice rather than statute.

The first two read ``data["markups"]``; a bill without markups is a bill of
direct costs and they stay silent on it. The numbering rule reads the positions,
so it also runs at contract signature.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
)
from app.core.validation.messages import translate
from app.core.validation.rules import _get_locale, _ok

SENEGAL_RULE_SET = "senegal"

#: TVA rates in percent: the standard rate and the reduced rate for hotel and
#: tourism services. Mirrors the ``SN`` rows of the tax seed; the pack test
#: pins the two together.
STANDARD_TVA_PERCENT = Decimal("18")
REDUCED_TVA_PERCENT = Decimal("10")
KNOWN_TVA_RATES: frozenset[Decimal] = frozenset({STANDARD_TVA_PERCENT, REDUCED_TVA_PERCENT})

_TVA_RE = re.compile(r"\btva\b|taxe\s+sur\s+la\s+valeur\s+ajout|\bvat\b", re.IGNORECASE)
_ITEM_RE = re.compile(r"^\d+(?:\.\d+)+$")


def _markups(context: ValidationContext) -> list[dict[str, Any]]:
    data = context.data
    markups = data.get("markups") if isinstance(data, dict) else None
    if not isinstance(markups, list):
        return []
    return [m for m in markups if isinstance(m, dict) and m.get("is_active", True)]


def _tva_lines(markups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in markups if _TVA_RE.search(str(m.get("name") or ""))]


def _decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _currency(context: ValidationContext) -> str:
    data = context.data if isinstance(context.data, dict) else {}
    meta = getattr(context, "metadata", None) or {}
    return str(data.get("currency") or meta.get("currency") or "").strip().upper()


class _SenegalRule(ValidationRule):
    standard = SENEGAL_RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.COMPLIANCE

    def _result(self, context: ValidationContext, passed: bool, key: str, **params: Any) -> RuleResult:
        locale = _get_locale(context)
        return RuleResult(
            rule_id=self.rule_id,
            rule_name=self.name,
            severity=self.severity,
            category=self.category,
            passed=passed,
            message=_ok(locale) if passed else translate(f"senegal.{key}.fail", locale=locale, **params),
            suggestion=None if passed else translate(f"senegal.{key}.suggestion", locale=locale),
        )


class SenegalTvaLinePresent(_SenegalRule):
    rule_id = "senegal.tva_line_present"
    name = "TVA Line Present"
    description = "A Senegalese bill shows the TVA as a line of its own"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        markups = _markups(context)
        if not markups:
            return []
        return [self._result(context, bool(_tva_lines(markups)), "tva_line_present")]


class SenegalTvaRateKnown(_SenegalRule):
    rule_id = "senegal.tva_rate_known"
    name = "TVA Rate Known"
    description = "The TVA line charges the 18 percent standard rate or the 10 percent reduced rate"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        for line in _tva_lines(_markups(context)):
            percent = _decimal(line.get("percentage"))
            results.append(
                self._result(
                    context,
                    percent in KNOWN_TVA_RATES,
                    "tva_rate_known",
                    percent=str(line.get("percentage")),
                )
            )
        return results


class SenegalXofWholeAmounts(_SenegalRule):
    rule_id = "senegal.xof_whole_amounts"
    name = "XOF Whole Amounts"
    description = "In CFA francs an amount has no fractional part"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        if _currency(context) != "XOF":
            return []
        data = context.data if isinstance(context.data, dict) else {}
        results: list[RuleResult] = []
        positions = data.get("positions")
        for pos in positions if isinstance(positions, list) else []:
            if not isinstance(pos, dict) or pos.get("type") == "section":
                continue
            total = _decimal(pos.get("total"))
            if total is None:
                continue
            results.append(
                self._result(
                    context,
                    total == total.to_integral_value(),
                    "xof_whole_amounts",
                    where=str(pos.get("ordinal") or ""),
                    amount=str(pos.get("total")),
                )
            )
        for markup in _markups(context):
            amount = _decimal(markup.get("amount"))
            if amount is None:
                continue
            results.append(
                self._result(
                    context,
                    amount == amount.to_integral_value(),
                    "xof_whole_amounts",
                    where=str(markup.get("name") or ""),
                    amount=str(markup.get("amount")),
                )
            )
        return results


class SenegalDqeItemNumbering(_SenegalRule):
    rule_id = "senegal.dqe_item_numbering"
    name = "DQE Item Numbering"
    description = "Each priced line is numbered by chapter and item, as a DQE lists its prices"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = context.data
        positions = data.get("positions") if isinstance(data, dict) else None
        if not isinstance(positions, list):
            return []
        parent_ids = {str(p["parent_id"]) for p in positions if isinstance(p, dict) and p.get("parent_id")}
        results: list[RuleResult] = []
        for pos in positions:
            if not isinstance(pos, dict) or pos.get("type") == "section" or str(pos.get("id")) in parent_ids:
                continue
            ordinal = str(pos.get("ordinal") or "").strip()
            results.append(self._result(context, bool(_ITEM_RE.match(ordinal)), "dqe_item_numbering", ordinal=ordinal))
        return results


SENEGAL_RULES: tuple[type[ValidationRule], ...] = (
    SenegalDqeItemNumbering,
    SenegalTvaLinePresent,
    SenegalTvaRateKnown,
    SenegalXofWholeAmounts,
)

__all__ = ["KNOWN_TVA_RATES", "SENEGAL_RULES", "SENEGAL_RULE_SET"]
