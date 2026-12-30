# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The request workspace: several RFQs and tender packages built from one bill in one step."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import get_locale
from app.core.json_merge import merge_metadata
from app.core.validation.engine import validation_engine
from app.modules.rfq_bidding.boq_resources import MAX_TRACKED_POSITIONS
from app.modules.rfq_bidding.budget_split import LineShare, round_to_total, split_budget, unconverted_amounts
from app.modules.rfq_bidding.models import RFQ, RFQLine
from app.modules.rfq_bidding.request_workspace import (
    LINE_QUANTUM,
    Bill,
    BillNode,
    Coverage,
    Excess,
    Ledger,
    RequestRef,
    build_bill,
    coverage,
    excesses,
    scale_portions,
)
from app.modules.rfq_bidding.schemas import RFQCreate
from app.modules.rfq_bidding.service import RFQService
from app.modules.rfq_bidding.workspace_schemas import (
    MAX_LINES_PER_RFQ,
    BudgetContract,
    BudgetLineShare,
    BudgetSplitResponse,
    CoverageResponse,
    CreatedRequest,
    DraftPortion,
    DraftRequest,
    ExcessResponse,
    RequestRefResponse,
    RequestTarget,
    UnconvertedAmount,
    WorkspaceComponent,
    WorkspaceNode,
    WorkspaceResponse,
    WorkspaceSave,
    WorkspaceSaveResponse,
)
from app.modules.rfq_bidding.workspace_validators import RFQ_BUDGET_RULE_SET, RFQ_WORKSPACE_RULE_SET
from app.modules.tendering.messages import translate as tender_message
from app.modules.tendering.package_contents import (
    SCOPE_KEY,
    SCOPE_KINDS,
    line_components,
    read_scope,
    scope_to_metadata,
)

if TYPE_CHECKING:
    from app.modules.tendering.models import TenderPackage

logger = logging.getLogger(__name__)

#: ``metadata.source`` of an RFQ line made here; ``portions`` holds what it takes from each bill line.
LINE_SOURCE = "boq_workspace"
PORTIONS_KEY = "portions"
_MAX_REPORTED = 100
_UNIT_CHARS = 20


def _refuse(code: str, http_status: int = status.HTTP_422_UNPROCESSABLE_CONTENT, **details: Any) -> HTTPException:
    return HTTPException(status_code=http_status, detail={"code": code, **details})


def _stored_portions(raw: Any) -> dict[str, Decimal]:
    """The readable portions of a stored RFQ line."""
    out: dict[str, Decimal] = {}
    if isinstance(raw, dict):
        for pid, value in raw.items():
            try:
                quantity = Decimal(str(value))
            except InvalidOperation:
                continue
            if quantity.is_finite() and quantity >= 0:
                out[str(pid)] = quantity
    return out


def _plain(value: Decimal) -> str:
    return format(value, "f")


#: The line of the bill on screen that a line of a request stands for, or None when it has none.
Place = Callable[[str], str | None]


def _same(position_id: str) -> str | None:
    return position_id


def record_rfq_line(
    ledger: Ledger,
    bill: Bill,
    request: RequestRef,
    meta: dict,
    unit: str,
    quantity: Decimal,
    place: Place = _same,
) -> None:
    """Add one stored RFQ line to the ledger.

    ``bill`` is the bill the request was made from.

    A line made from the resource summary names a resource of the whole bill; a
    line made in the workspace also records what it takes from each bill line.
    When the buyer changed the quantity in the RFQ editor, the change is spread
    over those bill lines; a changed unit is not comparable, so the recorded
    portions stand.
    """
    key = str(meta["resource_key"]) if meta.get("resource_key") else None
    portions = _stored_portions(meta.get(PORTIONS_KEY))
    source_unit = str(meta.get("unit") or "")
    if not portions:
        if key is None:
            return
        for line in bill.lines.values():
            component = line.components.get(key)
            if component is not None:
                portions[line.id] = component.quantity
                source_unit = component.unit[:_UNIT_CHARS]
    if not portions:
        return
    same_unit = unit.strip().lower() == source_unit.strip().lower()
    for pid, portion in scale_portions(portions, quantity if same_unit else None).items():
        target = place(pid)
        if target is not None:
            ledger.add(request, target, key, portion)


