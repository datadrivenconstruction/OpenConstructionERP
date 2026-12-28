# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The payment breakdown of a contract: preview first, a person confirms.

The mapping is always read and written whole: the preview takes every share
the contract should have, works out what would change, and hands back a
fingerprint of what it saw. Apply takes the same shares and the fingerprint,
and refuses when a line, a position or the mapping moved in between.

What apply never touches: the contract sum, the value of an existing line,
and any claim. A claim keeps the weights and readings it was built from in
its own record (``line_sources``).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.csv_safety import neutralise_formula
from app.core.currency_registry import money_quantum
from app.core.i18n import get_locale
from app.modules.contracts.messages import translate as contracts_message
from app.modules.contracts.models import Contract, ContractLine, SovAllocation
from app.modules.contracts.sov_breakdown import (
    BASIS_AMOUNT,
    BASIS_PERCENT,
    BASIS_REST,
    HUNDRED,
    Q4,
    Q6,
    TABLE_COLUMNS,
    ZERO,
    Share,
    allocate_exact,
    split_position,
    weighted_percent,
)
from app.modules.contracts.sov_breakdown_rules import evaluate

#: ``ContractLine.metadata_`` key: "manual" when a person said the line is not
#: measured from the bill (mobilisation, insurance, bonds), so it is not pending.
SOV_BASIS_META_KEY = "sov_basis"
SOV_BASIS_MANUAL = "manual"

NEW_VALUES_MAPPED = "mapped"
NEW_VALUES_CONTRACT_SUM = "contract_sum"

GROUP_EXISTING = "existing"
GROUP_POSITION = "position"
GROUP_SECTION = "section"
GROUP_CLASSIFICATION = "classification"

LUMP_SUM_UNIT = "ls"


def _dec(value: Any) -> Decimal:
    try:
        number = Decimal(str(value if value not in (None, "") else 0))
    except (InvalidOperation, ValueError):
        return ZERO
    return number if number.is_finite() else ZERO


def _text(value: Decimal) -> str:
    """Money as the reader gets it: always four decimals, never an exponent."""
    return str(value.quantize(Q4))


def refusal(key: str, *, error: str = "", params: dict[str, Any] | None = None, **detail: Any) -> HTTPException:
    """A 409 worded in the reader's language by the message ``key``, whose last part is the error code.

    ``error`` names another code; ``params`` also travel in the detail, for the screen.
    """
    words = params or {}
    message = contracts_message(key, locale=get_locale(), **words)
    code = error or key.rsplit(".", 1)[-1]
    return HTTPException(
        status.HTTP_409_CONFLICT, detail={"error": code, "message": message, "params": words, **detail}
    )


# ── Reading the stored mapping ─────────────────────────────────────────────


async def allocations_by_line(session: AsyncSession, contract_id: uuid.UUID) -> dict[uuid.UUID, list[SovAllocation]]:
    """The stored shares of every mapped line of a contract."""
    rows = await session.execute(
        select(SovAllocation)
        .where(SovAllocation.contract_id == contract_id)
        .order_by(SovAllocation.source_ordinal, SovAllocation.boq_position_id)
    )
    found: dict[uuid.UUID, list[SovAllocation]] = {}
    for row in rows.scalars().all():
        found.setdefault(row.contract_line_id, []).append(row)
    return found


async def copy_allocations(
    session: AsyncSession, source_id: uuid.UUID, target_id: uuid.UUID, line_ids: dict[uuid.UUID, uuid.UUID]
) -> None:
    """Give copied lines the shares of the lines they were copied from.

    A position whose other shares stay behind (a subcontract takes some lines
    of a contract) is shared out whole over the lines that did come along, in
    the proportions they had: no line of the new contract holds the remainder.
    """
    copied: dict[uuid.UUID, list[SovAllocation]] = {}
    columns = [c.key for c in SovAllocation.__table__.columns if c.key not in {"id", "created_at", "updated_at"}]
    for line_id, rows in (await allocations_by_line(session, source_id)).items():
        if line_id not in line_ids:
            continue
        for row in rows:
            values = {name: getattr(row, name) for name in columns}
            copy = SovAllocation(**{**values, "contract_id": target_id, "contract_line_id": line_ids[line_id]})
            copied.setdefault(row.boq_position_id, []).append(copy)
    for rows in copied.values():
        _make_whole(rows)
        session.add_all(rows)
    await session.flush()
    await _link_whole_lines(session, target_id, copied)


def _make_whole(rows: list[SovAllocation]) -> None:
    """Scale the shares of one position up to all of it, when they are less than that."""
    total = _dec(rows[0].source_total)
    by_amount = bool(total)
    whole = abs(total) if by_amount else HUNDRED
    held = [abs(_dec(r.amount)) if by_amount else _dec(r.share_percent) for r in rows]
    if not ZERO < sum(held, ZERO) < whole:
        return
    parts = allocate_exact(whole, held, Q4 if by_amount else Q6)
    for row, part in zip(rows, parts, strict=True):
        row.basis = BASIS_AMOUNT if by_amount else BASIS_PERCENT
        if by_amount:
            row.amount = part if total > ZERO else -part
        row.share_percent = (part * HUNDRED / whole).quantize(Q6)
    rows[-1].basis = BASIS_REST


async def _link_whole_lines(
    session: AsyncSession, contract_id: uuid.UUID, copied: dict[uuid.UUID, list[SovAllocation]]
) -> None:
    """A line that now covers one whole position carries the plain link too, as after apply."""
    from app.modules.contracts.service import BOQ_POSITION_META_KEY  # noqa: PLC0415

    by_line: dict[uuid.UUID, list[SovAllocation]] = {}
    for rows in copied.values():
        for row in rows:
            by_line.setdefault(row.contract_line_id, []).append(row)
    whole = {k: v[0] for k, v in by_line.items() if len(v) == 1 and _dec(v[0].share_percent) == HUNDRED}
    if not whole:
        return
    for line in (await session.execute(select(ContractLine).where(ContractLine.id.in_(whole)))).scalars().all():
        link = str(whole[line.id].boq_position_id)
        if (line.metadata_ or {}).get(BOQ_POSITION_META_KEY) != link:
            line.metadata_ = {**(line.metadata_ or {}), BOQ_POSITION_META_KEY: link}
    await session.flush()


