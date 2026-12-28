# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Approved changes and granted extensions of time of a project, each extension once.

The same extension can be recorded as a change order, as a variation order, as
an extension of time claim on the contract and as one in the variations
register. Records are one extension only where a stored link says so:

* two change orders of the same variation order;
* a variation order and the change order made from it (the change order speaks);
* a contract claim that names the variations claim it answers;
* two records the planner linked.

Equal days, dates or titles prove nothing, so such records stay apart until the
planner links them. Of linked records one is counted, never the sum.

Read by the schedule page, the contractual completion date and the data path
check, so all three see the same extensions.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.schedule.change_models import ScheduleChangeRecord
from app.modules.schedule.models import Schedule
from app.modules.schedule.schemas import HANDLED_CHANGES_KEY

CHANGE_ORDER = "change_order"
VARIATION_ORDER = "variation_order"
CONTRACT_EOT = "contract_eot"
VARIATION_EOT = "variation_eot"

# A change order keeps its agreed days after it is carried out.
AGREED_CHANGE = ("approved", "executed")
OPEN_CHANGE = ("draft", "submitted")
GRANTED_CONTRACT_EOT = ("granted", "partially_granted")
OPEN_EOT = ("draft", "submitted", "under_review")
# Completed, frozen and archived programmes are records, not plans to revise.
_WORKING_STATUSES = frozenset({"draft", "active"})

Ref = tuple[str, uuid.UUID]


def is_working_schedule(schedule_type: str | None, status: str | None) -> bool:
    """Whether a schedule is one the planner revises, as opposed to a record or a what-if."""
    return (schedule_type or "master") == "master" and status in _WORKING_STATUSES


def agreed_days(approved: int | None, claimed: int | None, entered: int | None) -> int:
    """The time impact to plan: the approved days when recorded, else the order's own figure."""
    if approved is not None:
        return approved
    return entered or claimed or 0


def as_uuid(value: Any) -> uuid.UUID | None:
    """``value`` as a UUID, None when it is not one."""
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


@dataclass
class Scope:
    """How many items an approved change adds, removes and changes."""

    added: int = 0
    removed: int = 0
    changed: int = 0


@dataclass
class Agreed:
    """One approved change or granted extension, whichever register it is kept in."""

    kind: str
    id: uuid.UUID
    code: str
    title: str
    #: None: granted, but nobody recorded how many days.
    days: int | None
    decided_at: str | None
    contract_id: uuid.UUID | None = None
    scope: Scope = field(default_factory=Scope)
    #: Records a stored link proves to be this same extension.
    proven: tuple[Ref, ...] = ()
    #: The completion date the decision itself states.
    stated_date: str | None = None

    @property
    def ref(self) -> Ref:
        return self.kind, self.id


@dataclass
class Extension:
    """Records that are one approved change, with the one whose days count first."""

    records: list[Agreed]
    notes: list[ScheduleChangeRecord]
    #: Who handled it: ``(by, at, note)``.
    handled: tuple[str, str, str | None] | None = None
    schedule_id: uuid.UUID | None = None
    contract_id: uuid.UUID | None = None

    @property
    def lead(self) -> Agreed:
        return self.records[0]

    @property
    def is_time(self) -> bool:
        """Whether it moves time at all; a grant without a figure does."""
        return self.lead.days is None or self.lead.days != 0

    @property
    def is_extra_time(self) -> bool:
        return self.lead.days is None or self.lead.days > 0


