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
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.core.unit_conversion import strict_unit_factor
from app.core.validation.engine import validation_engine
from app.modules.allowances.models import Allowance, AllowanceDrawdown
from app.modules.product_specs.compliance import (
    UNCONFIRMED_STATUSES,
    ApprovalError,
    SpecFigures,
    allowance_entries,
    check_approval,
    compute_exposure,
    convert_rate,
    derived_lines,
    empty_bucket,
    evaluate_compliance,
    missing_evidence,
    needs_client_approval,
    to_decimal,
)
from app.modules.product_specs.models import (
    SPEC_STATUSES,
    ProductSpec,
    ProductSpecCandidate,
    ProductSpecEvent,
    ProductSpecEvidence,
)
from app.modules.product_specs.repository import ProductSpecRepository
from app.modules.product_specs.schemas import (
    ApproveRequest,
    CandidateCreate,
    DerivedComponent,
    DerivedItemsResponse,
    DerivedPosition,
    EvidenceCreate,
    ProductSpecCreate,
    ProductSpecSettings,
    ProductSpecUpdate,
)
from app.modules.product_specs.validators import (
    DEFAULT_CUTOFF_STAGE,
    DEFAULT_VARIANCE_THRESHOLD_PCT,
    PRODUCT_SPECS_RULE_SET,
    neutrality_policy_of,
)
from app.modules.projects.models import Project

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _today() -> date:
    return _now().date()


SETTINGS_KEY = "product_specs"


def _conflict(code: str, message: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail={"code": code, "message": message})


def candidate_missing_evidence(spec: ProductSpec, cand: ProductSpecCandidate) -> list[str]:
    """Mandatory evidence types the candidate lacks or holds expired, as of today."""
    rows = [{"evidence_type": e.evidence_type, "valid_until": e.valid_until} for e in cand.evidence]
    return missing_evidence(spec.required_params, rows, _today())