def sources_hash(sources: list[dict[str, Any]]) -> str:
    """What stands behind a line's percent, as one value to compare; empty for a line without a mapping."""
    if not sources:
        return ""
    return hashlib.sha256(json.dumps(sources, sort_keys=True, default=str).encode()).hexdigest()


class BreakdownReader:
    """Percent complete of mapped lines, from the progress readings of their positions."""

    def __init__(
        self,
        project_id: uuid.UUID,
        rows: dict[uuid.UUID, list[SovAllocation]],
        progress_repo: Any,
        as_of: datetime | None,
        existing: set[uuid.UUID] | None = None,
    ) -> None:
        self._project_id = project_id
        self._existing = existing
        self._rows = rows
        self._progress = progress_repo
        self._as_of = as_of
        self._latest: dict[uuid.UUID, Any] = {}

    @classmethod
    async def load(
        cls, session: AsyncSession, contract: Contract, progress_repo: Any, as_of: datetime | None
    ) -> BreakdownReader:
        from app.modules.boq.models import Position  # noqa: PLC0415

        rows = await allocations_by_line(session, contract.id)
        named = {row.boq_position_id for own in rows.values() for row in own}
        existing: set[uuid.UUID] = set()
        if named:
            existing = set((await session.execute(select(Position.id).where(Position.id.in_(named)))).scalars().all())
        return cls(contract.project_id, rows, progress_repo, as_of, existing)

    def covers(self, line_id: uuid.UUID) -> bool:
        return line_id in self._rows

    def positions(self, line_id: uuid.UUID) -> set[uuid.UUID]:
        return {row.boq_position_id for row in self._rows.get(line_id, [])}

    def share(self, line_id: uuid.UUID, position_id: uuid.UUID) -> SovAllocation | None:
        return next((r for r in self._rows.get(line_id, []) if r.boq_position_id == position_id), None)

    def missing(self, line_id: uuid.UUID) -> list[str]:
        """Numbers of the line's positions that were deleted from the bill, their readings with them."""
        rows = self._rows.get(line_id, [])
        return [
            row.source_ordinal or str(row.boq_position_id)[:8]
            for row in rows
            if self._existing is not None and row.boq_position_id not in self._existing
        ]

    def whole_position(self, line_id: uuid.UUID) -> uuid.UUID | None:
        """The position of a line that covers exactly one, all of it: the same as a single link."""
        rows = self._rows.get(line_id, [])
        if len(rows) == 1 and _dec(rows[0].share_percent) == HUNDRED:
            return rows[0].boq_position_id
        return None

    async def latest(self, position_id: uuid.UUID) -> Any:
        """The latest reading of a position, read once however many lines share it."""
        if position_id not in self._latest:
            self._latest[position_id] = await self._progress.get_latest_for_position(
                self._project_id, position_id, as_of=self._as_of
            )
        return self._latest[position_id]

    async def sources(self, line_id: uuid.UUID) -> list[dict[str, Any]]:
        """The positions and readings behind the line now; empty without a mapping or a reading."""
        reading = await self.read(line_id)
        return reading[1] if reading is not None else []

    async def read(
        self, line_id: uuid.UUID, measured_now: dict[uuid.UUID, tuple[Any, str]] | None = None
    ) -> tuple[Any, list[dict[str, Any]]] | None:
        """The line's weighted percent as a reading, with every position behind it.

        ``measured_now`` gives positions a quantity and unit measured to date
        that no progress reading carries yet; it stands in for the reading.

        ``None`` when none of the positions has a reading. A quantity measured
        on site counts as its share of the position's own quantity: the line's
        quantity belongs to all its positions together.
        """
        from app.modules.contracts.measured_quantity import measured_pct, measured_pct_of_entry  # noqa: PLC0415

        sources: list[dict[str, Any]] = []
        weights: list[tuple[Decimal, Decimal | None]] = []
        newest: Any = None
        for row in self._rows.get(line_id, []):
            entry = await self.latest(row.boq_position_id)
            pct: Decimal | None = None
            own = SimpleNamespace(quantity=_dec(row.source_quantity), unit=row.source_unit)
            offered = (measured_now or {}).get(row.boq_position_id)
            if offered is not None:
                entry = None
                pct = min(max(measured_pct(offered[0], offered[1], own) or ZERO, ZERO), HUNDRED)
            elif entry is not None:
                measured = measured_pct_of_entry(entry, own)
                pct = min(max(measured if measured is not None else _dec(entry.percent_complete), ZERO), HUNDRED)
                if newest is None or entry.recorded_at > newest.recorded_at:
                    newest = entry
            weights.append((_dec(row.amount), pct))
            sources.append(
                {
                    "boq_position_id": str(row.boq_position_id),
                    "ordinal": row.source_ordinal,
                    "share_percent": str(row.share_percent),
                    "amount": str(row.amount),
                    "percent": None if pct is None else str(pct.quantize(Q4)),
                    "progress_entry_id": None if entry is None else str(entry.id),
                    "recorded_at": None if entry is None else entry.recorded_at.isoformat(),
                }
            )
        percent = weighted_percent(weights)
        if percent is None:
            return None
        reading = SimpleNamespace(
            percent_complete=percent,
            period_label=getattr(newest, "period_label", None),
            recorded_at=getattr(newest, "recorded_at", None),
            metadata_={},
        )
        return reading, sources


