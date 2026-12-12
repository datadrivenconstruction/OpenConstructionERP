# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Product-spec business logic.

The model stays neutral: a spec is priced at its benchmark until a human
approves one catalogue candidate, and nothing here ever writes to a BIM element.
Approval is a human action only; there is no automatic approval path.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.validation.engine import validation_engine
from app.modules.product_specs.compliance import (
    ApprovalError,
    SpecFigures,
    check_approval,
    compute_exposure,
    evaluate_compliance,
    to_decimal,
)
from app.modules.product_specs.models import SPEC_STATUSES, ProductSpec, ProductSpecCandidate, ProductSpecEvent
from app.modules.product_specs.repository import ProductSpecRepository
from app.modules.product_specs.schemas import (
    ApproveRequest,
    CandidateCreate,
    DerivedComponent,
    DerivedItemsResponse,
    DerivedPosition,
    ProductSpecCreate,
    ProductSpecUpdate,
)
from app.modules.product_specs.validators import (
    DEFAULT_CUTOFF_STAGE,
    DEFAULT_VARIANCE_THRESHOLD_PCT,
    PRODUCT_SPECS_RULE_SET,
)
from app.modules.projects.models import Project

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _as_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


class ProductSpecService:
    """Stateless operations over product specs."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ProductSpecRepository(session)

    # ── Specs ────────────────────────────────────────────────────────────────

    async def list_specs(self, project_id: uuid.UUID, status_filter: str | None = None) -> list[ProductSpec]:
        return await self.repo.list_for_project(project_id, status_filter)

    async def get_spec(self, spec_id: uuid.UUID) -> ProductSpec:
        spec = await self.repo.get(spec_id)
        if spec is None:
            raise _not_found("Product spec")
        return spec

    async def create_spec(self, data: ProductSpecCreate, user_id: str | None) -> ProductSpec:
        if await self.repo.get_by_code(data.project_id, data.code):
            raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Spec code '{data.code}' already exists")
        spec = ProductSpec(
            project_id=data.project_id,
            code=data.code,
            name=data.name,
            classification_ref=data.classification_ref,
            spec_type=data.spec_type,
            unit=data.unit,
            required_params=[p.model_dump(mode="json") for p in data.required_params],
            benchmark_unit_rate=data.benchmark_unit_rate,
            currency=(data.currency or "").upper(),
            rate_source=data.rate_source,
            status="placeholder",
            submittal_id=data.submittal_id,
            notes=data.notes,
            created_by=user_id,
            candidates=[],
            position_links=[],
        )
        self.session.add(spec)
        await self.session.flush()
        if data.position_ids:
            await self.link_positions(spec, data.position_ids)
        return spec

    async def update_spec(self, spec_id: uuid.UUID, data: ProductSpecUpdate) -> ProductSpec:
        spec = await self.get_spec(spec_id)
        fields = data.model_dump(exclude_unset=True)
        params_changed = "required_params" in fields
        for key, value in fields.items():
            if key == "required_params":
                value = [p.model_dump(mode="json") for p in data.required_params or []]
            elif key == "currency":
                value = (value or "").upper()
            setattr(spec, key, value)
        if params_changed:
            for cand in spec.candidates:
                item = await self.repo.get_catalog_item(cand.catalog_item_id) if cand.catalog_item_id else None
                cand.compliance = evaluate_compliance(spec.required_params, item.spec_json if item else {})
        await self.session.flush()
        return spec

    async def delete_spec(self, spec_id: uuid.UUID) -> None:
        spec = await self.get_spec(spec_id)
        if spec.status == "procured":
            raise HTTPException(status.HTTP_409_CONFLICT, detail="A procured spec cannot be deleted")
        await self.session.delete(spec)
        await self.session.flush()

    async def link_positions(self, spec: ProductSpec, position_ids: list[uuid.UUID]) -> ProductSpec:
        found = await self.repo.positions_in_project(spec.project_id, position_ids)
        if len({p.id for p in found}) != len(set(position_ids)):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Some positions are not in this project")
        await self.repo.add_links(spec, [p.id for p in found])
        await self.session.flush()
        return spec

    async def unlink_position(self, spec: ProductSpec, position_id: uuid.UUID) -> ProductSpec:
        for link in list(spec.position_links):
            if link.boq_position_id == position_id:
                spec.position_links.remove(link)
        await self.session.flush()
        return spec

    async def list_events(self, spec_id: uuid.UUID) -> list[ProductSpecEvent]:
        return await self.repo.list_events(spec_id)

    # ── Candidates ───────────────────────────────────────────────────────────

    async def add_candidate(self, spec_id: uuid.UUID, data: CandidateCreate, user_id: str | None) -> ProductSpec:
        spec = await self.get_spec(spec_id)
        # Ordered specs still take candidates: a substitution is proposed this way.
        if any(c.catalog_item_id == data.catalog_item_id for c in spec.candidates):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="This item is already a candidate")
        item = await self.repo.get_catalog_item(data.catalog_item_id)
        if item is None:
            raise _not_found("Catalog item")
        unit_rate, currency = data.unit_rate, (data.currency or "").upper()
        if unit_rate is None:
            listed = await self.repo.best_catalog_price(item.id)
            if listed is not None:
                unit_rate, currency = listed[0], currency or (listed[1] or "").upper()
        spec.candidates.append(
            ProductSpecCandidate(
                spec_id=spec.id,
                catalog_item_id=item.id,
                item_sku=item.sku,
                item_name=item.name,
                unit_rate=unit_rate,
                currency=currency or spec.currency,
                compliance=evaluate_compliance(spec.required_params, item.spec_json or {}),
                confidence=data.confidence,
                added_by=user_id,
                decision="pending",
            )
        )
        if spec.status == "placeholder":
            spec.status = "candidates"
        await self.session.flush()
        return spec

    async def reject_candidate(
        self, spec_id: uuid.UUID, candidate_id: uuid.UUID, reason: str, user_id: str | None
    ) -> ProductSpec:
        spec = await self.get_spec(spec_id)
        cand = self._candidate(spec, candidate_id)
        if spec.approved_candidate_id == cand.id:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Approve another candidate before rejecting this one")
        cand.decision, cand.decision_reason, cand.decided_by, cand.decided_at = "rejected", reason, user_id, _now()
        await self.session.flush()
        return spec

    @staticmethod
    def _candidate(spec: ProductSpec, candidate_id: uuid.UUID) -> ProductSpecCandidate:
        for cand in spec.candidates:
            if cand.id == candidate_id:
                return cand
        raise _not_found("Candidate")

    # ── Approval (human action only) ─────────────────────────────────────────

    async def approve(self, spec_id: uuid.UUID, data: ApproveRequest, user_id: str) -> ProductSpec:
        spec = await self.get_spec(spec_id)
        cand = self._candidate(spec, data.candidate_id)
        previous = next((c for c in spec.candidates if c.id == spec.approved_candidate_id), None)
        is_change = spec.status in ("approved", "procured") and previous is not None and previous.id != cand.id
        try:
            check_approval(
                spec_status=spec.status,
                compliance_overall=(cand.compliance or {}).get("overall", "unknown"),
                candidate_decision=cand.decision,
                override_reason=data.override_reason,
                change_reason=data.change_reason,
                is_supplier_change=is_change,
                proposer_id=cand.added_by,
                approver_id=user_id,
            )
        except ApprovalError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, detail={"code": exc.code, "message": str(exc)}) from exc

        now = _now()
        payload: dict[str, Any] = {
            "compliance": (cand.compliance or {}).get("overall"),
            "override": bool((data.override_reason or "").strip()),
        }
        if is_change and previous is not None:
            payload.update(await self._swap_variance(spec, previous.unit_rate, cand.unit_rate))
            previous.decision = "rejected"
            previous.decision_reason = data.change_reason
            previous.decided_by, previous.decided_at = user_id, now
        cand.decision, cand.decided_by, cand.decided_at = "accepted", user_id, now
        cand.decision_reason = data.override_reason or None
        spec.status = "approved"
        spec.approved_candidate_id = cand.id
        spec.approved_item_id = cand.catalog_item_id
        spec.approved_unit_rate = cand.unit_rate
        spec.approved_by, spec.approved_at = user_id, now
        spec.override_reason = (data.override_reason or "").strip() or None
        self.session.add(
            ProductSpecEvent(
                spec_id=spec.id,
                action="supplier_changed" if is_change else "approved",
                from_item_id=previous.catalog_item_id if is_change and previous else None,
                to_item_id=cand.catalog_item_id,
                unit_rate=cand.unit_rate,
                reason=(data.change_reason if is_change else data.override_reason) or None,
                actor_id=user_id,
                payload=payload,
            )
        )
        await self.session.flush()
        return spec

    async def _swap_variance(
        self, spec: ProductSpec, old_rate: Decimal | None, new_rate: Decimal | None
    ) -> dict[str, Any]:
        """Variance a substitution adds: linked quantity x rate difference, and % of the old rate."""
        if old_rate is None or new_rate is None:
            return {"variance": None, "variance_pct": None}
        qty = (await self._quantities([spec])).get(spec.id, Decimal("0"))
        pct = ((new_rate - old_rate) / old_rate * 100).quantize(Decimal("0.01")) if old_rate else None
        return {"variance": str(qty * (new_rate - old_rate)), "variance_pct": str(pct) if pct is not None else None}

    async def mark_procured(self, spec_id: uuid.UUID, user_id: str) -> ProductSpec:
        spec = await self.get_spec(spec_id)
        if spec.status != "approved":
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Only an approved spec can be marked procured")
        spec.status = "procured"
        self.session.add(
            ProductSpecEvent(
                spec_id=spec.id,
                action="procured",
                to_item_id=spec.approved_item_id,
                unit_rate=spec.approved_unit_rate,
                actor_id=user_id,
                payload={},
            )
        )
        await self.session.flush()
        return spec

    # ── Exposure and validation ──────────────────────────────────────────────

    async def _quantities(self, specs: list[ProductSpec]) -> dict[uuid.UUID, Decimal]:
        ids = [link.boq_position_id for s in specs for link in s.position_links]
        positions = {p.id: p for p in await self.repo.positions_by_ids(ids)}
        out: dict[uuid.UUID, Decimal] = {}
        for spec in specs:
            total = Decimal("0")
            for link in spec.position_links:
                pos = positions.get(link.boq_position_id)
                total += (to_decimal(pos.quantity) if pos else None) or Decimal("0")
            out[spec.id] = total
        return out

    async def exposure(self, project_id: uuid.UUID) -> dict[str, Any]:
        specs = await self.repo.list_for_project(project_id)
        quantities = await self._quantities(specs)
        buckets = compute_exposure(
            SpecFigures(
                status=s.status,
                currency=s.currency,
                quantity=quantities.get(s.id, Decimal("0")),
                benchmark_unit_rate=s.benchmark_unit_rate,
                approved_unit_rate=s.approved_unit_rate,
            )
            for s in specs
        )
        counts = dict.fromkeys(SPEC_STATUSES, 0)
        for s in specs:
            counts[s.status] = counts.get(s.status, 0) + 1
        by_id = {s.id: s for s in specs}
        for event in await self.repo.swap_events(list(by_id)):
            variance = to_decimal((event.payload or {}).get("variance"))
            spec = by_id[event.spec_id]
            if variance is not None:
                bucket = buckets.setdefault((spec.currency or "").upper(), {})
                bucket["swap_variance"] = bucket.get("swap_variance", Decimal("0")) + variance
        return {
            "project_id": project_id,
            "status_counts": counts,
            "by_currency": [{"currency": cur, **vals} for cur, vals in sorted(buckets.items())],
        }

    async def validation_payload(
        self,
        project_id: uuid.UUID,
        cutoff_stage: str | None = None,
        variance_threshold_pct: Decimal = DEFAULT_VARIANCE_THRESHOLD_PCT,
    ) -> dict[str, Any]:
        specs = await self.repo.list_for_project(project_id)
        project = await self.session.get(Project, project_id)
        swaps = [
            {
                "id": str(e.id),
                "spec_id": str(e.spec_id),
                "code": next((s.code for s in specs if s.id == e.spec_id), ""),
                "variance_pct": (e.payload or {}).get("variance_pct"),
                "reason": e.reason,
            }
            for e in await self.repo.swap_events([s.id for s in specs])
        ]
        rows = []
        for s in specs:
            approved = next((c for c in s.candidates if c.id == s.approved_candidate_id), None)
            rows.append(
                {
                    "id": str(s.id),
                    "code": s.code,
                    "status": s.status,
                    "spec_type": s.spec_type,
                    "mandatory_param_count": sum(
                        1 for p in s.required_params or [] if isinstance(p, dict) and p.get("mandatory", True)
                    ),
                    "approved_by": s.approved_by,
                    "approved_proposer": approved.added_by if approved else None,
                    "currency": s.currency,
                    "override_reason": s.override_reason,
                    "approved_compliance": (approved.compliance or {}).get("overall") if approved else None,
                    "position_count": len(s.position_links),
                    "candidates": [
                        {"id": str(c.id), "item_sku": c.item_sku, "currency": c.currency} for c in s.candidates
                    ],
                }
            )
        return {
            "specs": rows,
            "swaps": swaps,
            "variance_threshold_pct": variance_threshold_pct,
            "project_phase": getattr(project, "phase", None),
            "placeholder_cutoff_stage": cutoff_stage or DEFAULT_CUTOFF_STAGE,
        }

    async def validate(self, project_id: uuid.UUID, cutoff_stage: str | None = None) -> dict[str, Any]:
        payload = await self.validation_payload(project_id, cutoff_stage)
        report = await validation_engine.validate(
            payload,
            [PRODUCT_SPECS_RULE_SET],
            target_type="product_specs",
            target_id=str(project_id),
            project_id=str(project_id),
        )
        return {
            **report.summary(),
            "results": [
                {
                    "rule_id": r.rule_id,
                    "severity": r.severity.value,
                    "passed": r.passed,
                    "message": r.message,
                    "element_ref": r.element_ref,
                }
                for r in report.results
            ],
        }

    # ── BIM element <-> derived items ────────────────────────────────────────

    async def derived_items(self, element_id: uuid.UUID) -> DerivedItemsResponse:
        positions = await self.repo.positions_for_element(element_id)
        assembly_ids = [a for a in (_as_uuid((p.metadata_ or {}).get("assembly_id")) for p in positions) if a]
        components = await self.repo.components_for_assemblies(assembly_ids)
        specs = await self.repo.specs_for_positions([p.id for p in positions])
        out: list[DerivedPosition] = []
        for pos in positions:
            meta = pos.metadata_ or {}
            assembly_id = _as_uuid(meta.get("assembly_id"))
            lines = [
                DerivedComponent(
                    component_id=c.id,
                    description=c.description,
                    resource_type=c.resource_type,
                    unit=c.unit,
                    quantity=c.quantity,
                    quantity_formula=c.quantity_formula,
                    factor=c.factor,
                )
                for c in components.get(assembly_id, [])
                if assembly_id
            ]
            if not lines:
                # Assembly gone or position priced by hand: fall back to the copied resources.
                lines = [
                    DerivedComponent(
                        description=str(r.get("name") or ""),
                        resource_type=r.get("type"),
                        unit=str(r.get("unit") or ""),
                        quantity=str(r.get("quantity") or "0"),
                    )
                    for r in meta.get("resources") or []
                    if isinstance(r, dict)
                ]
            out.append(
                DerivedPosition(
                    position_id=pos.id,
                    ordinal=pos.ordinal,
                    description=pos.description,
                    unit=pos.unit,
                    quantity=pos.quantity,
                    assembly_id=assembly_id,
                    components=lines,
                    spec_codes=sorted(specs.get(pos.id, [])),
                )
            )
        return DerivedItemsResponse(element_id=element_id, positions=out)

    async def parent_elements_for_positions(self, position_ids: list[uuid.UUID]) -> dict[str, list[Any]]:
        pairs = await self.repo.elements_for_positions(position_ids)
        return {"element_ids": [p[0] for p in pairs], "stable_ids": [p[1] for p in pairs]}

    async def parent_elements_for_component(self, project_id: uuid.UUID, component_id: uuid.UUID) -> dict[str, Any]:
        comp = await self.repo.get_component(component_id)
        if comp is None:
            raise _not_found("Assembly component")
        positions = await self.repo.project_positions_for_assembly(project_id, comp.assembly_id)
        return await self.parent_elements_for_positions([p.id for p in positions])
