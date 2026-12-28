# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Whether a project's records need a declared path at all, need it yet, or miss it.

A count of zero says a path is empty, not that something is wrong: a time-only
change order moves no contract money, a directly awarded contract never had a
tender, and a claim nobody certified is not billed yet. For the paths listed in
``RULES`` each source record is asked on its own, by the conditions the posting
code applies, and the answers add up to one need:

* ``missing``: at least one record needs the link now and has none;
* ``met``: the records that need the link have it;
* ``not_yet_due``: records will need it, none has reached that stage;
* ``not_applicable``: no record in the project needs it.

A path without a rule has no need, and an empty one reads as before.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.data_paths import DataPath

MET = "met"
MISSING = "missing"
NOT_YET_DUE = "not_yet_due"
NOT_APPLICABLE = "not_applicable"
# The rule could not be read; neither a gap nor an all-clear.
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Need:
    """The need of one path in one project, with the number of records that miss the link."""

    state: str
    missing: int = 0


def combine(answers: Iterable[str]) -> Need:
    """One need for a path from the answer of every record."""
    found = list(answers)
    if missing := found.count(MISSING):
        return Need(MISSING, missing)
    for state in (MET, NOT_YET_DUE):
        if state in found:
            return Need(state)
    return Need(NOT_APPLICABLE)


# ── Approved change order -> schedule of values ────────────────────────────

APPROVED_CHANGE = frozenset({"approved", "executed"})
OPEN_CHANGE = frozenset({"draft", "submitted"})


def change_order_need(
    status: str,
    amount: Decimal,
    *,
    posted: bool,
    contracts: Iterable[tuple[str, bool]],
) -> str:
    """Whether a change order needs a schedule of values adjustment.

    ``contracts`` are ``(status, has schedule)`` of the contract the change
    names, or of every contract in the project when it names none.
    """
    if posted:
        return MET
    if amount == 0 or status not in APPROVED_CHANGE | OPEN_CHANGE:
        return NOT_APPLICABLE
    if status in OPEN_CHANGE:
        return NOT_YET_DUE
    known = list(contracts)
    if any(state == "active" and schedule for state, schedule in known):
        return MISSING
    # The posting waits for a contract to be signed; it never touches a closed
    # one or one that bills without a schedule.
    if any(state not in ("active", "completed", "terminated") for state, _schedule in known):
        return NOT_YET_DUE
    return NOT_APPLICABLE if known else NOT_YET_DUE


async def _change_orders(session: AsyncSession, project_id: uuid.UUID) -> list[str]:
    from app.modules.changeorders.models import ChangeOrder  # noqa: PLC0415
    from app.modules.contracts.models import Contract, ContractLine, SovAdjustment  # noqa: PLC0415
    from app.modules.contracts.sov_posting import (  # noqa: PLC0415
        SOURCE_CHANGE_ORDER,
        SOURCE_VARIATION_ORDER,
        reconcile_exclusions,
        source_key,
    )

    orders = (
        await session.execute(
            select(ChangeOrder.id, ChangeOrder.status, ChangeOrder.cost_impact, ChangeOrder.metadata_).where(
                ChangeOrder.project_id == project_id
            )
        )
    ).all()
    if not any(Decimal(str(o.cost_impact or 0)) for o in orders):
        return [NOT_APPLICABLE for _ in orders]
    scheduled = select(ContractLine.id).where(ContractLine.contract_id == Contract.id).exists()
    rows = (await session.execute(select(Contract, scheduled).where(Contract.project_id == project_id))).all()
    contracts = {str(c.id): (c.status, bool(lines)) for c, lines in rows}
    settled = {key for c, _lines in rows for key in reconcile_exclusions(c)}
    settled |= set(
        (
            await session.execute(
                select(SovAdjustment.source_key)
                .join(Contract, Contract.id == SovAdjustment.contract_id)
                .where(Contract.project_id == project_id)
            )
        )
        .scalars()
        .all()
    )
    out: list[str] = []
    for order in orders:
        meta = order.metadata_ if isinstance(order.metadata_, dict) else {}
        variation = meta.get("variation_order_id")
        key = source_key(SOURCE_VARIATION_ORDER, variation) if variation else source_key(SOURCE_CHANGE_ORDER, order.id)
        named = contracts.get(str(meta.get("contract_id") or ""))
        out.append(
            change_order_need(
                order.status,
                Decimal(str(order.cost_impact or 0)),
                posted=key in settled,
                contracts=[named] if named is not None else contracts.values(),
            )
        )
    return out


# ── Awarded tender package -> contract ─────────────────────────────────────


def tender_need(status: str, *, won: bool, contracted: bool, elsewhere: bool) -> str:
    """Whether a tender package needs a contract.

    ``won`` tells a closed package that was awarded from one that was called
    off; ``elsewhere`` marks an award that goes to an order or a bid package.
    """
    if contracted:
        return MET
    if elsewhere or (status == "closed" and not won):
        return NOT_APPLICABLE
    return MISSING if status in ("awarded", "closed") else NOT_YET_DUE