# ── State ──────────────────────────────────────────────────────────────────


@dataclass
class Source:
    """One share as it stands or as it would be written."""

    position_id: uuid.UUID
    basis: str
    value: Decimal | None
    percent: Decimal
    amount: Decimal
    source_total: Decimal

    def same_as(self, other: Source) -> bool:
        return (self.position_id, self.percent, self.amount, self.source_total) == (
            other.position_id,
            other.percent,
            other.amount,
            other.source_total,
        )


@dataclass
class NewLine:
    key: str
    code: str
    description: str = ""
    scope_section: str = ""
    stated: Decimal | None = None
    value: Decimal | None = None


@dataclass
class State:
    """The contract, its billable lines and the bills it is mapped to."""

    contract: Contract
    lines: list[ContractLine]
    stored: dict[uuid.UUID, list[SovAllocation]]
    links: dict[uuid.UUID, uuid.UUID]
    adjusts: dict[uuid.UUID, str]
    billed: dict[uuid.UUID, list[str]]
    positions: dict[uuid.UUID, Any]
    values: dict[uuid.UUID, Decimal]
    parents: dict[uuid.UUID, Any]
    usable: set[uuid.UUID]
    boqs: dict[uuid.UUID, str]
    currency: str

    def current(self) -> dict[str, list[Source]]:
        """Every line's shares now: the stored rows, else the single link as the whole position."""
        out: dict[str, list[Source]] = {}
        for line in self.lines:
            rows = self.stored.get(line.id)
            if rows:
                out[str(line.id)] = [
                    Source(
                        r.boq_position_id,
                        r.basis,
                        None
                        if r.basis == BASIS_REST
                        else _dec(r.share_percent if r.basis == BASIS_PERCENT else r.amount),
                        _dec(r.share_percent),
                        _dec(r.amount),
                        _dec(r.source_total),
                    )
                    for r in rows
                ]
            elif line.id in self.links:
                pos = self.links[line.id]
                total = self.values.get(pos, ZERO)
                out[str(line.id)] = [Source(pos, BASIS_REST, None, HUNDRED, total, total)]
        return out

    def mapping_hash(self) -> str:
        """The mapping an editor starts from. Bill values are left out: those are the fingerprint's business."""
        rows = []
        for line in self.lines:
            stored = self.stored.get(line.id, [])
            for r in stored:
                figures = [format(_dec(x).normalize(), "f") for x in (r.share_percent, r.amount)]
                rows.append([str(line.id), str(r.boq_position_id), r.basis, *figures])
            if not stored and line.id in self.links:
                rows.append([str(line.id), str(self.links[line.id])])
        return hashlib.sha256(json.dumps([sorted(rows), sorted(self.manual())]).encode()).hexdigest()

    def manual(self) -> set[str]:
        return {str(ln.id) for ln in self.lines if (ln.metadata_ or {}).get(SOV_BASIS_META_KEY) == SOV_BASIS_MANUAL}


async def load_state(session: AsyncSession, contract: Contract, boq_ids: Iterable[uuid.UUID] = ()) -> State:
    """Read the contract's lines and mapping, and every bill they or ``boq_ids`` refer to."""
    from app.modules.boq.budget_basis import is_priced_leaf, is_section_row  # noqa: PLC0415
    from app.modules.boq.models import BOQ, Position  # noqa: PLC0415
    from app.modules.boq.service import BOQService, _leaf_total_base_with_resources  # noqa: PLC0415
    from app.modules.contracts.repository import (  # noqa: PLC0415
        ContractLineRepository,
        ProgressClaimLineRepository,
    )
    from app.modules.contracts.service import adjusted_line_for, boq_position_id_for_line  # noqa: PLC0415

    all_lines = list(await ContractLineRepository(session).list_for_contract(contract.id))
    parent_ids = {ln.parent_line_id for ln in all_lines if ln.parent_line_id is not None}
    leaves = {ln.id: ln for ln in all_lines if ln.id not in parent_ids}
    stored = {k: v for k, v in (await allocations_by_line(session, contract.id)).items() if k in leaves}
    links = {
        ln.id: pos
        for ln in leaves.values()
        if ln.id not in stored and (pos := boq_position_id_for_line(ln)) is not None
    }
    adjusts: dict[uuid.UUID, str] = {}
    for ln in leaves.values():
        if ln.id in stored or ln.id in links:
            continue
        target = adjusted_line_for(ln, leaves)
        if target is not None:
            adjusts[ln.id] = target.code or str(target.id)[:8]

    wanted = {r.boq_position_id for rows in stored.values() for r in rows} | set(links.values())
    scope = set(boq_ids)
    if wanted:
        scope |= set((await session.execute(select(Position.boq_id).where(Position.id.in_(wanted)))).scalars().all())
    boqs: dict[uuid.UUID, str] = {}
    rows: list[Any] = []
    if scope:
        # The project filter is what keeps another project's bill out.
        found = await session.execute(
            select(BOQ.id, BOQ.name).where(BOQ.id.in_(scope), BOQ.project_id == contract.project_id)
        )
        boqs = {boq_id: name or "" for boq_id, name in found.all()}
    if boqs:
        result = await session.execute(
            select(Position)
            .where(Position.boq_id.in_(boqs))
            .order_by(Position.boq_id, Position.sort_order, Position.ordinal, Position.id)
        )
        rows = list(result.scalars().all())
    base, fx = "", {}
    if boqs:
        base, fx = await BOQService(session).get_export_fx(next(iter(boqs)))
    by_id = {p.id: p for p in rows}
    positions = {p.id: p for p in rows if not is_section_row(p)}
    return State(
        contract=contract,
        lines=[ln for ln in all_lines if ln.id in leaves],
        stored=stored,
        links=links,
        adjusts=adjusts,
        billed=await ProgressClaimLineRepository(session).claims_billing_lines(list(leaves)),
        positions=positions,
        values={pid: _leaf_total_base_with_resources(p, fx, base).quantize(Q4) for pid, p in positions.items()},
        parents=by_id,
        usable={pid for pid, p in positions.items() if is_priced_leaf(p)},
        boqs=boqs,
        currency=(base or contract.currency or "").upper(),
    )


