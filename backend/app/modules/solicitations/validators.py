# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitations validation rules (rule set ``solicitations``).

* ``solicitations.validity_after_due`` - ERROR. The bid validity ends before the bid is due.
* ``solicitations.currency_set`` - WARNING. No currency, so amounts cannot be compared or carried over.
* ``solicitations.proponent_once`` - WARNING. One bidder has several live offers that are not linked revisions.
* ``solicitations.rank_once`` - WARNING. Two offers carry the same published rank.
* ``solicitations.award_offer_live`` - WARNING. A lot is awarded to a withdrawn or disqualified offer.
* ``solicitations.bond_expiry_covers_validity`` - WARNING. A bid bond expires before the bid validity ends.

Every rule reads the plain snapshot built by :meth:`SolicitationsService.findings`. Messages are English; the
screen translates the rule by id. New input that can never be right is refused on save by the service.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
    validation_engine,
)
from app.modules.solicitations import logic

logger = logging.getLogger(__name__)

SOLICITATIONS_RULE_SET = "solicitations"


def _rows(context: ValidationContext, key: str) -> list[dict[str, Any]]:
    data = context.data if isinstance(context.data, dict) else {}
    return list(data.get(key) or [])


def _record(context: ValidationContext) -> dict[str, Any]:
    data = context.data if isinstance(context.data, dict) else {}
    return data.get("solicitation") or {}


class _Rule(ValidationRule):
    standard = "custom"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY

    def _result(self, passed: bool, message: str, ref: str | None = None) -> RuleResult:
        return RuleResult(
            rule_id=self.rule_id,
            rule_name=self.name,
            severity=self.severity,
            category=self.category,
            passed=passed,
            message="OK" if passed else message,
            element_ref=ref,
        )


class ValidityAfterDue(_Rule):
    rule_id = "solicitations.validity_after_due"
    name = "Bid Validity Ends After The Due Date"
    severity = Severity.ERROR
    description = "A bid stays valid at least until the day it is due."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        row = _record(context)
        due, validity = row.get("bid_due_date"), row.get("bid_validity_until")
        failed = logic.validity_ends_before_due(due, validity)
        return [self._result(not failed, f"The bid validity ends on {validity}, before the due date {due}.")]


class CurrencySet(_Rule):
    rule_id = "solicitations.currency_set"
    name = "Solicitation Currency Set"
    category = RuleCategory.COMPLETENESS
    description = "Offers are compared and the estimate is carried into a project in the solicitation currency."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return [self._result(len(_record(context).get("currency") or "") == 3, "The solicitation has no currency.")]


class ProponentOnce(_Rule):
    rule_id = "solicitations.proponent_once"
    name = "One Live Offer Per Bidder"
    description = "A second offer of the same bidder is linked as a revision, or the first one is withdrawn."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        offers = _rows(context, "offers")
        revised = logic.superseded_offer_ids(offers)
        groups: dict[str, list[str]] = defaultdict(list)
        for offer in offers:
            if offer["id"] not in revised and offer["status"] != "withdrawn":
                name = " ".join(offer["proponent_name"].split())
                groups[name.casefold()].append(name)
        return [
            self._result(len(names) == 1, f"{names[0]} has {len(names)} separate offers.", names[0])
            for names in groups.values()
        ]


class RankOnce(_Rule):
    rule_id = "solicitations.rank_once"
    name = "Published Rank Given Once"
    description = "Each published rank belongs to one offer."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        count: dict[int, int] = defaultdict(int)
        for offer in _rows(context, "offers"):
            if offer.get("published_rank") is not None:
                count[offer["published_rank"]] += 1
        return [self._result(n == 1, f"{n} offers have rank {rank}.", str(rank)) for rank, n in sorted(count.items())]


class AwardOfferLive(_Rule):
    rule_id = "solicitations.award_offer_live"
    name = "Awarded Offer Still In The Running"
    description = "The offer a lot is awarded to is neither withdrawn nor disqualified."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results = []
        for award in _rows(context, "awards"):
            state = award.get("offer_status")
            ref = award.get("lot_code") or award.get("awardee_name") or None
            results.append(self._result(not logic.award_flags(state), f"The awarded offer is {state}.", ref))
        return results


class BondExpiryCoversValidity(_Rule):
    rule_id = "solicitations.bond_expiry_covers_validity"
    name = "Bid Bond Covers The Bid Validity"
    description = "A bid bond stays in force until the bid validity ends."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results = []
        for bond in _rows(context, "bonds"):
            expiry, validity = bond.get("expiry_date"), bond.get("bid_validity_until")
            if expiry is None or validity is None:
                continue
            message = f"The bond expires on {expiry}, before the bid validity ends on {validity}."
            results.append(self._result(expiry >= validity, message, bond.get("reference")))
        return results


_RULES: tuple[ValidationRule, ...] = (
    ValidityAfterDue(),
    CurrencySet(),
    ProponentOnce(),
    RankOnce(),
    AwardOfferLive(),
    BondExpiryCoversValidity(),
)
RULE_IDS: tuple[str, ...] = tuple(r.rule_id for r in _RULES)


def register_solicitations_rules() -> None:
    """Register the rules with the core registry (idempotent: the registry overwrites by id)."""
    for rule in _RULES:
        rule_registry.register(rule, [SOLICITATIONS_RULE_SET])


async def evaluate(snapshot: dict[str, Any], *, target_id: str = "") -> list[RuleResult]:
    """Failing results of the rule set over a snapshot; an engine failure is logged and reports nothing."""
    try:
        report = await validation_engine.validate(
            data=snapshot, rule_sets=[SOLICITATIONS_RULE_SET], target_type="solicitation", target_id=target_id
        )
    except Exception:  # noqa: BLE001 - findings augment a read, never break it
        logger.warning("solicitations validation failed for %s", target_id, exc_info=True)
        return []
    return [r for r in report.results if not r.passed and not r.is_engine_error]
