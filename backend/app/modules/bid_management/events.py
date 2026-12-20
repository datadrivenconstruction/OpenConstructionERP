# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bid management event handlers - a contract draft from a tender award.

The platform has two award paths. ``bid_management.package.awarded`` drafts a
contract (``notifications/_wave5_cross_module_subscribers.py``) and a purchase
order (``procurement/events.py``). ``tendering.package.awarded`` drafted only
the purchase order, so an award made in the tendering module left the
contracts register empty and the progress claims with nothing to bill against.

:func:`_on_tender_awarded` closes that gap. It drafts the contract from the
winning :class:`TenderBid`, copying each bid line onto a schedule-of-values
line and keeping the bill position it was priced against under
``ContractLine.metadata_["boq_position_id"]``, the key the contracts progress
bridge reads.

The award terms of the package (``tendering.award_terms``) decide the figures:
the contract type follows the final offer (unit price or lump sum), a lump sum
is spread over the lines pro rata to the cent, the agreed discount comes off,
and retention, its cap and the payment discount land on the contract.

Each contract line inherits the cost line of the bill position it was priced
against, and the position's split when it has one
(:func:`app.modules.costmodel.inheritance_service.inherit_contract_lines`), so
the award lands on the account the estimate planned it on instead of in "not on
any cost line". The purchase order procurement drafts from the same event
carries the same cost lines; the commitment rules count an order and a contract
of one award once (``CostSpineRepository.committed_by_cost_line``).

What it does not do, on purpose: it creates no purchase order and publishes
nothing procurement listens to. The purchase order for this award is
procurement's, from the same event.

Idempotency: ``metadata.tender_package_id`` is the key, shared with the
bid_management path whenever a bid package is linked to this tender package
(``BidPackage.tender_id``), so a project that runs both modules for one award
gets one contract whichever path fires first.

Module is auto-imported by the module loader when ``oe_bid_management`` is
loaded (``module_loader._load_module`` imports ``events.py``).
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select

from app.core.event_effects import EFFECT_CONTRACT, claim_effect, tender_award_key
from app.core.events import Event, _log_failures, event_bus
from app.database import async_session_factory
from app.modules.bid_management.award_contract import (
    add_award_party,
    find_award_contract,
    free_contract_code,
    resolve_award_counterparty,
)
from app.modules.bid_management.award_route import CONTRACT, tender_award_route

logger = logging.getLogger(__name__)


def _to_decimal(value: object) -> Decimal:
    """Coerce a JSON-loaded number or string to Decimal, defaulting to 0."""
    if value is None or value == "":
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _parse_uuid(value: object) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _recipient_subcontractor(package_metadata: Any, contact_email: str) -> uuid.UUID | None:
    """The directory subcontractor the winning bidder was invited as, if any.

    Distribution records each recipient under ``metadata.recipients`` with its
    email and, when picked from the directory, its ``subcontractor_id``. A bid
    carries only a free-text company and an email, so the email is the one
    thing that ties the two together.
    """
    email = (contact_email or "").strip().lower()
    if not email or not isinstance(package_metadata, dict):
        return None
    for recipient in package_metadata.get("recipients") or []:
        if not isinstance(recipient, dict):
            continue
        if (str(recipient.get("email") or "")).strip().lower() == email:
            sub_id = _parse_uuid(recipient.get("subcontractor_id"))
            if sub_id is not None:
                return sub_id
    return None


async def _inherit_award_cost_lines(session: Any, contract: Any, lines: list[Any]) -> None:
    """Put the drafted lines on the cost lines their positions are on. Never a reason to lose the award."""
    try:
        from app.modules.costmodel.inheritance_service import inherit_contract_lines  # noqa: PLC0415

        await inherit_contract_lines(session, contract, lines)
    except ImportError:  # pragma: no cover - the cost model is a core module
        return


async def _hand_terms_to_subcontract(session: Any, contract: Any) -> None:
    """Pass the agreed terms to the subcontract terms service when the platform carries one."""
    try:
        from app.modules.subcontractors.terms_service import set_subcontract_terms  # noqa: PLC0415
    except ImportError:
        return
    payment = dict((contract.terms or {}).get("payment_terms") or {})
    if not payment:
        return
    # The award fixed these figures, so a discount named here is agreed.
    payment["payment_discount_agreed"] = payment.get("payment_discount_percent") is not None
    await set_subcontract_terms(session, contract_id=contract.id, terms=payment, source="award")


async def _award_terms_of(session: Any, package_id: uuid.UUID, bid_id: uuid.UUID) -> tuple[Any, Any]:
    """The award terms of the package when they name this bid, and the round the award rests on."""
    from app.modules.tendering.award_terms import AwardTermsService  # noqa: PLC0415

    service = AwardTermsService(session)
    row = await service.terms_row(package_id)
    terms = service.terms_in(row) if row is not None and row.bid_id == bid_id else None
    rounds = await service.rounds(package_id, bid_id)
    return terms, service.offer_round(rounds, terms.round_id if terms is not None else None)