async def state_for(session: AsyncSession, contract: Contract, payload: Any) -> State:
    """The state a mapping is checked against: the bills it names, and those of the positions it names."""
    from app.modules.boq.models import Position  # noqa: PLC0415

    named = {row.boq_position_id for row in payload.rows}
    bills = set(payload.boq_ids)
    if named:
        bills |= set((await session.execute(select(Position.boq_id).where(Position.id.in_(named)))).scalars().all())
    return await load_state(session, contract, bills)


def _section_of(state: State, position: Any, *, top: bool) -> Any | None:
    """The section a position sits in: its own, or the outermost one."""
    found = None
    seen: set[uuid.UUID] = set()
    at = position.parent_id
    while at is not None and at not in seen:
        seen.add(at)
        parent = state.parents.get(at)
        if parent is None:
            break
        found = parent
        if not top:
            break
        at = parent.parent_id
    return found


# ── Plan ───────────────────────────────────────────────────────────────────


@dataclass
class Plan:
    state: State
    sources: dict[str, list[Source]]
    new_lines: list[NewLine] = field(default_factory=list)
    manual: set[str] = field(default_factory=set)
    changed: list[str] = field(default_factory=list)
    facts: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    fingerprint: str = ""

    def fact(self, key: str, **params: Any) -> None:
        self.facts.setdefault(key, []).append({k: str(v) for k, v in params.items()})


def _line_names(plan: Plan) -> dict[str, str]:
    names = {str(ln.id): ln.code or (ln.description or "")[:40] or str(ln.id)[:8] for ln in plan.state.lines}
    names.update({n.key: n.code for n in plan.new_lines})
    return names


def _lines_on(plan: Plan) -> dict[uuid.UUID, list[str]]:
    found: dict[uuid.UUID, list[str]] = {}
    for key, sources in plan.sources.items():
        for s in sources:
            found.setdefault(s.position_id, []).append(key)
    return found


def _common_facts(plan: Plan) -> None:
    """What the reconciliation reports on a stored mapping and on a proposed one alike."""
    state = plan.state
    names = _line_names(plan)
    for key, sources in plan.sources.items():
        if len(sources) > 1 and not any(s.amount for s in sources):
            plan.fact("no_weight", line=names.get(key, key))
    scheduled = _scheduled(plan)
    contract_sum = _dec(state.contract.total_value)
    if scheduled != contract_sum and (state.lines or plan.new_lines):
        plan.fact("difference", scheduled=scheduled, contract_sum=contract_sum, difference=contract_sum - scheduled)
    pending = _pending_lines(plan)
    mapped = {s.position_id for sources in plan.sources.values() for s in sources}
    open_positions = [pid for pid in state.usable if pid not in mapped]
    if pending or open_positions:
        plan.fact("pending", lines=len(pending), positions=len(open_positions))


def _scheduled(plan: Plan) -> Decimal:
    return sum((_dec(ln.total_value) for ln in plan.state.lines), ZERO) + sum(
        (n.value or ZERO for n in plan.new_lines), ZERO
    )


def _pending_lines(plan: Plan) -> list[str]:
    keys = [str(ln.id) for ln in plan.state.lines if ln.id not in plan.state.adjusts] + [n.key for n in plan.new_lines]
    return [key for key in keys if not plan.sources.get(key) and key not in plan.manual]


def current_plan(state: State) -> Plan:
    """The mapping as it is stored, with what stands out on it."""
    plan = Plan(state=state, sources=state.current(), manual=state.manual())
    names = _line_names(plan)
    for pid, keys in _lines_on(plan).items():
        shares = [s for key in keys for s in plan.sources[key] if s.position_id == pid]
        position = state.positions.get(pid)
        stored = [r for key in keys for r in state.stored.get(uuid.UUID(key), []) if r.boq_position_id == pid]
        ordinal = position.ordinal if position is not None else (stored[0].source_ordinal if stored else str(pid)[:8])
        lines = ", ".join(names[key] for key in keys)
        if position is None:
            plan.fact("bad_target", ordinal=ordinal, line=lines)
            continue
        double = len(keys) > 1 and all(s.percent == HUNDRED for s in shares)
        if double:
            plan.fact("linked_twice", ordinal=ordinal, lines=lines)
        if not stored:
            continue
        total = shares[0].source_total
        whole = (
            sum((s.amount for s in shares), ZERO) == total
            if total
            else sum((s.percent for s in shares), ZERO) == HUNDRED
        )
        if not whole and not double:
            plan.fact("shares", ordinal=ordinal, lines=lines)
        now = state.values[pid]
        if any(_dec(r.source_total) != now for r in stored):
            plan.fact("changed", ordinal=ordinal, before=total, after=now)
    _common_facts(plan)
    return plan


