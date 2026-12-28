# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitations validation rules (rule set ``solicitations``).

* ``solicitations.validity_after_due`` - ERROR. The bid validity ends before the bid is due.
* ``solicitations.currency_set`` - WARNING. No currency, so amounts cannot be compared or carried over.
* ``solicitations.proponent_once`` - WARNING. One bidder has several live offers that are not linked revisions.
* ``solicitations.rank_once`` - WARNING. Two offers carry the same published rank.
* ``solicitations.award_offer_live`` - WARNING. A lot is awarded to a withdrawn or disqualified offer.
* ``solicitations.bond_expiry_covers_validity`` - WARNING. A bid bond expires before the bid validity ends.
* ``solicitations.bond_expiring_soon`` - WARNING. A held bond expires within the notice set on the solicitation.
* ``solicitations.result_matches_award`` - WARNING. Our result says won or lost and the recorded award says otherwise.
* ``solicitations.own_offer_missing`` - WARNING. The bid is decided but our own offer has no amount, so the bid
  outcome ledger cannot take it.
* ``solicitations.mandatory_item_open`` - WARNING, ERROR once the item is overdue or the bid was sent. A mandatory
  checklist item is not checked yet.
* ``solicitations.item_due_after_bid`` - WARNING. A checklist item is due after the bid due date.
* ``solicitations.item_self_checked`` - WARNING. One person prepared and checked the same item.
* ``solicitations.offer_line_amount`` - WARNING. Quantity times unit price is not the amount of an offer line.
* ``solicitations.offer_lines_total`` - WARNING. The itemized prices do not add up to the offer.