def _contract_terms(terms: Any, figures: Any, offer_round: Any) -> dict[str, Any]:
    """``Contract.terms`` of an award: the payment terms that have no column, and the award as agreed."""
    out: dict[str, Any] = {
        "award_terms": {
            "contract_type": figures.contract_type,
            "lines_total": str(figures.lines_total),
            "offer_total": str(figures.offer_total),
            "discount_percent": str(terms.discount_percent) if terms is not None else "0",
            "discount_amount": str(figures.discount_amount),
            "contract_sum": str(figures.contract_sum),
            "lump_sum_source": figures.lump_sum_source,
            "round_no": offer_round.round_no if offer_round is not None else None,
        }
    }
    if terms is None:
        return out
    payment: dict[str, Any] = {}
    if terms.retention_cap_percent is not None:
        payment["retention_cap_percent"] = str(terms.retention_cap_percent)
    if terms.payment_discount_percent is not None:
        payment["payment_discount_percent"] = str(terms.payment_discount_percent)
    if terms.payment_discount_days is not None:
        payment["payment_discount_days"] = terms.payment_discount_days
    if payment:
        out["payment_terms"] = payment
    if figures.retention_cap_amount is not None:
        out["award_terms"]["retention_cap_amount"] = str(figures.retention_cap_amount)
    return out


async def _on_tender_awarded(event: Event) -> None:
    """Schedule the contract draft for a tender award as a detached task.

    The publisher emits after its commit (``publish_after_commit``), so the
    award is visible to the fresh session opened here. Detaching keeps a slow
    draft off the publish path, and ``_log_failures`` reports a failed one at
    WARNING instead of losing it.
    """
    _log_failures(
        _draft_contract_from_tender_award(event),
        name="bid_management.contract_from_tender_award",
    )


async def _draft_contract_from_tender_award(event: Event) -> None:
    """Draft a contract from a winning tender bid. See the module docstring."""
    data = event.data or {}
    package_id = _parse_uuid(data.get("package_id"))
    bid_id = _parse_uuid(data.get("bid_id"))
    if package_id is None or bid_id is None:
        return

    await _draft(package_id, bid_id, awarded_by=data.get("awarded_by"))