def build_plan(state: State, payload: Any) -> Plan:
    """Work out the mapping ``payload`` asks for. Writes nothing."""
    new_lines = [
        NewLine(n.key, n.code.strip(), n.description.strip(), n.scope_section.strip(), n.value)
        for n in payload.new_lines
    ]
    plan = Plan(state=state, sources={}, new_lines=new_lines)
    order = {str(ln.id): i for i, ln in enumerate(state.lines) if ln.id not in state.adjusts}
    order.update({n.key: len(state.lines) + i for i, n in enumerate(new_lines)})
    names = _line_names(plan)
    quantum = money_quantum(state.currency)

    before = state.current()
    by_position: dict[uuid.UUID, list[tuple[str, Any]]] = {}
    seen: set[tuple[str, uuid.UUID]] = set()
    for row in payload.rows:
        position = state.positions.get(row.boq_position_id)
        known = position is not None and row.boq_position_id in state.usable
        if row.line not in order or not known or (row.line, row.boq_position_id) in seen:
            ordinal = position.ordinal if position is not None else str(row.boq_position_id)[:8]
            plan.fact("bad_target", ordinal=ordinal, line=names.get(row.line, row.line))
            continue
        seen.add((row.line, row.boq_position_id))
        by_position.setdefault(row.boq_position_id, []).append((row.line, row))
    for pid, entries in by_position.items():
        entries.sort(key=lambda entry: order[entry[0]])
        total = state.values[pid]
        if len(entries) > 1 and all(_takes_all(r) for _key, r in entries):
            # Doubles stored before the split existed stay as they are, so other lines can be saved.
            stored_so = all(
                any(s.position_id == pid and s.percent == HUNDRED for s in before.get(key, [])) for key, _r in entries
            )
            lines = ", ".join(names[key] for key, _r in entries)
            plan.fact("linked_twice" if stored_so else "two_wholes", ordinal=state.positions[pid].ordinal, lines=lines)
            if stored_so:
                for key, _r in entries:
                    plan.sources.setdefault(key, []).append(Source(pid, BASIS_REST, None, HUNDRED, total, total))
            continue
        split = split_position(total, [Share(r.basis, _dec(r.value)) for _key, r in entries], quantum)
        if split.problem:
            plan.fact(
                "shares",
                ordinal=state.positions[pid].ordinal,
                lines=", ".join(names[key] for key, _r in entries),
            )
            continue
        for (key, row), amount, percent in zip(entries, split.amounts, split.percents, strict=True):
            value = None if row.basis == BASIS_REST else _dec(row.value)
            plan.sources.setdefault(key, []).append(Source(pid, row.basis, value, percent, amount, total))
    position_order = {pid: i for i, pid in enumerate(state.positions)}
    for sources in plan.sources.values():
        sources.sort(key=lambda s: position_order[s.position_id])
    plan.manual = {key for key in payload.manual_lines if key in order and not plan.sources.get(key)}

    _value_new_lines(plan, payload.new_line_values, quantum)
    for ln in state.lines:
        key = str(ln.id)
        old, new = before.get(key, []), plan.sources.get(key, [])
        old = sorted(old, key=lambda s: position_order.get(s.position_id, -1))
        if len(old) != len(new) or not all(a.same_as(b) for a, b in zip(old, new, strict=True)):
            plan.changed.append(key)
            if ln.id in state.billed:
                plan.fact("billed", line=names[key], claims=", ".join(n for n in state.billed[ln.id] if n))
    _common_facts(plan)
    plan.fingerprint = _fingerprint(plan)
    return plan


def _takes_all(row: Any) -> bool:
    return row.basis == BASIS_REST or (row.basis == BASIS_PERCENT and _dec(row.value) == HUNDRED)


def _value_new_lines(plan: Plan, basis: str, quantum: Decimal) -> None:
    """Give new lines their value: as stated, their positions' total, or a share of the contract sum."""
    state = plan.state
    mapped = {n.key: sum((s.amount for s in plan.sources.get(n.key, [])), ZERO) for n in plan.new_lines}
    open_lines: list[NewLine] = []
    for line in plan.new_lines:
        # A line worth nothing bills nothing, so a stated zero is a value nobody gave.
        if line.stated:
            line.value = line.stated.quantize(Q4)
        else:
            open_lines.append(line)
    if basis == NEW_VALUES_CONTRACT_SUM and open_lines:
        left = _dec(state.contract.total_value) - _scheduled(plan)
        weights = [mapped[n.key] for n in open_lines]
        if left > ZERO and all(w > ZERO for w in weights):
            for line, value in zip(open_lines, allocate_exact(left, weights, quantum), strict=True):
                line.value = value
    elif (state.contract.currency or state.currency).upper() == state.currency:
        # Bill money is in the project currency; a contract in another one states its values.
        for line in open_lines:
            line.value = mapped[line.key] or None
    for line in plan.new_lines:
        if line.value is None:
            plan.fact("no_value", line=line.code)


def _fingerprint(plan: Plan) -> str:
    """What the preview showed: the contract, its mapping before, and the mapping after."""
    state = plan.state

    def figure(value: Any) -> str:
        """One spelling per number: 1200 in memory is 1200.0000 once the row is read again."""
        return "" if value is None else format(_dec(value).normalize(), "f")

    def shares(sources: dict[str, list[Source]]) -> list[Any]:
        return sorted(
            [key, str(s.position_id), s.basis, figure(s.percent), figure(s.amount), figure(s.source_total)]
            for key, items in sources.items()
            for s in items
        )

    seen = {
        "contract": [figure(state.contract.total_value), state.contract.status],
        "lines": [[str(ln.id), figure(ln.total_value)] for ln in state.lines],
        "billed": sorted([str(k), *v] for k, v in state.billed.items()),
        "manual": [sorted(state.manual()), sorted(plan.manual)],
        "before": shares(state.current()),
        "after": shares(plan.sources),
        "new": [[n.key, n.code, n.description, n.scope_section, figure(n.value)] for n in plan.new_lines],
    }
    return hashlib.sha256(json.dumps(seen, sort_keys=True).encode()).hexdigest()


# ── What the screen shows ──────────────────────────────────────────────────