Every rule reads the plain snapshot built by :meth:`SolicitationsService.findings`. Messages are English; the
screen translates the rule by id. New input that can never be right is refused on save by the service.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from decimal import Decimal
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
#: Half of a hundredth: what a published figure loses at most by rounding.
_ROUNDING = Decimal("0.005")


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

    def _result(
        self, passed: bool, message: str, ref: str | None = None, severity: Severity | None = None
    ) -> RuleResult:
        return RuleResult(
            rule_id=self.rule_id,
            rule_name=self.name,
            severity=severity or self.severity,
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


class ResultMatchesAward(_Rule):
    rule_id = "solicitations.result_matches_award"
    name = "Our Result Matches The Award"
    description = "A bid marked won has a lot awarded to us, and one marked lost has none."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        result = _record(context).get("our_result")
        awards, offers = _rows(context, "awards"), _rows(context, "offers")
        if result not in ("won", "lost") or not awards or not any(o.get("is_ours") for o in offers):
            return []
        ours = any(logic.award_is_ours(a, offers) for a in awards)
        message = "The award is recorded for us." if ours else "The award is recorded for another bidder."
        return [self._result(ours == (result == "won"), message)]


class OwnOfferMissing(_Rule):
    rule_id = "solicitations.own_offer_missing"
    name = "Our Own Offer Recorded"
    category = RuleCategory.COMPLETENESS
    description = "A decided bid has our own offer with its amount, so the price gap and hit rate include it."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        if _record(context).get("our_result") not in ("won", "lost"):
            return []
        own = logic.latest_own_offer(_rows(context, "offers"))
        return [self._result(bool(own and own.get("amount")), "Our own offer has no amount.")]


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


class BondExpiringSoon(_Rule):
    rule_id = "solicitations.bond_expiring_soon"
    name = "Bid Bond Not About To Expire"
    description = "A bond that is still held is extended or released before the notice period starts."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        row = _record(context)
        days, today = row.get("bond_notice_days"), row.get("today")
        if not days or today is None:
            return []
        return [
            self._result(
                not logic.expires_soon(bond.get("expiry_date"), days, today),
                f"The bond expires on {bond.get('expiry_date')}.",
                bond.get("reference"),
            )
            for bond in _rows(context, "bonds")
            if bond.get("release_status") != "released_confirmed"
        ]


class MandatoryItemOpen(_Rule):
    rule_id = "solicitations.mandatory_item_open"
    name = "Mandatory Checklist Items Checked"
    category = RuleCategory.COMPLETENESS
    description = "Every mandatory item of the submission checklist is checked before the bid goes out."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results = []
        sent = _record(context).get("status") == "submitted"
        for item in _rows(context, "checklist"):
            if not item["mandatory"] or item["status"] == "not_applicable":
                continue
            late = item["overdue"] or sent
            message = "The mandatory item is still not checked." if late else "The mandatory item is not checked yet."
            severity = Severity.ERROR if late else Severity.WARNING
            results.append(self._result(not logic.item_is_open(item), message, item["title"], severity))
        return results


class ItemDueAfterBid(_Rule):
    rule_id = "solicitations.item_due_after_bid"
    name = "Checklist Item Due Before The Bid"
    description = "Nothing that belongs to the bid is due after the bid itself."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        due = _record(context).get("bid_due_date")
        return [
            self._result(not logic.item_due_after_bid(item, due), f"The bid is due on {due}.", item["title"])
            for item in _rows(context, "checklist")
        ]


class ItemSelfChecked(_Rule):
    rule_id = "solicitations.item_self_checked"
    name = "Checklist Item Checked By A Second Person"
    description = "Another person than the one who prepared an item checks it."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        message = "The same person prepared and checked this item."
        return [
            self._result(not logic.item_self_checked(item), message, item["title"])
            for item in _rows(context, "checklist")
            if item["status"] == "checked"
        ]


class OfferLineAmount(_Rule):
    rule_id = "solicitations.offer_line_amount"
    name = "Offer Line Adds Up"
    description = "Quantity times unit price is the line amount, within the rounding of a published unit price."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results = []
        for offer in _rows(context, "offer_lines"):
            for line in offer["lines"]:
                quantity, price, amount = line["quantity"], line["unit_price"], line["amount"]
                if quantity is None or price is None or amount is None:
                    continue
                message = f"{quantity} x {price} is not {amount} ({offer['proponent_name']})."
                close = abs(quantity * price - amount) <= (quantity + 1) * _ROUNDING
                results.append(self._result(close, message, line["ref"] or offer["proponent_name"]))
        return results


class OfferLinesTotal(_Rule):
    rule_id = "solicitations.offer_lines_total"
    name = "Itemized Prices Match The Offer"
    description = "Checked once every line has an amount in the currency of the offer."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results = []
        for offer in _rows(context, "offer_lines"):
            amounts = [line["amount"] for line in offer["lines"] if line["currency"] == offer["currency"]]
            if offer["amount"] is None or None in amounts or len(amounts) < len(offer["lines"]):
                continue
            total = sum(amounts)
            message = f"The itemized prices add up to {total}, the offer is {offer['amount']}."
            close = abs(total - offer["amount"]) <= (len(amounts) + 1) * _ROUNDING
            results.append(self._result(close, message, offer["proponent_name"]))
        return results


class BondPremiumLineCurrent(_Rule):
    rule_id = "solicitations.bond_premium_line_current"
    name = "Bond Premium In The Estimate Is The Quoted One"
    description = "A premium line taken from a bid bond still carries the premium the bond states."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._result(
                line["line_amount"] == line["premium"],
                "The premium of this bond is no longer the one in the estimate.",
                line["reference"],
            )
            for line in _rows(context, "premium_lines")
        ]


_RULES: tuple[ValidationRule, ...] = (
    ValidityAfterDue(),
    CurrencySet(),
    ProponentOnce(),
    RankOnce(),
    AwardOfferLive(),
    ResultMatchesAward(),
    OwnOfferMissing(),
    BondExpiryCoversValidity(),
    BondExpiringSoon(),
    MandatoryItemOpen(),
    ItemDueAfterBid(),
    ItemSelfChecked(),
    OfferLineAmount(),
    OfferLinesTotal(),
    BondPremiumLineCurrent(),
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