async def _draft(package_id: uuid.UUID, bid_id: uuid.UUID, *, awarded_by: object) -> None:
    """Draft the contract, unless the rows no longer say this bid won.

    The publisher emits after its commit, so the award is visible here. The
    status check stays as a guard: an event replayed after the award was
    withdrawn, or a payload naming the wrong bid, must not draft a contract.
    """
    from app.modules.bid_management.models import BidPackage  # noqa: PLC0415
    from app.modules.boq.models import Position  # noqa: PLC0415
    from app.modules.contracts.models import Contract, ContractLine  # noqa: PLC0415
    from app.modules.tendering.award_terms import award_figures  # noqa: PLC0415
    from app.modules.tendering.models import TenderBid, TenderPackage  # noqa: PLC0415

    async with async_session_factory() as session:
        package = await session.get(TenderPackage, package_id)
        bid = await session.get(TenderBid, bid_id)
        if package is None or bid is None:
            logger.warning("tender.awarded: package %s or bid %s not found; no contract drafted", package_id, bid_id)
            return
        if package.status != "awarded" or bid.status != "accepted" or bid.package_id != package.id:
            logger.warning(
                "tender.awarded: package %s is not awarded to bid %s; no contract drafted", package_id, bid_id
            )
            return
        # One award, one commitment (award_route): a tender that a bid package is
        # linked to is awarded through that package; a supply tender becomes an order.
        route = await tender_award_route(session, package)
        if route != CONTRACT:
            logger.info("tender.awarded: package %s routes to %s; no contract drafted", package_id, route)
            return

        linked_bid_packages = (
            (await session.execute(select(BidPackage.id).where(BidPackage.tender_id == package_id))).scalars().all()
        )
        for key in [{"tender_package_id": str(package_id)}] + [
            {"bid_package_id": str(bp_id)} for bp_id in linked_bid_packages
        ]:
            existing = await find_award_contract(session, package.project_id, keys=key)
            if existing is not None:
                logger.info(
                    "tender.awarded: contract %s already drafted for tender package %s (idempotent skip)",
                    existing.code,
                    package_id,
                )
                return
        claim = await claim_effect(
            session, tender_award_key(package_id, bid_id), EFFECT_CONTRACT, event_name="tendering.package.awarded"
        )
        if claim is None:
            return

        counterparty = await resolve_award_counterparty(
            session,
            subcontractor_id=_recipient_subcontractor(package.metadata_, bid.contact_email),
            contact_id=None,
            company_name=bid.company_name,
        )

        # Only a position of this package's own bill is kept as a link. Bid
        # lines are free JSON, and apply_winner guards its rate writes the
        # same way, so a stray id cannot bill another estimate's progress.
        raw_lines = [line for line in (bid.line_items or []) if isinstance(line, dict)]
        wanted_positions = {pid for pid in (_parse_uuid(line.get("position_id")) for line in raw_lines) if pid}
        positions: dict[uuid.UUID, Position] = {}
        if wanted_positions and package.boq_id is not None:
            rows = (
                (
                    await session.execute(
                        select(Position).where(Position.id.in_(wanted_positions), Position.boq_id == package.boq_id)
                    )
                )
                .scalars()
                .all()
            )
            positions = {p.id: p for p in rows}

        # The award terms decide the contract: type (unit price or lump sum, as
        # the final offer is priced), the sum after discount, a lump sum spread
        # over the lines pro rata, retention and the payment discount.
        terms, offer_round = await _award_terms_of(session, package_id, bid_id)
        figures = award_figures(bid, terms, offer_round)

        line_specs: list[dict[str, Any]] = []
        for idx, line in enumerate(raw_lines):
            qty = _to_decimal(line.get("quantity"))
            rate = _to_decimal(line.get("unit_rate"))
            position = positions.get(_parse_uuid(line.get("position_id")) or uuid.UUID(int=0))
            line_specs.append(
                {
                    "code": (position.ordinal if position is not None else f"{idx + 1:03d}")[:80],
                    "description": str(line.get("description") or (position.description if position else "")),
                    "unit": (str(line.get("unit") or "")[:20]) or None,
                    "quantity": qty,
                    "unit_rate": figures.line_rates[idx],
                    "total_value": figures.line_totals[idx],
                    "offer_unit_rate": rate,
                    "offer_total": qty * rate,
                    "order_index": idx,
                    "position_id": position.id if position is not None else None,
                    "classification": dict(getattr(position, "classification", None) or {}) if position else {},
                }
            )
        total_value = figures.contract_sum

        code = await free_contract_code(session, f"CONTRACT-TND-{package_id.hex[:8].upper()}")
        contract = Contract(
            code=code,
            title=(package.name or code)[:500],
            contract_type=figures.contract_type,
            counterparty_type="subcontractor",
            counterparty_id=counterparty.counterparty_id,
            project_id=package.project_id,
            total_value=total_value,
            currency=(bid.currency or "")[:3],
            status="draft",
            terms=_contract_terms(terms, figures, offer_round),
            created_by=str(awarded_by)[:36] if awarded_by else None,
            # The package header names the account the award is committed against.
            cost_line_id=getattr(package, "cost_line_id", None),
        )
        if terms is not None and terms.retention_percent is not None:
            contract.retention_percent = terms.retention_percent
        contract.metadata_ = {
            "source": "tendering.package.awarded",
            "tender_package_id": str(package_id),
            "tender_bid_id": str(bid_id),
            "tender_package_name": package.name,
            "awarded_bidder_name": bid.company_name,
            "boq_id": str(package.boq_id) if package.boq_id else None,
        }
        if getattr(package, "legal_entity_id", None) is not None:
            contract.metadata_["legal_entity_id"] = str(package.legal_entity_id)
        if counterparty.contact_id is not None:
            contract.metadata_["counterparty_contact_id"] = str(counterparty.contact_id)
        session.add(contract)
        await session.flush()
        claim.record_id = str(contract.id)
        add_award_party(session, contract.id, counterparty)

        drafted_lines: list[ContractLine] = []
        for spec in line_specs:
            cl = ContractLine(
                contract_id=contract.id,
                code=spec["code"],
                description=spec["description"],
                scope_section=None,
                line_type="work",
                unit=spec["unit"],
                quantity=spec["quantity"],
                unit_rate=spec["unit_rate"],
                total_value=spec["total_value"],
                order_index=spec["order_index"],
            )
            cl.metadata_ = {
                "tender_bid_line_index": spec["order_index"],
                "offer_unit_rate": str(spec["offer_unit_rate"]),
                "offer_total": str(spec["offer_total"]),
            }
            if spec["position_id"] is not None:
                # contracts.service.BOQ_POSITION_META_KEY
                cl.metadata_["boq_position_id"] = str(spec["position_id"])
            if spec["classification"]:
                # The bill's codes travel with the line: the contract's compliance gate reads them here.
                cl.metadata_["classification"] = spec["classification"]
            session.add(cl)
            drafted_lines.append(cl)

        await session.flush()
        await _inherit_award_cost_lines(session, contract, drafted_lines)
        await _hand_terms_to_subcontract(session, contract)
        await session.commit()

        event_bus.publish_detached(
            "contracts.contract.drafted_from_bid_award",
            {
                "contract_id": str(contract.id),
                "contract_code": contract.code,
                "tender_package_id": str(package_id),
                "tender_bid_id": str(bid_id),
                "total_value": str(contract.total_value),
                "project_id": str(package.project_id),
            },
            source_module="contracts",
        )
        logger.info("Auto-created contract draft %s from tender award (package=%s)", contract.code, package_id)


# Register at module import - module_loader imports this file when
# ``oe_bid_management`` is loaded.
event_bus.subscribe_once("tendering.package.awarded", _on_tender_awarded)