async def view(plan: Plan, *, with_positions: bool = True) -> dict[str, Any]:
    """The breakdown as the screen reads it: lines, positions, reconciliation, findings."""
    state = plan.state
    contract = state.contract
    stored_ordinal = {r.boq_position_id: r.source_ordinal for rows in state.stored.values() for r in rows}

    def source_row(s: Source) -> dict[str, Any]:
        position = state.positions.get(s.position_id)
        return {
            "boq_position_id": str(s.position_id),
            "ordinal": position.ordinal if position is not None else stored_ordinal.get(s.position_id, ""),
            "description": (position.description or "") if position is not None else "",
            "missing": position is None,
            "basis": s.basis,
            "value": None if s.value is None else str(s.value.normalize() + 0),
            "percent": str(s.percent),
            "amount": _text(s.amount),
        }

    def line_row(key: str, code: str, text: str, section: str, value: Decimal | None) -> dict[str, Any]:
        sources = plan.sources.get(key, [])
        return {
            "id": key,
            "code": code,
            "description": text,
            "scope_section": section,
            "total_value": None if value is None else _text(value),
            "mapped_amount": _text(sum((s.amount for s in sources), ZERO)),
            "manual": key in plan.manual,
            "changed": key in plan.changed,
            "is_new": False,
            "billed_on": [],
            "adjusts": "",
            "in_breakdown": False,
            "sources": [source_row(s) for s in sources],
        }

    lines = []
    for ln in state.lines:
        row = line_row(str(ln.id), ln.code or "", ln.description or "", ln.scope_section or "", _dec(ln.total_value))
        row["billed_on"] = [n for n in state.billed.get(ln.id, []) if n]
        row["adjusts"] = state.adjusts.get(ln.id, "")
        row["in_breakdown"] = ln.id in state.stored
        lines.append(row)
    for new in plan.new_lines:
        row = line_row(new.key, new.code, new.description, new.scope_section, new.value)
        row["is_new"] = row["changed"] = True
        lines.append(row)

    findings = await evaluate(plan.facts)
    scheduled = _scheduled(plan)
    contract_sum = _dec(contract.total_value)
    mapped = {s.position_id for sources in plan.sources.values() for s in sources}
    in_play = state.usable | (mapped & set(state.positions))
    out: dict[str, Any] = {
        "contract_id": str(contract.id),
        "contract_status": contract.status,
        "currency": contract.currency or "",
        "bill_currency": state.currency,
        "can_edit": contract.status in _linkable_statuses(),
        "can_add_lines": contract.status == "draft",
        "contract_sum": _text(contract_sum),
        "scheduled_total": _text(scheduled),
        "difference": _text(contract_sum - scheduled),
        "bill_total": _text(sum((state.values[pid] for pid in in_play), ZERO)),
        "bill_unmapped": _text(sum((state.values[pid] for pid in in_play - mapped), ZERO)),
        "line_count": len(lines),
        "pending_lines": len(_pending_lines(plan)),
        "position_count": len(in_play),
        "pending_positions": len(in_play - mapped),
        "boqs": [{"id": str(boq_id), "name": name} for boq_id, name in state.boqs.items()],
        "lines": lines,
        "findings": findings,
        "changed_lines": len(plan.changed) + len(plan.new_lines),
        "can_apply": bool(plan.fingerprint)
        and bool(plan.changed or plan.new_lines or plan.manual != state.manual())
        and not any(f["severity"] == "error" for f in findings),
        "fingerprint": plan.fingerprint,
        "mapping_hash": state.mapping_hash(),
    }
    if with_positions:
        out["positions"] = []
        for pid, p in state.positions.items():
            if pid not in in_play:
                continue
            section = _section_of(state, p, top=False)
            out["positions"].append(
                {
                    "id": str(pid),
                    "boq_id": str(p.boq_id),
                    "ordinal": p.ordinal or "",
                    "description": p.description or "",
                    "section": (section.description or section.ordinal or "") if section is not None else "",
                    "unit": p.unit or "",
                    "quantity": str(_dec(p.quantity)),
                    "total": str(state.values[pid]),
                }
            )
    return out


def _linkable_statuses() -> frozenset[str]:
    from app.modules.contracts.service import LINE_LINKABLE_CONTRACT_STATUSES  # noqa: PLC0415

    return LINE_LINKABLE_CONTRACT_STATUSES


# ── Suggest and import: both only draft a mapping ──────────────────────────


async def suggest(session: AsyncSession, contract: Contract, boq_id: uuid.UUID, group_by: str) -> dict[str, Any]:
    """Draft shares for the positions of one bill that no line covers yet.

    A group goes on the payment line that carries its code. A group without
    one becomes a new line while the contract is a draft; on a signed contract
    it is returned as unmatched, for a person to map.
    """
    from app.modules.projects.models import Project  # noqa: PLC0415

    state = await load_state(session, contract, [boq_id])
    if boq_id not in state.boqs:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={
                "error": "breakdown_boq_not_found",
                "message": contracts_message("api.errors.breakdown_boq_not_found", locale=get_locale()),
            },
        )
    standard = ""
    if group_by == GROUP_CLASSIFICATION:
        project = await session.get(Project, contract.project_id)
        standard = (getattr(project, "classification_standard", "") or "") if project is not None else ""
    lines = {}
    for ln in state.lines:
        if ln.code and ln.id not in state.adjusts:
            lines.setdefault(ln.code.strip().casefold(), str(ln.id))
    mapped = {s.position_id for sources in state.current().values() for s in sources}
    rows: list[dict[str, Any]] = []
    new_lines: dict[str, dict[str, Any]] = {}
    unmatched = 0
    for pid, position in state.positions.items():
        if position.boq_id != boq_id or pid in mapped or pid not in state.usable:
            continue
        code, text = _group(state, position, group_by, standard)
        key = lines.get(code.casefold()) if code else None
        if key is None and group_by == GROUP_EXISTING:
            key = _line_by_section(state, position, lines)
        if key is None and code and group_by != GROUP_EXISTING and contract.status == "draft":
            key = f"new:{code[:80]}"
            new_lines.setdefault(key, {"key": key, "code": code[:80], "description": text, "scope_section": ""})
        if key is None:
            unmatched += 1
            continue
        rows.append({"line": key, "boq_position_id": str(pid), "basis": BASIS_REST, "value": None})
    return {"rows": rows, "new_lines": list(new_lines.values()), "unmatched": unmatched, "problems": []}