def exact_unit_factor(from_unit: str | None, to_unit: str | None) -> Decimal | None:
    """Factor turning ``from_unit`` quantities into ``to_unit``, only when it is exact both ways.

    Same spelling is 1. A pair the unit service cannot convert, or converts only
    approximately (m to ft), is ``None``: such quantities are never summed.
    """
    if (from_unit or "").strip().lower() == (to_unit or "").strip().lower():
        return Decimal(1)
    there, back = strict_unit_factor(from_unit, to_unit), strict_unit_factor(to_unit, from_unit)
    if there is None or back is None or there * back != 1:
        return None
    return there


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
            raise HTTPException(status.HTTP_409_CONFLICT, detail=t("product_specs.errors.code_exists", code=data.code))
        currency = (data.currency or "").upper()
        if not currency:
            # A spec made from a BOQ position prices in the project's currency, never a blank one.
            project = await self.session.get(Project, data.project_id)
            currency = ((project.currency if project else "") or "").upper()
        spec = ProductSpec(
            project_id=data.project_id,
            code=data.code,
            name=data.name,
            classification_ref=data.classification_ref,
            spec_type=data.spec_type,
            unit=data.unit,
            required_params=[p.model_dump(mode="json") for p in data.required_params],
            benchmark_unit_rate=data.benchmark_unit_rate,
            currency=currency,
            rate_source=data.rate_source,
            status="placeholder",
            submittal_id=data.submittal_id,
            notes=data.notes,
            created_by=user_id,
            derived_rules=await self._derived_rules(data.derived_rules, data.project_id, user_id),
            candidates=[],
            position_links=[],
        )
        self.session.add(spec)
        await self.session.flush()
        if data.position_ids:
            await self.link_positions(spec, data.position_ids)
        else:
            await self.sync_allowance(spec)
        await self._record_basis(spec)
        return spec

    async def _derived_rules(
        self, rules: list[Any] | None, project_id: uuid.UUID, user_id: str | None
    ) -> list[dict[str, Any]]:
        """Store derived rules; a rule naming an assemblies component inherits its empty fields.

        Only a component the project can see may be named: one of this project's
        assemblies, or one owned by the project owner or the acting user. Anything
        else reads as not found, so another tenant's recipe ids do not leak.
        """
        out: list[dict[str, Any]] = []
        project = await self.session.get(Project, project_id) if rules else None
        owners = {str(o) for o in (getattr(project, "owner_id", None), user_id) if o}
        for rule in rules or []:
            row = rule.model_dump(mode="json")
            if rule.component_id is not None:
                comp = await self.repo.get_component(rule.component_id)
                assembly = await self.repo.get_assembly(comp.assembly_id) if comp is not None else None
                if comp is None or assembly is None or not self._visible_assembly(assembly, project_id, owners):
                    raise _not_found("Assembly component")
                row["description"] = row["description"] or comp.description
                row["unit"] = row["unit"] or comp.unit
                if row.get("factor") is None:
                    row["factor"] = str(comp.factor)
            out.append(row)
        return out

    @staticmethod
    def _visible_assembly(assembly: Any, project_id: uuid.UUID, owners: set[str]) -> bool:
        if assembly.project_id is not None:
            return assembly.project_id == project_id
        return assembly.owner_id is not None and str(assembly.owner_id) in owners

    async def update_spec(self, spec_id: uuid.UUID, data: ProductSpecUpdate, user_id: str | None = None) -> ProductSpec:
        spec = await self.get_spec(spec_id)
        fields = data.model_dump(exclude_unset=True)
        params_changed = "required_params" in fields
        for key, value in fields.items():
            if key == "required_params":
                value = [p.model_dump(mode="json") for p in data.required_params or []]
            elif key == "derived_rules":
                value = await self._derived_rules(data.derived_rules, spec.project_id, user_id)
            elif key == "currency":
                value = (value or "").upper()
            setattr(spec, key, value)
        if params_changed:
            for cand in spec.candidates:
                item = await self.repo.get_catalog_item(cand.catalog_item_id) if cand.catalog_item_id else None
                cand.compliance = evaluate_compliance(spec.required_params, item.spec_json if item else {})
        await self.session.flush()
        if {"benchmark_unit_rate", "currency", "name"} & fields.keys():
            await self.sync_allowance(spec)
        if {"benchmark_unit_rate", "rate_source"} & fields.keys():
            await self._record_basis(spec)
        return spec

    async def delete_spec(self, spec_id: uuid.UUID) -> None:
        spec = await self.get_spec(spec_id)
        if spec.status == "procured":
            raise HTTPException(status.HTTP_409_CONFLICT, detail=t("product_specs.errors.procured_no_delete"))
        await self.session.delete(spec)
        await self.session.flush()

    async def link_positions(self, spec: ProductSpec, position_ids: list[uuid.UUID]) -> ProductSpec:
        found = await self.repo.positions_in_project(spec.project_id, position_ids)
        if len({p.id for p in found}) != len(set(position_ids)):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=t("product_specs.errors.positions_not_in_project"))
        foreign = sorted({p.unit or "" for p in found if exact_unit_factor(p.unit, spec.unit) is None})
        if foreign:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "unit_mismatch",
                    "message": f"Positions measured in {', '.join(foreign) or '-'} cannot price a spec in {spec.unit}.",
                    "units": foreign,
                    "spec_unit": spec.unit,
                },
            )
        await self.repo.add_links(spec, [p.id for p in found])
        await self.session.flush()
        await self.sync_allowance(spec)
        return spec

    async def unlink_position(self, spec: ProductSpec, position_id: uuid.UUID) -> ProductSpec:
        for link in list(spec.position_links):
            if link.boq_position_id == position_id:
                spec.position_links.remove(link)
        await self.session.flush()
        await self.sync_allowance(spec)
        return spec

    async def list_events(self, spec_id: uuid.UUID) -> list[ProductSpecEvent]:
        return await self.repo.list_events(spec_id)

    # ── Candidates ───────────────────────────────────────────────────────────

    async def add_candidate(self, spec_id: uuid.UUID, data: CandidateCreate, user_id: str | None) -> ProductSpec:
        spec = await self.get_spec(spec_id)
        # Ordered specs still take candidates: a substitution is proposed this way.
        if any(c.catalog_item_id == data.catalog_item_id for c in spec.candidates):
            raise HTTPException(status.HTTP_409_CONFLICT, detail=t("product_specs.errors.already_candidate"))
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
                evidence=[],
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
            raise HTTPException(status.HTTP_409_CONFLICT, detail=t("product_specs.errors.reject_approved_candidate"))
        cand.decision, cand.decision_reason, cand.decided_by, cand.decided_at = "rejected", reason, user_id, _now()
        await self.session.flush()
        return spec

    async def add_evidence(
        self, spec_id: uuid.UUID, candidate_id: uuid.UUID, data: EvidenceCreate, user_id: str | None
    ) -> ProductSpec:
        spec = await self.get_spec(spec_id)
        cand = self._candidate(spec, candidate_id)
        if data.attachment_id is not None:
            attachment = await self.repo.get_attachment(data.attachment_id)
            if attachment is None or attachment.catalog_item_id != cand.catalog_item_id:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, detail=t("product_specs.errors.attachment_not_of_item")
                )
        cand.evidence.append(
            ProductSpecEvidence(
                candidate_id=cand.id,
                evidence_type=data.evidence_type.strip().lower(),
                ref=data.ref,
                issuer=data.issuer,
                valid_until=data.valid_until,
                attachment_id=data.attachment_id,
                added_by=user_id,
            )
        )
        await self.session.flush()
        return spec

    async def remove_evidence(self, spec_id: uuid.UUID, candidate_id: uuid.UUID, evidence_id: uuid.UUID) -> ProductSpec:
        spec = await self.get_spec(spec_id)
        cand = self._candidate(spec, candidate_id)
        row = next((e for e in cand.evidence if e.id == evidence_id), None)
        if row is None:
            raise _not_found("Evidence")
        cand.evidence.remove(row)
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
        confirmed = spec.status in ("approved", "procured") and previous is not None
        # Re-approving the accepted candidate is a rate change (new FX or quote), never a silent reset.
        same = confirmed and previous is not None and previous.id == cand.id
        is_change = confirmed
        rate, fx = self._rate_in_spec_currency(spec, cand, data.fx_rate)
        if fx is None and cand.unit_rate is not None and self._foreign(spec, cand):
            suggestion = await self._suggested_fx(cand.currency, spec.currency)
            raise _conflict(
                "fx_rate_required",
                f"The candidate is quoted in {cand.currency}, the spec in {spec.currency}; "
                "approve with an explicit exchange rate."
                + (f" Platform rate today: {suggestion}." if suggestion else ""),
            )
        if same and rate == spec.approved_unit_rate:
            raise _conflict("already_approved", "This candidate is already approved at this rate; nothing changes.")
        gaps = candidate_missing_evidence(spec, cand)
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
                spec_type=spec.spec_type,
                mandatory_param_count=sum(
                    1 for p in spec.required_params or [] if isinstance(p, dict) and p.get("mandatory", True)
                ),
                missing_evidence=gaps,
            )
        except ApprovalError as exc:
            raise _conflict(exc.code, str(exc)) from exc
        settings = await self.get_settings(spec.project_id)

        now = _now()
        payload: dict[str, Any] = {
            "compliance": (cand.compliance or {}).get("overall"),
            "override": bool((data.override_reason or "").strip()),
        }
        if gaps:
            payload["missing_evidence"] = gaps
        if fx is not None:
            payload.update(
                {
                    "fx_rate": str(fx),
                    "fx_from": cand.currency,
                    "fx_to": spec.currency,
                    "quoted_rate": str(cand.unit_rate),
                }
            )
            if data.fx_source:
                payload["fx_source"] = data.fx_source
        old_rate = spec.approved_unit_rate
        qty = (await self._quantities([spec])).get(spec.id, Decimal("0"))
        old_commitment = qty * old_rate if confirmed and old_rate is not None else Decimal("0")
        new_commitment = qty * rate if rate is not None else None
        if is_change and previous is not None:
            payload.update(await self._swap_variance(spec, old_rate, rate))
            if not same:
                previous.decision = "rejected"
                previous.decision_reason = data.change_reason
                previous.decided_by, previous.decided_at = user_id, now
        if new_commitment is not None:
            payload["committed"] = str(new_commitment)
        cand.decision, cand.decided_by, cand.decided_at = "accepted", user_id, now
        cand.decision_reason = data.override_reason or None
        # A swap on an ordered spec stays ordered: the order is amended, not undone.
        if spec.status != "procured":
            spec.status = "approved"
        spec.approved_candidate_id = cand.id
        spec.approved_item_id = cand.catalog_item_id
        spec.approved_unit_rate = rate
        variance_pct = to_decimal(payload.get("variance_pct"))
        threshold = settings.client_approval_threshold_pct
        if needs_client_approval(spec.spec_type, variance_pct if is_change else None, threshold):
            spec.client_approval, spec.client_approval_ref = "required", None
            payload["client_approval"] = "required"
            payload["client_approval_threshold_pct"] = str(threshold)
        spec.approved_by, spec.approved_at = user_id, now
        spec.override_reason = (data.override_reason or "").strip() or None
        self.session.add(
            ProductSpecEvent(
                spec_id=spec.id,
                action="rate_changed" if same else ("supplier_changed" if is_change else "approved"),
                from_item_id=previous.catalog_item_id if is_change and previous else None,
                to_item_id=cand.catalog_item_id,
                unit_rate=rate,
                reason=(data.change_reason if is_change else data.override_reason) or None,
                actor_id=user_id,
                payload=payload,
            )
        )
        await self.session.flush()
        label = "rate change" if same else ("supplier change" if is_change else "approved")
        await self._commit_allowance(spec, old_commitment, new_commitment, f"{spec.code}: {label}", user_id)
        await self._record_basis(spec)
        return spec

    async def send_for_approval(self, spec_id: uuid.UUID, candidate_id: uuid.UUID, user_id: str) -> ProductSpec:
        """Open a product-data submittal for one candidate and link it, so review runs in submittals."""
        from app.modules.submittals.schemas import SubmittalCreate
        from app.modules.submittals.service import SubmittalService

        spec = await self.get_spec(spec_id)
        cand = self._candidate(spec, candidate_id)
        if spec.submittal_id is not None:
            raise _conflict("submittal_exists", "This spec is already linked to a submittal.")
        if cand.decision == "rejected":
            raise _conflict("candidate_rejected", "A rejected candidate cannot be sent for approval.")
        rate = f"{cand.unit_rate} {cand.currency}/{spec.unit}" if cand.unit_rate is not None else "-"
        submittal = await SubmittalService(self.session).create_submittal(
            SubmittalCreate(
                project_id=spec.project_id,
                title=f"{spec.code} {spec.name}: {cand.item_name or cand.item_sku}"[:500],
                description=f"Product {cand.item_sku}, quoted {rate}; compliance "
                f"{(cand.compliance or {}).get('overall', 'unknown')}.",
                spec_section=spec.classification_ref,
                submittal_type="product_data",
            ),
            user_id,
        )
        spec.submittal_id = submittal.id
        self.session.add(
            ProductSpecEvent(
                spec_id=spec.id,
                action="sent_for_approval",
                to_item_id=cand.catalog_item_id,
                unit_rate=cand.unit_rate,
                actor_id=user_id,
                payload={"submittal_id": str(submittal.id), "candidate_id": str(cand.id)},
            )
        )
        await self.session.flush()
        return spec

    async def client_approve(self, spec_id: uuid.UUID, reference: str, user_id: str) -> ProductSpec:
        """Record the client's sign-off on a named product or a swap over the threshold."""
        spec = await self.get_spec(spec_id)
        if spec.client_approval != "required":
            raise _conflict("client_approval_not_required", "This spec is not waiting for client approval.")
        spec.client_approval, spec.client_approval_ref = "approved", reference
        self.session.add(
            ProductSpecEvent(
                spec_id=spec.id,
                action="client_approved",
                to_item_id=spec.approved_item_id,
                unit_rate=spec.approved_unit_rate,
                reason=reference,
                actor_id=user_id,
                payload={},
            )
        )
        await self.session.flush()
        return spec

    @staticmethod
    def _foreign(spec: ProductSpec, cand: ProductSpecCandidate) -> bool:
        a, b = (cand.currency or "").upper(), (spec.currency or "").upper()
        return bool(a and b and a != b)

    def _rate_in_spec_currency(
        self, spec: ProductSpec, cand: ProductSpecCandidate, fx_rate: Decimal | None
    ) -> tuple[Decimal | None, Decimal | None]:
        """The candidate rate the spec carries, and the FX rate applied (``None`` when none was needed)."""
        if not self._foreign(spec, cand) or cand.unit_rate is None:
            return cand.unit_rate, None
        if fx_rate is None:
            return None, None
        return convert_rate(cand.unit_rate, fx_rate), fx_rate

    async def _suggested_fx(self, from_ccy: str, to_ccy: str) -> str | None:
        """The platform FX register's rate, offered as a hint only; never applied on its own."""
        try:
            from app.modules.fx.service import FxService, cross_rate

            rates, _as_of, _source = await FxService(self.session).effective_rates()
            return str(cross_rate(from_ccy, to_ccy, rates))
        except Exception:  # noqa: BLE001 - a hint must never break the refusal it decorates
            logger.debug("No platform FX rate for %s->%s", from_ccy, to_ccy, exc_info=True)
            return None

    # ── Settings, allowance and basis ────────────────────────────────────────

    async def get_settings(self, project_id: uuid.UUID) -> ProductSpecSettings:
        project = await self.session.get(Project, project_id)
        raw = ((project.metadata_ or {}) if project else {}).get(SETTINGS_KEY) or {}
        try:
            return ProductSpecSettings.model_validate(raw)
        except ValueError:
            return ProductSpecSettings()

    async def save_settings(self, project_id: uuid.UUID, data: ProductSpecSettings) -> ProductSpecSettings:
        project = await self.session.get(Project, project_id)
        if project is None:
            raise _not_found("Project")
        project.metadata_ = {**(project.metadata_ or {}), SETTINGS_KEY: data.model_dump(mode="json")}
        await self.session.flush()
        return data

    async def sync_allowance(self, spec: ProductSpec) -> None:
        """Carry an unconfirmed spec's benchmark cost (qty x benchmark) in its allowance row."""
        if spec.status not in UNCONFIRMED_STATUSES or spec.benchmark_unit_rate is None:
            return
        if (
            len(spec.currency or "") != 3
            or not (await self.get_settings(spec.project_id)).price_unconfirmed_at_benchmark
        ):
            return
        qty = (await self._quantities([spec])).get(spec.id, Decimal("0"))
        held = qty * spec.benchmark_unit_rate
        allowance = await self.session.get(Allowance, spec.allowance_id) if spec.allowance_id else None
        if allowance is None:
            allowance = Allowance(
                project_id=spec.project_id,
                allowance_type="provisional_sum",
                currency=spec.currency,
                created_by=spec.created_by,
                drawdowns=[],
            )
            self.session.add(allowance)
        allowance.label = f"{spec.code} {spec.name}"[:255]
        allowance.held_amount = held
        allowance.notes = f"Product spec {spec.code}: unconfirmed, qty {qty} x benchmark {spec.benchmark_unit_rate}"
        await self.session.flush()
        spec.allowance_id = allowance.id
        await self.session.flush()

    async def _commit_allowance(
        self, spec: ProductSpec, old: Decimal | None, new: Decimal | None, note: str, user_id: str | None
    ) -> None:
        """Move what the spec's allowance has drawn from the old commitment to the new one, once."""
        entries = allowance_entries(old, new)
        if not spec.allowance_id or not entries:
            return
        allowance = await self.session.get(Allowance, spec.allowance_id)
        if allowance is None:
            return
        for kind, amount in entries:
            allowance.drawdowns.append(
                AllowanceDrawdown(allowance_id=allowance.id, amount=amount, kind=kind, note=note, created_by=user_id)
            )
        await self.session.flush()

    async def _record_basis(self, spec: ProductSpec) -> None:
        """Note the rate basis of the spec in the project's estimate basis, if the project has one."""
        basis = await self.repo.latest_estimate_basis(spec.project_id)
        if basis is None:
            return
        confirmed = spec.status in ("approved", "procured")
        entry = {
            "basis": "contracted" if spec.status == "procured" else ("quoted" if confirmed else "benchmark"),
            "unit_rate": str(spec.approved_unit_rate if confirmed else spec.benchmark_unit_rate),
            "currency": spec.currency,
            "rate_source": spec.rate_source,
            "date": _today().isoformat(),
        }
        provenance = dict(basis.provenance or {})
        provenance[SETTINGS_KEY] = {**(provenance.get(SETTINGS_KEY) or {}), spec.code: entry}
        basis.provenance = provenance
        await self.session.flush()

    async def derived(self, spec_id: uuid.UUID) -> dict[str, Any]:
        spec = await self.get_spec(spec_id)
        qty = (await self._quantities([spec])).get(spec.id, Decimal("0"))
        return {"spec_id": spec.id, "parent_quantity": str(qty), "lines": derived_lines(spec.derived_rules, qty)}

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
            raise HTTPException(status.HTTP_409_CONFLICT, detail=t("product_specs.errors.procure_needs_approval"))
        if spec.client_approval == "required":
            raise _conflict("client_approval_pending", "Record the client's approval before ordering this product.")
        spec.status = "procured"
        await self._record_basis(spec)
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
                factor = exact_unit_factor(pos.unit, spec.unit) if pos else None
                if factor is None:
                    continue  # another unit is never added in
                total += ((to_decimal(pos.quantity) if pos else None) or Decimal("0")) * factor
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
                bucket = buckets.setdefault((spec.currency or "").upper(), empty_bucket())
                bucket["swap_variance"] = bucket.get("swap_variance", Decimal("0")) + variance
        for allowance in await self.repo.allowances_by_ids([s.allowance_id for s in specs if s.allowance_id]):
            bucket = buckets.setdefault((allowance.currency or "").upper(), empty_bucket())
            bucket["allowance_held"] = bucket.get("allowance_held", Decimal("0")) + (allowance.held_amount or 0)
            drawn = sum((d.signed_amount for d in allowance.drawdowns), Decimal("0"))
            bucket["allowance_drawn"] = bucket.get("allowance_drawn", Decimal("0")) + drawn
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
                "variance": (e.payload or {}).get("variance"),
                "reason": e.reason,
            }
            for e in await self.repo.swap_events([s.id for s in specs])
        ]
        allowances = {
            a.id: a for a in await self.repo.allowances_by_ids([s.allowance_id for s in specs if s.allowance_id])
        }
        rows = []
        for s in specs:
            approved = next((c for c in s.candidates if c.id == s.approved_candidate_id), None)
            allowance = allowances.get(s.allowance_id) if s.allowance_id else None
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
                    "benchmark_unit_rate": str(s.benchmark_unit_rate) if s.benchmark_unit_rate is not None else None,
                    "allowance_id": str(s.allowance_id) if s.allowance_id else None,
                    "allowance_held": str(allowance.held_amount) if allowance is not None else None,
                    "allowance_committed": (
                        str(sum((d.signed_amount for d in allowance.drawdowns), Decimal("0")))
                        if allowance is not None
                        else None
                    ),
                    "client_approval": s.client_approval,
                    "missing_evidence": candidate_missing_evidence(s, approved) if approved else [],
                    "derived_rules": list(s.derived_rules or []),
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
        settings = await self.get_settings(project_id)
        payload = await self.validation_payload(
            project_id, cutoff_stage or settings.cutoff_stage, settings.client_approval_threshold_pct
        )
        payload["public_procurement"] = settings.public_procurement
        payload["neutrality_policy"] = await self._project_neutrality_policy(project_id)
        payload["price_unconfirmed_at_benchmark"] = settings.price_unconfirmed_at_benchmark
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
                    # A pack rule names i18n keys; the client renders them in the user's language.
                    "message_key": (r.details or {}).get("message_key"),
                    "suggestion_key": (r.details or {}).get("suggestion_key"),
                    "params": (r.details or {}).get("params") or {},
                    "element_ref": r.element_ref,
                }
                for r in report.results
            ],
        }

    async def _project_neutrality_policy(self, project_id: uuid.UUID) -> dict[str, Any] | None:
        """The neutrality rule of the pack that speaks for this project's market, if any.

        The project's country picks the pack; the install-wide pack counts only when
        it serves that same country, or when the project names no country at all.
        """
        from app.core.demo_projects import PACK_DEMO_PROJECT
        from app.core.partner_pack.discovery import discover_packs, get_active_pack
        from app.core.partner_pack.project_pack import (
            pick_project_pack,
            project_country,
            project_preferred_slugs,
        )

        project = await self.session.get(Project, project_id)
        if project is None:
            return None
        try:
            active = get_active_pack()
            packs = discover_packs()
        except Exception:  # noqa: BLE001 - no pack means no national rule
            logger.debug("Pack discovery failed for product-spec validation", exc_info=True)
            return None
        flagship: dict[str, list[str]] = {}
        for slug, demo_id in PACK_DEMO_PROJECT.items():
            flagship.setdefault(demo_id, []).append(slug)
        country = project_country(project.country_code, getattr(project, "region", None))
        pack, _source = pick_project_pack(
            packs,
            country=country,
            active=active,
            subdivision=getattr(project, "subdivision_code", None),
            preferred_slugs=project_preferred_slugs(project.metadata_, flagship),
        )
        return neutrality_policy_of(pack, country)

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