def record_package(
    ledger: Ledger,
    bill: Bill,
    request: RequestRef,
    positions: Iterable[Any],
    metadata: Any,
    place: Place = _same,
) -> None:
    """Add a tender package to the ledger: its lines, minus the resources left out.

    The quantity is today's quantity of the bill the package was made from:
    bidders are shown that one, not the copy in ``line_item_template``.
    """
    from app.modules.rfq_bidding.resource_usage import _key_of

    scope = read_scope(metadata)
    for position in positions:
        line = bill.lines.get(str(position.id))
        target = place(str(position.id))
        if line is None or not line.requestable or target is None:
            continue
        kept = {_key_of(c) for c in line_components(position, scope) if c.included}
        if not line.components or kept >= set(line.components):
            ledger.add(request, target, None, line.quantity)
            continue
        for key in line.components:
            if key in kept:
                ledger.add(request, target, key, line.components[key].quantity)


def _picks(draft: DraftRequest) -> tuple[set[str], dict[str, set[str]]]:
    """The whole lines of a draft, and the resources it takes line by line."""
    whole: set[str] = set()
    picked: dict[str, set[str]] = {}
    for line in draft.lines:
        for portion in line.portions:
            pid = str(portion.position_id)
            if line.resource_key is None:
                whole.add(pid)
            else:
                picked.setdefault(pid, set()).add(line.resource_key)
    return whole, picked


def _holds(ledger: Ledger, package_id: str, position_id: str, key: str | None, line: BillNode) -> bool:
    """Whether a tender package already covers this line, or this resource of it."""

    def asks(asked: Any) -> bool:
        return asked is not None and any(r.id == package_id for r in asked.amounts)

    if asks(ledger.whole.get(position_id)):
        return True
    keys = [key] if key is not None else list(line.components)
    return bool(keys) and all(asks(ledger.parts.get((position_id, k))) for k in keys)