def _group(state: State, position: Any, group_by: str, standard: str) -> tuple[str, str]:
    """The code and wording of the payment line a position belongs to."""
    if group_by in (GROUP_POSITION, GROUP_EXISTING):
        return (position.ordinal or "").strip(), position.description or ""
    if group_by == GROUP_CLASSIFICATION:
        codes = position.classification if isinstance(position.classification, dict) else {}
        code = str(codes.get(standard) or "").strip()
        return code, code
    section = _section_of(state, position, top=True)
    if section is None:
        return "", ""
    return (section.ordinal or "").strip(), section.description or section.ordinal or ""


def _line_by_section(state: State, position: Any, lines: dict[str, str]) -> str | None:
    """The payment line that carries the code of the nearest section above the position."""
    seen: set[uuid.UUID] = set()
    at = position.parent_id
    while at is not None and at not in seen:
        seen.add(at)
        parent = state.parents.get(at)
        if parent is None:
            return None
        key = lines.get((parent.ordinal or "").strip().casefold())
        if key is not None:
            return key
        at = parent.parent_id
    return None


def unreadable_file(code: int) -> HTTPException:
    message = contracts_message("api.errors.breakdown_file_unreadable", locale=get_locale())
    return HTTPException(code, detail={"error": "breakdown_file_unreadable", "message": message})


async def read_file(
    session: AsyncSession, contract: Contract, boq_id: uuid.UUID | None, content: bytes, file_name: str
) -> dict[str, Any]:
    """Draft a mapping from an imported table; what cannot be placed is listed by row."""
    from app.core.upload_guards import reject_if_xlsx_bomb  # noqa: PLC0415
    from app.modules.contracts.sov_breakdown import read_table  # noqa: PLC0415
    from app.modules.owner_schedule.engine import ScheduleFileError, read_grid  # noqa: PLC0415

    reject_if_xlsx_bomb(content)
    try:
        grid = read_grid(content, file_name, percent_points=True)
    except ScheduleFileError as exc:
        raise unreadable_file(status.HTTP_422_UNPROCESSABLE_CONTENT) from exc
    table, problems = read_table(grid.rows)
    state = await load_state(session, contract, [boq_id] if boq_id else [])
    lines: dict[str, str] = {}
    for ln in state.lines:
        if ln.code and ln.id not in state.adjusts:
            lines.setdefault(ln.code.strip().casefold(), str(ln.id))
    by_ordinal: dict[str, list[uuid.UUID]] = {}
    for pid in state.positions:
        if boq_id is None or state.positions[pid].boq_id == boq_id:
            by_ordinal.setdefault((state.positions[pid].ordinal or "").strip().casefold(), []).append(pid)
    agreed = {str(ln.id): _dec(ln.total_value) for ln in state.lines}
    differs: set[str] = set()
    rows: list[dict[str, Any]] = []
    new_lines: dict[str, dict[str, Any]] = {}
    for item in table:
        key = lines.get(item.line_code.casefold())
        if key is not None and item.line_value not in (None, agreed[key]) and key not in differs:
            # The agreed value stands; the shares of the row are still read.
            differs.add(key)
            params = {"value": item.line_code, "stated": str(item.line_value), "stored": _text(agreed[key])}
            problems.append({"row": item.row, "key": "value_differs", "params": params})
        if key is None:
            if contract.status != "draft":
                problems.append({"row": item.row, "key": "line_unknown", "params": {"value": item.line_code}})
                continue
            key = f"new:{item.line_code[:80]}"
            new = new_lines.setdefault(
                key,
                {"key": key, "code": item.line_code[:80], "description": "", "scope_section": "", "value": None},
            )
            new["description"] = new["description"] or item.line_description
            if item.line_value is not None:
                stated = str(item.line_value)
                if new["value"] not in (None, stated):
                    problems.append({"row": item.row, "key": "two_values", "params": {"value": item.line_code}})
                    continue
                new["value"] = stated
        if not item.boq_position:
            continue
        found = by_ordinal.get(item.boq_position.casefold(), [])
        if len(found) != 1:
            reason = "position_twice" if found else "position_unknown"
            problems.append({"row": item.row, "key": reason, "params": {"value": item.boq_position}})
            continue
        rows.append(
            {
                "line": key,
                "boq_position_id": str(found[0]),
                "basis": item.share.basis,
                "value": None if item.share.basis == BASIS_REST else str(item.share.value),
            }
        )
    problems.sort(key=lambda p: p["row"])
    return {"rows": rows, "new_lines": list(new_lines.values()), "unmatched": 0, "problems": problems}