async def _tender_packages(session: AsyncSession, project_id: uuid.UUID) -> list[str]:
    from app.modules.bid_management.award_route import CONTRACT, tender_award_route  # noqa: PLC0415
    from app.modules.contracts.models import Contract  # noqa: PLC0415
    from app.modules.tendering.models import TenderBid, TenderPackage  # noqa: PLC0415

    packages = (
        (await session.execute(select(TenderPackage).where(TenderPackage.project_id == project_id))).scalars().all()
    )
    if not packages:
        return []
    linked = {
        str(meta.get("tender_package_id"))
        for meta in (
            await session.execute(
                select(Contract.metadata_).where(Contract.project_id == project_id, Contract.status != "terminated")
            )
        ).scalars()
        if isinstance(meta, dict)
    }
    won = set(
        (
            await session.execute(
                select(TenderBid.package_id)
                .join(TenderPackage, TenderPackage.id == TenderBid.package_id)
                .where(TenderPackage.project_id == project_id, TenderBid.status == "accepted")
            )
        ).scalars()
    )
    out: list[str] = []
    for package in packages:
        contracted = str(package.id) in linked
        # The route costs a query, so only an award without a contract asks for it.
        undecided = not contracted and package.status in ("awarded", "closed")
        elsewhere = undecided and await tender_award_route(session, package) != CONTRACT
        out.append(tender_need(package.status, won=package.id in won, contracted=contracted, elsewhere=elsewhere))
    return out


# ── Certified claim -> invoice ─────────────────────────────────────────────

CERTIFIED_CLAIM = frozenset({"certified", "paid"})


def claim_need(status: str, amount: Decimal, *, invoiced: bool) -> str:
    """Whether a progress claim needs an invoice: from certification on, and only for money."""
    if invoiced:
        return MET
    if status in CERTIFIED_CLAIM:
        return MISSING if amount else NOT_APPLICABLE
    return NOT_APPLICABLE if status == "rejected" else NOT_YET_DUE


async def _claims(session: AsyncSession, project_id: uuid.UUID) -> list[str]:
    from app.modules.contracts.models import Contract, ProgressClaim  # noqa: PLC0415
    from app.modules.finance.models import Invoice  # noqa: PLC0415

    invoiced = select(Invoice.id).where(Invoice.source_claim_id == ProgressClaim.id).exists()
    rows = (
        await session.execute(
            select(ProgressClaim.status, ProgressClaim.gross_amount, ProgressClaim.net_due, invoiced)
            .join(Contract, Contract.id == ProgressClaim.contract_id)
            .where(Contract.project_id == project_id)
        )
    ).all()
    if rows:
        return [
            claim_need(status, abs(Decimal(gross or 0)) + abs(Decimal(net or 0)), invoiced=bool(has))
            for status, gross, net, has in rows
        ]
    # A running contract will be billed; nothing has been claimed on it yet.
    running = await session.execute(
        select(Contract.id)
        .where(Contract.project_id == project_id, Contract.status.notin_(("completed", "terminated")))
        .limit(1)
    )
    return [NOT_YET_DUE] if running.first() is not None else []


# ── Approved extra time -> working schedule ────────────────────────────────


def extra_time_need(*, extra: bool, handled: bool, plannable: bool) -> str:
    """Whether an approved change needs the planner: only for extra time, and only with a schedule to revise."""
    if not extra or not plannable:
        return NOT_APPLICABLE
    return MET if handled else MISSING


def _extra_time(*kinds: str) -> Rule:
    """The rule for the registers in *kinds*; an extension kept in several is asked once, where it counts."""

    async def rule(session: AsyncSession, project_id: uuid.UUID) -> list[str]:
        from app.modules.schedule.granted_time import (  # noqa: PLC0415
            pending_time_kinds,
            project_extensions,
            working_schedules,
        )

        plannable = bool(await working_schedules(session, project_id))
        out = [
            extra_time_need(extra=e.is_extra_time, handled=e.handled is not None, plannable=plannable)
            for e in await project_extensions(session, project_id)
            if e.lead.kind in kinds
        ]
        if plannable:
            out += [NOT_YET_DUE for kind in await pending_time_kinds(session, project_id) if kind in kinds]
        return out

    return rule


Rule = Callable[[AsyncSession, uuid.UUID], Awaitable[list[str]]]

_PLANNED = "ScheduleChangeRecord.source_id"

# By where the link is stored: both modules that declare a link share its rule.
RULES: dict[str, Rule] = {
    "SovAdjustment.source_id": _change_orders,
    "Contract.metadata_.tender_package_id": _tender_packages,
    "Invoice.source_claim_id": _claims,
    f"{_PLANNED}:change_order": _extra_time("change_order"),
    f"{_PLANNED}:contract_eot": _extra_time("contract_eot"),
    f"{_PLANNED}:variation_order,variation_eot": _extra_time("variation_order", "variation_eot"),
}


def rule_key(path: DataPath) -> str:
    """Where the link is stored, with the registers it is about where one table serves several."""
    for cond in path.where:
        if cond.field == "source_kind" and path.via == _PLANNED:
            kinds = cond.value if isinstance(cond.value, tuple) else (cond.value,)
            return f"{path.via}:{','.join(str(k) for k in kinds)}"
    return path.via


def has_rule(path: DataPath) -> bool:
    return rule_key(path) in RULES


async def need_of(session: AsyncSession, path: DataPath, project_id: uuid.UUID) -> dict[str, Any]:
    """The need of *path* as the raw cache keeps it."""
    need = combine(await RULES[rule_key(path)](session, project_id))
    return {"need": need.state, "missing_count": need.missing or None}


__all__ = [
    "MET",
    "MISSING",
    "NOT_APPLICABLE",
    "NOT_YET_DUE",
    "RULES",
    "UNKNOWN",
    "Need",
    "change_order_need",
    "claim_need",
    "combine",
    "extra_time_need",
    "has_rule",
    "need_of",
    "rule_key",
    "tender_need",
]