def group_records(
    records: Iterable[Agreed],
    notes: Mapping[Ref, ScheduleChangeRecord],
    legacy_marks: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[Extension]:
    """Join the records that are one extension. Pure.

    ``legacy_marks`` are the marks 21.2 kept in the schedule metadata, by change order id.
    """
    by_ref: dict[Ref, Agreed] = {}
    for record in records:
        by_ref[record.ref] = record
    parent: dict[Ref, Ref] = {}

    def find(ref: Ref) -> Ref:
        parent.setdefault(ref, ref)
        while parent[ref] != ref:
            parent[ref] = parent[parent[ref]]
            ref = parent[ref]
        return ref

    for ref, record in by_ref.items():
        find(ref)
        for other in record.proven:
            parent[find(other)] = find(ref)
    # A link to a record that was withdrawn or deleted since joins nothing.
    for ref, note in notes.items():
        target = link_target(note)
        if target is not None and ref in parent and target in parent:
            parent[find(ref)] = find(target)

    members: dict[Ref, list[Ref]] = {}
    for ref in parent:
        members.setdefault(find(ref), []).append(ref)
    out = []
    for refs in members.values():
        found = [by_ref[ref] for ref in refs if ref in by_ref]
        if found:
            out.append(_extension(found, refs, notes, legacy_marks or {}))
    return out


def link_target(note: ScheduleChangeRecord | None) -> Ref | None:
    if note is None or note.same_as_kind is None or note.same_as_id is None:
        return None
    return note.same_as_kind, note.same_as_id


def _extension(
    found: list[Agreed],
    refs: list[Ref],
    notes: Mapping[Ref, ScheduleChangeRecord],
    legacy_marks: Mapping[str, Mapping[str, Any]],
) -> Extension:
    group = set(refs)
    # Newest decision first; then the record nobody pointed at another one, then
    # the contract instrument ahead of the variations register.
    found.sort(key=lambda r: (r.decided_at or "", r.code), reverse=True)
    found.sort(key=lambda r: (link_target(notes.get(r.ref)) in group, r.kind in (VARIATION_ORDER, VARIATION_EOT)))
    own = [notes[ref] for ref in [r.ref for r in found] + sorted(group, key=str) if ref in notes]
    marks: list[tuple[str, str, str | None]] = [
        (note.handled_by or "", _iso(note.handled_at), note.note) for note in own if note.handled_at is not None
    ]
    for record in found:
        mark = legacy_marks.get(str(record.id)) if record.kind == CHANGE_ORDER else None
        if mark:
            marks.append((str(mark.get("by") or ""), str(mark.get("at") or ""), mark.get("note")))
    return Extension(
        records=found,
        notes=own,
        handled=min(marks, key=lambda m: m[1]) if marks else None,
        schedule_id=next((n.schedule_id for n in own if n.schedule_id), None),
        contract_id=next((r.contract_id for r in found if r.contract_id), None)
        or next((n.contract_id for n in own if n.contract_id), None),
    )


def _iso(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") if value else ""


# ── Reading the registers ──────────────────────────────────────────────────


async def agreed_records(session: AsyncSession, project_id: uuid.UUID) -> list[Agreed]:
    """Every approved change and granted extension of the project, from all four registers."""
    from app.modules.contracts.models import Contract, EOTClaim
    from app.modules.variations.models import ExtensionOfTimeClaim, VariationOrder

    contracts = set(
        (await session.execute(select(Contract.id).where(Contract.project_id == project_id))).scalars().all()
    )
    orders, mirrored = await _change_orders(session, project_id, contracts)
    out = orders
    rows = await session.execute(
        select(VariationOrder).where(VariationOrder.project_id == project_id, VariationOrder.status != "voided")
    )
    for order in rows.scalars().all():
        # With a change order made from it, that one carries the approval.
        if order.id in mirrored["variation"] or order.reference_change_order_id in mirrored["change"]:
            continue
        if not order.final_schedule_days and not order.final_cost_impact:
            continue
        out.append(
            Agreed(
                VARIATION_ORDER,
                order.id,
                order.code,
                order.title,
                order.final_schedule_days or 0,
                order.agreed_at,
                order.affected_contract_id if order.affected_contract_id in contracts else None,
            )
        )
    granted = (
        (
            await session.execute(
                select(ExtensionOfTimeClaim).where(
                    ExtensionOfTimeClaim.project_id == project_id, ExtensionOfTimeClaim.status == "granted"
                )
            )
        )
        .scalars()
        .all()
    )
    claims = (
        (
            await session.execute(
                select(EOTClaim)
                .join(Contract, Contract.id == EOTClaim.contract_id)
                .where(Contract.project_id == project_id, EOTClaim.status.in_(GRANTED_CONTRACT_EOT))
            )
        )
        .scalars()
        .all()
    )
    # The delay a contract claim names may be a claim of the variations register. Named by several
    # claims it is their common cause (a main contract and a subcontract), not one extension.
    answered = Counter(c.linked_delay_event_id for c in claims)
    raised = {c.id for c in granted if answered[c.id] == 1}
    for claim in claims:
        if not claim.days_granted and not claim.revised_completion_date:
            continue
        linked = claim.linked_delay_event_id
        out.append(
            Agreed(
                CONTRACT_EOT,
                claim.id,
                claim.eot_number,
                claim.description,
                claim.days_granted,
                claim.decision_date,
                claim.contract_id,
                proven=((VARIATION_EOT, linked),) if linked in raised else (),
                stated_date=claim.revised_completion_date,
            )
        )
    for claim in granted:
        if claim.granted_days != 0:
            out.append(Agreed(VARIATION_EOT, claim.id, "", claim.description, claim.granted_days, claim.decision_at))
    return out


async def _change_orders(
    session: AsyncSession, project_id: uuid.UUID, contracts: set[uuid.UUID]
) -> tuple[list[Agreed], dict[str, set[uuid.UUID]]]:
    """Approved change orders with something to plan, and which variation orders already have one."""
    from app.modules.changeorders.models import ChangeOrder, ChangeOrderItem

    rows = (
        await session.execute(
            select(
                ChangeOrder.id,
                ChangeOrder.code,
                ChangeOrder.title,
                ChangeOrder.status,
                ChangeOrder.approved_at,
                ChangeOrder.approved_time_days,
                ChangeOrder.time_impact_days,
                ChangeOrder.schedule_impact_days,
                ChangeOrder.cost_impact,
                ChangeOrder.metadata_,
            ).where(ChangeOrder.project_id == project_id)
        )
    ).all()
    approved = [r.id for r in rows if r.status in AGREED_CHANGE]
    scopes: dict[uuid.UUID, Scope] = {}
    repriced: set[uuid.UUID] = set()
    if approved:
        items = await session.execute(
            select(
                ChangeOrderItem.change_order_id,
                ChangeOrderItem.change_type,
                ChangeOrderItem.original_quantity,
                ChangeOrderItem.new_quantity,
            ).where(ChangeOrderItem.change_order_id.in_(approved))
        )
        for order_id, change_type, before, after in items.all():
            if change_type not in ("added", "removed") and before == after and before:
                repriced.add(order_id)
                continue
            scope = scopes.setdefault(order_id, Scope())
            name = change_type if change_type in ("added", "removed") else "changed"
            setattr(scope, name, getattr(scope, name) + 1)
    out: list[Agreed] = []
    mirrored: dict[str, set[uuid.UUID]] = {"variation": set(), "change": set()}
    for row in rows:
        meta = row.metadata_ if isinstance(row.metadata_, dict) else {}
        variation = as_uuid(meta.get("variation_order_id"))
        mirrored["change"].add(row.id)
        if variation:
            mirrored["variation"].add(variation)
        if row.status not in AGREED_CHANGE:
            continue
        days = agreed_days(row.approved_time_days, row.time_impact_days, row.schedule_impact_days)
        scope = scopes.get(row.id)
        # A new price on the same quantities, or an empty order, gives the planner nothing to do.
        if not days and scope is None and (row.id in repriced or not row.cost_impact):
            continue
        contract = as_uuid(meta.get("contract_id"))
        out.append(
            Agreed(
                CHANGE_ORDER,
                row.id,
                row.code,
                row.title,
                days,
                row.approved_at,
                contract if contract in contracts else None,
                scope or Scope(),
                proven=((VARIATION_ORDER, variation),) if variation else (),
            )
        )
    return out, mirrored


async def planner_notes(session: AsyncSession, project_id: uuid.UUID) -> dict[Ref, ScheduleChangeRecord]:
    """What the planner recorded in this project, by the record it is about."""
    rows = await session.execute(
        select(ScheduleChangeRecord)
        .where(ScheduleChangeRecord.project_id == project_id)
        .order_by(ScheduleChangeRecord.created_at, ScheduleChangeRecord.id)
    )
    return {(row.source_kind, row.source_id): row for row in rows.scalars().all()}


async def _legacy_marks(session: AsyncSession, project_id: uuid.UUID) -> dict[str, Any]:
    """Marks 21.2 kept in schedule metadata, archived schedules included, earliest mark winning."""
    rows = await session.execute(select(Schedule.metadata_).where(Schedule.project_id == project_id))
    found: dict[str, Any] = {}
    for metadata in rows.scalars().all():
        marks = metadata.get(HANDLED_CHANGES_KEY) if isinstance(metadata, dict) else None
        for change_id, mark in (marks if isinstance(marks, dict) else {}).items():
            if not isinstance(mark, dict):
                continue
            known = found.get(change_id)
            if known is None or str(mark.get("at") or "") < str(known.get("at") or ""):
                found[change_id] = mark
    return found


async def project_extensions(session: AsyncSession, project_id: uuid.UUID) -> list[Extension]:
    """Every approved change of the project once, oldest decision first."""
    found = group_records(
        await agreed_records(session, project_id),
        await planner_notes(session, project_id),
        await _legacy_marks(session, project_id),
    )
    return sorted(found, key=lambda e: (e.lead.decided_at or "", e.lead.code, str(e.lead.id)))


async def working_schedules(session: AsyncSession, project_id: uuid.UUID) -> list[Any]:
    """Id, name and author of every working schedule of the project, oldest first."""
    rows = await session.execute(
        select(Schedule.id, Schedule.name, Schedule.created_by, Schedule.schedule_type, Schedule.status)
        .where(Schedule.project_id == project_id)
        .order_by(Schedule.created_at, Schedule.id)
    )
    return [row for row in rows.all() if is_working_schedule(row.schedule_type, row.status)]


async def note_for(session: AsyncSession, project_id: uuid.UUID, record: Agreed) -> ScheduleChangeRecord:
    """The planner's row about ``record``, added when there is none yet."""
    found = await session.execute(
        select(ScheduleChangeRecord).where(
            ScheduleChangeRecord.source_kind == record.kind, ScheduleChangeRecord.source_id == record.id
        )
    )
    note = found.scalar_one_or_none()
    if note is None:
        note = ScheduleChangeRecord(project_id=project_id, source_kind=record.kind, source_id=record.id)
        session.add(note)
        await session.flush()
    return note


async def lock_project(session: AsyncSession, project_id: uuid.UUID) -> None:
    """One planner decision at a time per project; other rows of the project stay writable."""
    from app.modules.projects.models import Project

    await session.execute(select(Project.id).where(Project.id == project_id).with_for_update(key_share=True))


# ── What the data path check asks ──────────────────────────────────────────


async def pending_time_kinds(session: AsyncSession, project_id: uuid.UUID) -> list[str]:
    """The register of every claim or change that asks for time and is not decided yet."""
    from app.modules.changeorders.models import ChangeOrder
    from app.modules.contracts.models import Contract, EOTClaim
    from app.modules.variations.models import ExtensionOfTimeClaim

    orders = await session.execute(
        select(ChangeOrder.approved_time_days, ChangeOrder.time_impact_days, ChangeOrder.schedule_impact_days).where(
            ChangeOrder.project_id == project_id, ChangeOrder.status.in_(OPEN_CHANGE)
        )
    )
    out = [CHANGE_ORDER for row in orders.all() if agreed_days(*row) > 0]
    claims = await session.execute(
        select(EOTClaim.id)
        .join(Contract, Contract.id == EOTClaim.contract_id)
        .where(Contract.project_id == project_id, EOTClaim.status.in_(OPEN_EOT), EOTClaim.days_claimed > 0)
    )
    out += [CONTRACT_EOT for _ in claims.all()]
    raised = await session.execute(
        select(ExtensionOfTimeClaim.id).where(
            ExtensionOfTimeClaim.project_id == project_id,
            ExtensionOfTimeClaim.status.in_(OPEN_EOT),
            ExtensionOfTimeClaim.requested_days > 0,
        )
    )
    out += [VARIATION_EOT for _ in raised.all()]
    return out