def export_csv(state: State) -> str:
    """The stored breakdown as the table the import reads."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(TABLE_COLUMNS)
    current = state.current()
    for ln in state.lines:
        if ln.id in state.adjusts:
            continue
        head = [ln.code or "", ln.description or "", format(_dec(ln.total_value), "f")]
        for s in current.get(str(ln.id)) or [None]:
            tail = ["", "", ""]
            if s is not None:
                position = state.positions.get(s.position_id)
                by_percent = s.basis == BASIS_PERCENT or s.percent == HUNDRED or not s.amount
                tail = [
                    position.ordinal if position is not None else "",
                    format(s.percent, "f") if by_percent else "",
                    "" if by_percent else format(s.amount, "f"),
                ]
            writer.writerow([neutralise_formula(cell) for cell in head] + [neutralise_formula(c) for c in tail])
    return out.getvalue()


# ── Apply ──────────────────────────────────────────────────────────────────


async def apply(
    session: AsyncSession, contract_id: uuid.UUID, payload: Any, fingerprint: str, *, actor_id: str | None
) -> dict[str, Any]:
    """Write a previewed mapping.

    Raises:
        HTTPException: 409 ``breakdown_mapping_moved`` when the mapping is no
            longer the one the editor opened, ``contract_closed``, ``contract_lines_frozen`` for
            new lines on a signed contract, ``breakdown_preview_stale`` when
            anything the preview showed has moved, and ``breakdown_blocked``
            while an error finding stands.
    """
    from app.core.audit import audit_log  # noqa: PLC0415
    from app.modules.contracts.service import BOQ_POSITION_META_KEY, ContractsService  # noqa: PLC0415

    service = ContractsService(session)
    # Two people confirming at once queue here; the second finds its preview stale.
    contract = await service._lock_contract_for_reconcile(contract_id)
    if contract.status not in _linkable_statuses():
        raise refusal("api.errors.breakdown_closed", error="contract_closed", status=contract.status)
    if payload.new_lines:
        await service._assert_contract_lines_editable(contract_id)
    state = await state_for(session, contract, payload)
    # The whole mapping is replaced, so one written since this editor opened would be undone unseen.
    if payload.mapping_hash and payload.mapping_hash != state.mapping_hash():
        raise refusal("api.errors.breakdown_mapping_moved")
    plan = build_plan(state, payload)
    if plan.fingerprint != fingerprint:
        raise refusal("api.errors.breakdown_preview_stale")
    findings = await evaluate(plan.facts)
    if any(f["severity"] == "error" for f in findings):
        raise refusal("api.errors.breakdown_blocked", findings=findings)

    before = state.current()
    targets = {str(ln.id): ln for ln in state.lines}
    created = _new_rows(plan)
    session.add_all(created.values())
    await session.flush()
    targets.update(created)
    touched = [*plan.changed, *created]
    await session.execute(
        delete(SovAllocation).where(SovAllocation.contract_line_id.in_([targets[k].id for k in touched]))
    )
    linked: list[ContractLine] = []
    for key, line in targets.items():
        sources = plan.sources.get(key, [])
        meta = dict(line.metadata_ or {})
        if key in touched:
            session.add_all(_row(plan, line, s, actor_id) for s in sources)
            # A line that covers one whole position keeps the plain link too, so
            # everything that reads it (change orders, cost lines) still does.
            whole = len(sources) == 1 and sources[0].percent == HUNDRED
            meta[BOQ_POSITION_META_KEY] = str(sources[0].position_id) if whole else None
            if whole and line.cost_line_id is None:
                linked.append(line)
        meta[SOV_BASIS_META_KEY] = SOV_BASIS_MANUAL if key in plan.manual else None
        meta = {k: v for k, v in meta.items() if v is not None or k not in (BOQ_POSITION_META_KEY, SOV_BASIS_META_KEY)}
        if meta != (line.metadata_ or {}):
            line.metadata_ = meta
    await session.flush()
    if linked:
        await service._inherit_line_cost_lines(contract_id, linked)

    def as_log(sources: list[Source]) -> list[dict[str, str]]:
        return [
            {"boq_position_id": str(s.position_id), "percent": str(s.percent), "amount": _text(s.amount)}
            for s in sources
        ]

    await audit_log(
        session,
        action="map_sov_breakdown",
        entity_type="contract",
        entity_id=str(contract_id),
        user_id=actor_id,
        details={
            "lines": [
                {
                    "contract_line_id": str(targets[key].id),
                    "created": key in created,
                    "billed_on": state.billed.get(targets[key].id, []),
                    "before": as_log(before.get(key, [])),
                    "after": as_log(plan.sources.get(key, [])),
                }
                for key in touched
            ],
            "not_measured": sorted(str(targets[key].id) for key in plan.manual),
        },
    )
    fresh = await state_for(session, contract, payload)
    return await view(current_plan(fresh))


def _new_rows(plan: Plan) -> dict[str, ContractLine]:
    """The payment lines to add. One that is a single whole position keeps its unit, quantity and rate."""
    state = plan.state
    order = max((ln.order_index or 0 for ln in state.lines), default=-1) + 1
    rows: dict[str, ContractLine] = {}
    for index, new in enumerate(plan.new_lines):
        value = new.value or ZERO
        unit, quantity, rate = LUMP_SUM_UNIT, Decimal("1"), value
        sources = plan.sources.get(new.key, [])
        if len(sources) == 1 and sources[0].percent == HUNDRED:
            position = state.positions[sources[0].position_id]
            measured, priced = _dec(position.quantity), _dec(position.unit_rate)
            fits = measured == measured.quantize(Q4) and priced == priced.quantize(Q4)
            if measured and fits and measured * priced == value:
                unit, quantity, rate = position.unit or "", measured, priced
        rows[new.key] = ContractLine(
            id=uuid.uuid4(),
            contract_id=state.contract.id,
            code=new.code,
            description=new.description,
            scope_section=new.scope_section or None,
            unit=unit,
            quantity=quantity,
            unit_rate=rate,
            total_value=value,
            order_index=order + index,
            metadata_={},
        )
    return rows


def _row(plan: Plan, line: ContractLine, source: Source, actor_id: str | None) -> SovAllocation:
    position = plan.state.positions[source.position_id]
    return SovAllocation(
        contract_id=plan.state.contract.id,
        contract_line_id=line.id,
        boq_position_id=source.position_id,
        basis=source.basis,
        share_percent=source.percent,
        amount=source.amount,
        source_total=source.source_total,
        source_currency=plan.state.currency[:3],
        source_quantity=str(position.quantity or "0"),
        source_unit=position.unit or "",
        source_ordinal=position.ordinal or "",
        source_version=position.version,
        created_by=actor_id,
    )