class RequestWorkspaceService:
    """Reads the bill with its requests, and creates the drafts of the workspace."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _lineage(self, boq_id: uuid.UUID) -> list[uuid.UUID]:
        """The bill and every formal revision before and after it."""
        from app.modules.boq.revisions import RevisionService

        family = await RevisionService(self.session).lineage_bill_ids(boq_id)
        return [boq_id, *(other for other in family if other != boq_id)]

    async def _placement(self, boq_id: uuid.UUID, bill: Bill) -> Place:
        """Where a line of any revision stands in this bill."""
        from app.modules.boq.revisions import RevisionService

        lineage = await RevisionService(self.session).lineage_lines(boq_id)
        if lineage is None:
            return _same
        keys = {str(pid): key for pid, key in lineage.keys.items()}
        here = {keys.get(line_id, line_id): line_id for line_id in bill.lines}

        def place(position_id: str) -> str | None:
            # A source line that was deleted since is still the key its copies carry.
            return position_id if position_id in bill.lines else here.get(keys.get(position_id, position_id))

        return place

    async def _load(self, boq_id: uuid.UUID) -> tuple[Bill, Ledger, list[RequestRef]]:
        """The bill, and what the requests of all its revisions ask for of it."""
        from app.modules.boq.repository import PositionRepository
        from app.modules.tendering.models import TenderPackage
        from app.modules.tendering.scope_edit import with_pending_additions
        from app.modules.tendering.service import requested_positions

        family = await self._lineage(boq_id)
        repository = PositionRepository(self.session)
        positions = await repository.list_all_for_boq(boq_id)
        bill = build_bill(positions)
        place = await self._placement(boq_id, bill) if len(family) > 1 else _same
        sources: dict[str, tuple[list[Any], Bill]] = {str(boq_id): (positions, bill)}

        async def source(source_id: str) -> tuple[list[Any], Bill]:
            if source_id not in sources:
                rows = await repository.list_all_for_boq(uuid.UUID(source_id))
                sources[source_id] = (rows, build_bill(rows))
            return sources[source_id]

        ledger = Ledger()
        requests: list[RequestRef] = []
        source_id = RFQLine.metadata_["boq_id"].as_string()
        rows = await self.session.execute(
            select(RFQLine.metadata_, RFQLine.unit, RFQLine.quantity, RFQ.id, RFQ.rfq_number, RFQ.title, RFQ.status)
            .join(RFQ, RFQ.id == RFQLine.rfq_id)
            .where(source_id.in_([str(member) for member in family]), RFQ.status != "cancelled")
            .order_by(RFQ.created_at, RFQ.id, RFQLine.line_no)
        )
        for meta, unit, quantity, rfq_id, number, title, state in rows.all():
            request = RequestRef("rfq", str(rfq_id), f"{number} {title}", state)
            if not requests or requests[-1] != request:
                requests.append(request)
            _, made_from = await source(str(meta["boq_id"]))
            record_rfq_line(ledger, made_from, request, dict(meta), unit or "", quantity, place)

        packages = await self.session.execute(
            select(TenderPackage).where(TenderPackage.boq_id.in_(family)).order_by(TenderPackage.created_at)
        )
        for package in packages.scalars().all():
            meta = dict(package.metadata_ or {})
            if meta.get("cancelled_at"):
                continue
            request = RequestRef("tender_package", str(package.id), package.name, package.status)
            requests.append(request)
            rows_of, made_from = await source(str(package.boq_id))
            meta = with_pending_additions(rows_of, meta, package.status)
            record_package(ledger, made_from, request, requested_positions(rows_of, meta), meta, place)
        return bill, ledger, requests

    async def load_ledger(self, boq_id: uuid.UUID) -> tuple[Bill, Ledger]:
        """The bill and every quantity requested of it, whichever revision it was requested from."""
        bill, ledger, _ = await self._load(boq_id)
        return bill, ledger

    async def _lock(self, boq_id: uuid.UUID) -> None:
        """Lock every revision of the bill, always in the same order."""
        from app.modules.boq.models import BOQ

        family = await self._lineage(boq_id)
        await self.session.execute(select(BOQ.id).where(BOQ.id.in_(family)).order_by(BOQ.id).with_for_update())

    async def _boq(self, boq_id: uuid.UUID) -> tuple[str, uuid.UUID]:
        from app.modules.boq.models import BOQ

        row = (await self.session.execute(select(BOQ.name, BOQ.project_id).where(BOQ.id == boq_id))).first()
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BOQ not found")
        return row[0], row[1]

    async def _currency(self, project_id: uuid.UUID) -> str:
        from app.modules.projects.models import Project

        raw = (
            await self.session.execute(select(Project.currency).where(Project.id == project_id))
        ).scalar_one_or_none()
        return (raw or "").strip().upper()

    async def read(self, boq_id: uuid.UUID) -> WorkspaceResponse:
        """The bill as a tree, what is requested of it and by whom."""
        name, project_id = await self._boq(boq_id)
        bill, ledger, requests = await self._load(boq_id)
        index = {request: i for i, request in enumerate(requests)}

        def by(refs: list[RequestRef]) -> list[int]:
            return sorted({index[ref] for ref in refs})

        nodes: list[WorkspaceNode] = []
        for node in bill.nodes:
            out = WorkspaceNode(
                id=node.id,
                parent_id=node.parent_id,
                ordinal=node.ordinal,
                description=node.description,
                is_line=node.is_line,
            )
            if node.is_line:
                out.unit, out.quantity, out.total = node.unit, node.quantity, node.total
                out.requestable = node.requestable
                whole = ledger.whole.get(node.id)
                if whole is not None:
                    out.requested, out.requested_by = whole.quantity, by(whole.by)
                components: list[WorkspaceComponent] = []
                for c in node.components.values():
                    asked = ledger.parts.get((node.id, c.key))
                    components.append(
                        WorkspaceComponent(
                            key=c.key,
                            name=c.name,
                            code=c.code,
                            category=c.category,
                            unit=c.unit,
                            norm=c.norm,
                            quantity=c.quantity,
                            cost=c.cost,
                            requested=asked.quantity if asked else None,
                            requested_by=by(asked.by) if asked else None,
                        )
                    )
                out.components = components or None
            nodes.append(out)

        summary = coverage(bill, ledger)
        return WorkspaceResponse(
            boq_id=boq_id,
            boq_name=name,
            project_id=project_id,
            currency=await self._currency(project_id),
            requests=[RequestRefResponse.model_validate(r) for r in requests],
            nodes=nodes,
            coverage=CoverageResponse.model_validate(summary),
            validation=await self._validate(boq_id, project_id, summary, excesses(bill, ledger)),
        )

    async def _validate(
        self, boq_id: uuid.UUID, project_id: uuid.UUID, summary: Coverage, over: list[Excess]
    ) -> dict[str, Any]:
        """Run the workspace rules over the figures the page shows."""
        report = await validation_engine.validate(
            data={
                "coverage": CoverageResponse.model_validate(summary).model_dump(mode="json"),
                "excesses": [ExcessResponse.model_validate(e).model_dump(mode="json") for e in over[:_MAX_REPORTED]],
            },
            rule_sets=[RFQ_WORKSPACE_RULE_SET],
            target_type="boq",
            target_id=str(boq_id),
            project_id=str(project_id),
            metadata={"locale": get_locale(), "operation": "read"},
        )
        return RFQService._report_to_dict(report)

    async def save(self, boq_id: uuid.UUID, data: WorkspaceSave, user_id: str | None) -> WorkspaceSaveResponse:
        """Create every draft, or none of them.

        The bill and its revisions are locked for the save, so two buyers saving at the same moment
        see each other's quantities. Quantities beyond the bill are refused with
        409 and a list, unless the buyer accepted them.
        """
        await self._lock(boq_id)
        _, project_id = await self._boq(boq_id)
        targets = await self._lock_targets(boq_id, project_id, data.drafts)
        bill, ledger, _ = await self._load(boq_id)
        self._expand(bill, data.drafts)
        self._check_scope(bill, data.drafts)
        over = self._excess_of_drafts(bill, ledger, data.drafts)
        if over and not data.accept_excess:
            raise _refuse(
                "requested_twice",
                status.HTTP_409_CONFLICT,
                total=len(over),
                items=[ExcessResponse.model_validate(e).model_dump(mode="json") for e in over[:_MAX_REPORTED]],
            )

        project_currency = await self._currency(project_id)
        if any(
            d.kind == "rfq" and d.target_id is None and not (d.currency_code or project_currency) for d in data.drafts
        ):
            raise _refuse("currency_missing")
        cost_lines = await self._cost_lines(project_id, bill, data.drafts)

        created: dict[str, CreatedRequest] = {}
        async with self.session.begin_nested():
            boq_data = None
            for draft in data.drafts:
                note = self._excess_note(draft, over, user_id)
                if draft.target_id is not None:
                    created[draft.client_id] = await self._extend(
                        boq_id, draft, targets[draft.target_id], bill, cost_lines, note, user_id
                    )
                    continue
                if draft.kind == "tender_package" and boq_data is None:
                    from app.modules.boq.service import BOQService

                    boq_data = await BOQService(self.session).get_boq_with_positions(boq_id)
                try:
                    if draft.kind == "rfq":
                        currency = draft.currency_code or project_currency
                        record_id = await self._create_rfq(
                            boq_id, project_id, currency, draft, bill, cost_lines, note, user_id
                        )
                    else:
                        record_id = await self._create_package(boq_id, project_id, draft, bill, boq_data, note, user_id)
                except HTTPException as exc:
                    raise self._name_the_draft(draft, exc) from exc
                created[draft.client_id] = CreatedRequest(
                    client_id=draft.client_id, kind=draft.kind, id=record_id, title=draft.title
                )
        logger.info("Request workspace: %d draft(s) created from BOQ %s", len(created), boq_id)
        return WorkspaceSaveResponse(
            created=[created[d.client_id] for d in data.drafts],
            coverage=CoverageResponse.model_validate(coverage(bill, ledger)),
        )

    @staticmethod
    def _name_the_draft(draft: DraftRequest, exc: HTTPException) -> HTTPException:
        """The refusal of one draft, with the draft it is about: one refusal undoes them all."""
        if not isinstance(exc.detail, str):
            return exc
        return _refuse("draft_refused", exc.status_code, draft=draft.client_id, title=draft.title, message=exc.detail)

    @staticmethod
    def _check_scope(bill: Bill, drafts: list[DraftRequest]) -> None:
        """Refuse a draft over rows the bill no longer holds, naming the drafts to look at."""
        stale: dict[str, int] = {}
        for draft in drafts:
            for line in draft.lines:
                for portion in line.portions:
                    row = bill.lines.get(str(portion.position_id))
                    known = row is not None and row.requestable
                    if not known or (line.resource_key is not None and line.resource_key not in row.components):  # type: ignore[union-attr]
                        stale[draft.client_id] = stale.get(draft.client_id, 0) + 1
        if stale:
            raise _refuse("bill_changed", drafts=stale)

    @staticmethod
    def _excess_of_drafts(bill: Bill, ledger: Ledger, drafts: list[DraftRequest]) -> list[Excess]:
        """Add the drafts to the ledger and list what they make the bill be asked for too often."""
        touched: set[str] = set()
        for draft in drafts:
            target = str(draft.target_id) if draft.target_id is not None else None
            request = RequestRef(draft.kind, draft.client_id, draft.title, "new")
            for line in draft.lines:
                portions = {str(p.position_id): p.quantity for p in line.portions}
                touched.update(portions)
                if draft.kind == "tender_package":
                    # A package always takes the quantity of the bill.
                    for pid in portions:
                        row = bill.lines[pid]
                        if target is not None and _holds(ledger, target, pid, line.resource_key, row):
                            continue
                        full = row.components[line.resource_key].quantity if line.resource_key else row.quantity
                        ledger.add(request, pid, line.resource_key, full)
                    continue
                for pid, quantity in scale_portions(portions, line.quantity).items():
                    ledger.add(request, pid, line.resource_key, quantity)
        ids = {draft.client_id for draft in drafts}
        return [e for e in excesses(bill, ledger, only=touched) if any(r.id in ids for r in e.requests)]

    @staticmethod
    def _excess_note(draft: DraftRequest, over: list[Excess], user_id: str | None) -> dict[str, Any]:
        """The record that a buyer accepted quantities requested twice, kept on the request itself."""
        count = sum(1 for e in over if any(r.id == draft.client_id for r in e.requests))
        if not count:
            return {}
        return {"accepted_excess": {"by": user_id, "at": datetime.now(UTC).isoformat(), "quantities": count}}

    async def _cost_lines(self, project_id: uuid.UUID, bill: Bill, drafts: list[DraftRequest]) -> set[uuid.UUID]:
        """The cost lines of the requested bill lines that exist in this project."""
        from app.modules.costmodel.models import CostLine

        wanted = {
            row.cost_line_id
            for draft in drafts
            if draft.kind == "rfq"
            for line in draft.lines
            for portion in line.portions
            if (row := bill.lines[str(portion.position_id)]).cost_line_id is not None
        }
        if not wanted:
            return set()
        rows = await self.session.execute(select(CostLine.id).where(CostLine.project_id == project_id))
        return wanted & set(rows.scalars().all())

    async def _create_rfq(
        self,
        boq_id: uuid.UUID,
        project_id: uuid.UUID,
        currency: str,
        draft: DraftRequest,
        bill: Bill,
        cost_lines: set[uuid.UUID],
        note: dict[str, Any],
        user_id: str | None,
    ) -> uuid.UUID:
        rfq = await RFQService(self.session).create_rfq(
            RFQCreate(
                project_id=project_id,
                title=draft.title,
                submission_deadline=draft.deadline,
                currency_code=currency,
                issued_to_contacts=draft.contact_ids,
            ),
            user_id=user_id,
        )
        self._append_lines(rfq, boq_id, draft, bill, cost_lines, 1)
        if note:
            rfq.metadata_ = merge_metadata(rfq.metadata_, note)
        await self.session.flush()
        return rfq.id

    @staticmethod
    def _append_lines(
        rfq: RFQ, boq_id: uuid.UUID, draft: DraftRequest, bill: Bill, cost_lines: set[uuid.UUID], first: int
    ) -> None:
        """Write the lines of a draft to an RFQ, numbered from ``first``."""
        for number, line in enumerate(draft.lines, start=first):
            portions = {str(p.position_id): p.quantity for p in line.portions}
            rows = [bill.lines[pid] for pid in portions]
            if line.resource_key is None:
                code, text, unit = rows[0].ordinal, rows[0].description or rows[0].ordinal, rows[0].unit
            else:
                component = rows[0].components[line.resource_key]
                code, text, unit = component.code, component.name, component.unit
            quantity = line.quantity if line.quantity is not None else sum(portions.values(), Decimal("0"))
            meta: dict[str, Any] = {
                "source": LINE_SOURCE,
                "boq_id": str(boq_id),
                "unit": unit[:_UNIT_CHARS],
                "position_ids": list(portions)[:MAX_TRACKED_POSITIONS],
                PORTIONS_KEY: {pid: _plain(q) for pid, q in portions.items()},
            }
            if line.resource_key is not None:
                meta["resource_key"] = line.resource_key
                meta["category"] = rows[0].components[line.resource_key].category
            # The money goes on the cost line of the bill lines, when they agree on one.
            accounts = {row.cost_line_id for row in rows}
            account = accounts.pop() if len(accounts) == 1 else None
            rfq.lines.append(
                RFQLine(
                    line_no=number,
                    code=(code or "")[:50] or None,
                    description=text or "-",
                    unit=unit[:_UNIT_CHARS],
                    quantity=quantity.quantize(LINE_QUANTUM),
                    is_optional=False,
                    cost_line_id=account if account in cost_lines else None,
                    metadata_=meta,
                )
            )

    async def _lock_targets(
        self, boq_id: uuid.UUID, project_id: uuid.UUID, drafts: list[DraftRequest]
    ) -> dict[uuid.UUID, RFQ | TenderPackage]:
        """The existing requests the drafts add to, locked and checked.

        404 for one of another project, 409 for one that takes no more lines.
        """
        from sqlalchemy.orm import selectinload

        from app.modules.tendering.scope_edit import EDITABLE_STATES, ScopeEditor, refuse

        out: dict[uuid.UUID, Any] = {}
        for draft in sorted((d for d in drafts if d.target_id is not None), key=lambda d: str(d.target_id)):
            assert draft.target_id is not None
            if draft.kind == "rfq":
                row = (
                    await self.session.execute(
                        select(RFQ)
                        .where(RFQ.id == draft.target_id)
                        .options(selectinload(RFQ.lines))
                        .with_for_update(of=RFQ)
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one_or_none()
                if row is None or row.project_id != project_id:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=tender_message("errors.rfq_not_found", locale=get_locale()),
                    )
                if row.status != "draft":
                    raise refuse("tender_scope.rfq_published", name=f"{row.rfq_number} {row.title}")
                if len(row.lines) + len(draft.lines) > MAX_LINES_PER_RFQ:
                    raise refuse("tender_scope.too_many", count=MAX_LINES_PER_RFQ)
            else:
                row = await ScopeEditor(self.session).lock(draft.target_id)
                if row.project_id != project_id:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=tender_message("errors.package_not_found", locale=get_locale()),
                    )
                if row.status not in EDITABLE_STATES or (row.metadata_ or {}).get("cancelled_at"):
                    raise refuse("tender_scope.closed", name=row.name)
                if row.boq_id != boq_id:
                    raise refuse("tender_scope.other_bill", name=row.name)
            out[draft.target_id] = row
        return out

    @staticmethod
    def _expand(bill: Bill, drafts: list[DraftRequest]) -> None:
        """Write out the lines that ask for all the bill holds of a resource."""
        for draft in drafts:
            for line in draft.lines:
                if line.portions or line.resource_key is None:
                    continue
                line.portions = [
                    DraftPortion(position_id=uuid.UUID(row.id), quantity=row.components[line.resource_key].quantity)
                    for row in bill.lines.values()
                    if row.requestable and line.resource_key in row.components
                ]
                if not line.portions:
                    raise _refuse("bill_changed", drafts={draft.client_id: 1})

    async def _extend(
        self,
        boq_id: uuid.UUID,
        draft: DraftRequest,
        target: Any,
        bill: Bill,
        cost_lines: set[uuid.UUID],
        note: dict[str, Any],
        user_id: str | None,
    ) -> CreatedRequest:
        """Add the lines of a draft to an existing request."""
        from app.modules.tendering.scope_edit import ScopeEditor

        if draft.kind == "rfq":
            first = max((line.line_no for line in target.lines), default=0) + 1
            self._append_lines(target, boq_id, draft, bill, cost_lines, first)
            if note:
                target.metadata_ = merge_metadata(target.metadata_, note)
            await self.session.flush()
            title = f"{target.rfq_number} {target.title}"
            return CreatedRequest(client_id=draft.client_id, kind="rfq", id=target.id, title=title, added=True)

        whole, picked = _picks(draft)
        add: dict[str, frozenset[str] | None] = dict.fromkeys(whole)
        if picked:
            from app.modules.boq.repository import PositionRepository
            from app.modules.rfq_bidding.resource_usage import _key_of

            for position in await PositionRepository(self.session).list_all_for_boq(boq_id):
                pid = str(position.id)
                if pid in picked and pid not in whole:
                    rows = line_components(position, None)
                    add[pid] = frozenset(c.key for c in rows if _key_of(c) in picked[pid])
        done = await ScopeEditor(self.session).change(target.id, add, {}, note=note, user_id=user_id)
        return CreatedRequest(
            client_id=draft.client_id,
            kind="tender_package",
            id=target.id,
            title=target.name,
            added=True,
            addendum_no=done.revision_no,
        )

    async def targets(self, boq_id: uuid.UUID, *, offset: int = 0, limit: int = 50) -> tuple[list[RequestTarget], int]:
        """One page of the requests that can still take lines of the bill, and how many there are."""
        from app.modules.tendering.models import TenderPackage
        from app.modules.tendering.scope_edit import EDITABLE_STATES, ISSUED_STATES

        _, project_id = await self._boq(boq_id)
        rfqs = await self.session.execute(
            select(RFQ.id, RFQ.rfq_number, RFQ.title, RFQ.status)
            .where(RFQ.project_id == project_id, RFQ.status == "draft")
            .order_by(RFQ.created_at.desc(), RFQ.id)
        )
        out = [
            RequestTarget(kind="rfq", id=r.id, title=f"{r.rfq_number} {r.title}", status=r.status, via_addendum=False)
            for r in rfqs
        ]
        packages = await self.session.execute(
            select(TenderPackage.id, TenderPackage.name, TenderPackage.status, TenderPackage.metadata_)
            .where(TenderPackage.boq_id == boq_id, TenderPackage.status.in_(EDITABLE_STATES))
            .order_by(TenderPackage.created_at.desc(), TenderPackage.id)
        )
        out += [
            RequestTarget(
                kind="tender_package", id=p.id, title=p.name, status=p.status, via_addendum=p.status in ISSUED_STATES
            )
            for p in packages
            if not (p.metadata_ or {}).get("cancelled_at")
        ]
        return out[offset : offset + limit], len(out)

    async def budget(self, boq_id: uuid.UUID) -> BudgetSplitResponse:
        """The budget of the bill by contract, what is still open and what is assigned more than once."""
        from app.core.currency_registry import money_quantum
        from app.modules.boq.repository import PositionRepository
        from app.modules.boq.service import (
            BOQService,
            _is_section,
            _leaf_total_base_with_resources,
            resource_fx_factor,
        )

        _, project_id = await self._boq(boq_id)
        bill, ledger, requests = await self._load(boq_id)
        positions = await PositionRepository(self.session).list_all_for_boq(boq_id)
        boqs = BOQService(self.session)
        base, rates = await boqs._resolve_project_fx(boq_id)
        base = (base or "").strip().upper()
        totals = (await boqs.compute_boq_totals([boq_id], positions_by_boq={boq_id: positions}))[boq_id]

        def factor(code: str) -> Decimal | None:
            return resource_fx_factor(code, base, rates)

        values = {str(p.id): _leaf_total_base_with_resources(p, rates, base) for p in positions if not _is_section(p)}
        split = split_budget(bill, ledger, positions, values, factor)
        step = money_quantum(base) if base else Decimal("0.01")
        order = {request: number for number, request in enumerate(requests)}
        contracts = sorted(split.contracts, key=lambda c: order.get(c.request, len(order)))
        direct = split.direct_cost.quantize(step, ROUND_HALF_UP)
        *amounts, overlap, unassigned, rest = round_to_total(
            [*(c.amount for c in contracts), -split.overlap, split.unassigned, split.not_requestable], direct, step
        )

        def shares(rows: list[LineShare]) -> list[BudgetLineShare]:
            largest = sorted(rows, key=lambda r: -abs(r.amount))[:_MAX_REPORTED]
            return [
                BudgetLineShare(
                    position_id=r.position_id,
                    ordinal=r.ordinal,
                    name=r.name,
                    amount=r.amount.quantize(step, ROUND_HALF_UP),
                    requests=[RequestRefResponse.model_validate(x) for x in r.requests],
                )
                for r in largest
            ]

        out = BudgetSplitResponse(
            boq_id=boq_id,
            project_id=project_id,
            currency=base,
            contracts=[
                BudgetContract(
                    request=RequestRefResponse.model_validate(c.request),
                    nature=c.nature,
                    lines=len(c.lines),
                    amount=amount,
                    shared=c.shared.quantize(step, ROUND_HALF_UP),
                )
                for c, amount in zip(contracts, amounts, strict=True)
            ],
            assigned=sum(amounts, Decimal("0")),
            overlap=-overlap,
            unassigned=unassigned,
            not_requestable=rest,
            direct_cost=Decimal(str(totals["direct_cost"])).quantize(step),
            markups_total=Decimal(str(totals["markups_total"])).quantize(step),
            grand_total=Decimal(str(totals["grand_total"])).quantize(step),
            incomplete=bool(totals["has_unresolved_escalation"]),
            unconverted=[
                UnconvertedAmount(currency=code, amount=amount.quantize(money_quantum(code)), lines=lines)
                for code, (amount, lines) in sorted(unconverted_amounts(positions, base, factor).items())
            ],
            overlaps=shares(split.overlaps),
            overlap_count=len(split.overlaps),
            open_lines=shares(split.open_lines),
            open_count=len(split.open_lines),
            validation={},
        )
        report = await validation_engine.validate(
            data=out.model_dump(mode="json", exclude={"validation"}),
            rule_sets=[RFQ_BUDGET_RULE_SET],
            target_type="boq",
            target_id=str(boq_id),
            project_id=str(project_id),
            metadata={"locale": get_locale(), "operation": "read"},
        )
        out.validation = RFQService._report_to_dict(report)
        return out

    async def _create_package(
        self,
        boq_id: uuid.UUID,
        project_id: uuid.UUID,
        draft: DraftRequest,
        bill: Bill,
        boq_data: Any,
        note: dict[str, Any],
        user_id: str | None,
    ) -> uuid.UUID:
        from app.modules.rfq_bidding.resource_usage import _key_of
        from app.modules.tendering.schemas import CreatePackageFromBOQData
        from app.modules.tendering.service import TenderingService

        whole, picked = _picks(draft)
        excluded: dict[str, list[str]] = {}
        kinds: set[str] = set(SCOPE_KINDS) if whole else set()
        for position in boq_data.positions:
            pid = str(position.id)
            if pid in whole or pid not in picked:
                continue
            for component in line_components(position, None):
                if _key_of(component) in picked[pid]:
                    kinds.add(component.kind)
                else:
                    excluded.setdefault(pid, []).append(component.key)
        scope = scope_to_metadata(kinds, excluded)
        package = await TenderingService(self.session).create_package_from_boq(
            CreatePackageFromBOQData(
                project_id=project_id,
                boq_id=boq_id,
                position_ids=[uuid.UUID(line_id) for line_id in bill.lines if line_id in whole or line_id in picked],
                package_name=draft.title,
                deadline=draft.deadline,
                metadata={**note, **({SCOPE_KEY: scope} if scope else {})},
            ),
            actor_id=user_id,
            boq_data=boq_data,
        )
        return package.id
