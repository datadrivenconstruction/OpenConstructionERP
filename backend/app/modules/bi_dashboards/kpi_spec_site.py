# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Custom-KPI entities for site control and the common data environment.

Same contract as the estimating entities in :mod:`kpi_spec`: a pure-data
catalog entry plus a lazily-importing binder, held to each other by
``check_catalog_binding_parity``. Kept in its own file so site and CDE
entities can grow without touching the estimating catalog.

Every entity here belongs to a project and to no estimate, so none of them
declares ``narrows_to_estimate``. Two reach their project through a join:
an approval instance and a step decision go through their route, and a
route with no project (a tenant-wide preset) has none, so instances on such
routes are outside every project-scoped reading.

``metadata.<key>`` is offered on the site records that carry a free JSON
``metadata`` column, which is where a zone, level or grid line lives until a
first-class column exists for it.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import case, func, literal

from app.core.sql_numeric import numeric_value
from app.modules.bi_dashboards.kpi_spec import (
    KIND_BOOL,
    KIND_NUMERIC,
    KIND_TEXT,
    KIND_UUID,
    BoundEntity,
    BoundField,
    CatalogEntity,
)

#: As-built statuses that count as a finished, usable record.
ASBUILT_READY_STATUSES: tuple[str, ...] = ("verified", "recorded")
#: Statuses that take an as-built record out of the population altogether.
ASBUILT_EXCLUDED_STATUSES: tuple[str, ...] = ("void", "superseded")
#: Open, i.e. still someone's work, for the issue-like registers.
NCR_CLOSED_STATUSES: tuple[str, ...] = ("closed", "resolved", "verified", "cancelled", "void")
PUNCH_CLOSED_STATUSES: tuple[str, ...] = ("closed", "resolved", "completed", "verified")
RFI_CLOSED_STATUSES: tuple[str, ...] = ("closed", "answered", "responded", "void", "cancelled")


def _flag(condition: Any) -> BoundField:
    """1 where the condition holds, else 0 - so ``avg`` is a share and ``sum`` a count."""
    return BoundField(case((condition, 1), else_=0), KIND_NUMERIC, null_safe=True)


def _json_text(column: Any) -> Any:
    return lambda key: BoundField(column[key].as_string(), KIND_TEXT, nullable_source=column[key].as_string())


SITE_CATALOG: dict[str, CatalogEntity] = {
    "asbuilt_record": CatalogEntity(
        name="asbuilt_record",
        source_module="oe_construction_control",
        description=(
            "One as-built survey record. ``ready`` is 1 when the record is verified or "
            "recorded and 0 otherwise, so ``avg`` of it is the readiness share; filter "
            "``status`` not in void/superseded to read the live population. ``zone`` is "
            "the record's ``metadata.zone`` (or ``metadata.level``) when one is set."
        ),
        fields={
            "ready": KIND_NUMERIC,
            "status": KIND_TEXT,
            "discipline": KIND_TEXT,
            "zone": KIND_TEXT,
            "capture_method": KIND_TEXT,
            "accuracy_class": KIND_TEXT,
            "tolerance_result": KIND_TEXT,
            "source_kind": KIND_TEXT,
            "valid_for_legal_record": KIND_BOOL,
            "record_number": KIND_TEXT,
        },
        json_fields={"metadata": KIND_TEXT},
    ),
    "hold_gate": CatalogEntity(
        name="hold_gate",
        source_module="oe_construction_control",
        description=(
            "One hold, witness or review point. ``open`` is 1 while the gate is pending; "
            "with ``blocks_progress`` it reads how much work is waiting on a release."
        ),
        fields={
            "open": KIND_NUMERIC,
            "status": KIND_TEXT,
            "point_type": KIND_TEXT,
            "required_party_role": KIND_TEXT,
            "blocks_progress": KIND_BOOL,
            "package_ref": KIND_TEXT,
            "attached_kind": KIND_TEXT,
            "gate_number": KIND_TEXT,
        },
        json_fields={"metadata": KIND_TEXT},
    ),
    "site_inspection": CatalogEntity(
        name="site_inspection",
        source_module="oe_construction_control",
        description=(
            "One construction-control inspection (material, works, hidden works, "
            "acceptance). ``passed`` is 1 on a pass or conditional pass; filter "
            "``inspection_type`` = hidden_works for hidden-works readiness."
        ),
        fields={
            "passed": KIND_NUMERIC,
            "inspection_type": KIND_TEXT,
            "party_role": KIND_TEXT,
            "intervention_point": KIND_TEXT,
            "status": KIND_TEXT,
            "result": KIND_TEXT,
            "inspection_number": KIND_TEXT,
        },
        json_fields={"metadata": KIND_TEXT},
    ),
    "quality_inspection": CatalogEntity(
        name="quality_inspection",
        source_module="oe_inspections",
        description="One quality inspection from the inspections register, with its type, status and result.",
        fields={
            "inspection_type": KIND_TEXT,
            "status": KIND_TEXT,
            "result": KIND_TEXT,
            "location": KIND_TEXT,
            "inspection_number": KIND_TEXT,
        },
    ),
    "ncr": CatalogEntity(
        name="ncr",
        source_module="oe_ncr",
        description=(
            "One non-conformance report. ``open`` is 1 until the NCR is closed, resolved, "
            "verified, cancelled or void. ``cost_impact`` and ``schedule_impact_days`` are "
            "unset when nobody estimated them."
        ),
        fields={
            "open": KIND_NUMERIC,
            "cost_impact": KIND_NUMERIC,
            "schedule_impact_days": KIND_NUMERIC,
            "status": KIND_TEXT,
            "severity": KIND_TEXT,
            "ncr_type": KIND_TEXT,
            "root_cause_category": KIND_TEXT,
            "package_ref": KIND_TEXT,
            "ncr_number": KIND_TEXT,
        },
        json_fields={"metadata": KIND_TEXT},
    ),
    "punch_item": CatalogEntity(
        name="punch_item",
        source_module="oe_punchlist",
        description="One punch-list item. ``open`` is 1 until it is closed, resolved, completed or verified.",
        fields={
            "open": KIND_NUMERIC,
            "rework_cost": KIND_NUMERIC,
            "status": KIND_TEXT,
            "priority": KIND_TEXT,
            "category": KIND_TEXT,
            "trade": KIND_TEXT,
            "area": KIND_TEXT,
            "rework_cost_currency": KIND_TEXT,
        },
        dimensions={"rework_cost": ("rework_cost_currency",)},
    ),
    "rfi": CatalogEntity(
        name="rfi",
        source_module="oe_rfi",
        description="One request for information. ``open`` is 1 until it is answered, closed or void.",
        fields={
            "open": KIND_NUMERIC,
            "schedule_impact_days": KIND_NUMERIC,
            "status": KIND_TEXT,
            "priority": KIND_TEXT,
            "discipline": KIND_TEXT,
            "request_type": KIND_TEXT,
            "cost_impact": KIND_BOOL,
            "schedule_impact": KIND_BOOL,
            "rfi_number": KIND_TEXT,
        },
    ),
    "transmittal": CatalogEntity(
        name="transmittal",
        source_module="oe_transmittals",
        description="One transmittal: what was sent, why (purpose code) and where it stands.",
        fields={
            "status": KIND_TEXT,
            "purpose_code": KIND_TEXT,
            "is_locked": KIND_BOOL,
            "transmittal_number": KIND_TEXT,
        },
    ),
    "cde_container": CatalogEntity(
        name="cde_container",
        source_module="oe_cde",
        description=(
            "One information container in the CDE with its state (wip, shared, published, "
            "archived), suitability code and naming fields."
        ),
        fields={
            "cde_state": KIND_TEXT,
            "suitability_code": KIND_TEXT,
            "discipline_code": KIND_TEXT,
            "originator_code": KIND_TEXT,
            "spatial_breakdown": KIND_TEXT,
            "functional_breakdown": KIND_TEXT,
            "form_code": KIND_TEXT,
            "classification_code": KIND_TEXT,
            "security_classification": KIND_TEXT,
            "container_code": KIND_TEXT,
        },
    ),
    "cde_revision": CatalogEntity(
        name="cde_revision",
        source_module="oe_cde",
        description=(
            "One revision of a CDE container, with the container's state and discipline. "
            "The period of a revision is when it was created."
        ),
        fields={
            "revision_number": KIND_NUMERIC,
            "status": KIND_TEXT,
            "revision_code": KIND_TEXT,
            "is_preliminary": KIND_BOOL,
            "mime_type": KIND_TEXT,
            "container_code": KIND_TEXT,
            "cde_state": KIND_TEXT,
            "discipline_code": KIND_TEXT,
            "container_id": KIND_UUID,
        },
    ),
    "approval_instance": CatalogEntity(
        name="approval_instance",
        source_module="oe_approval_routes",
        description=(
            "One approval workflow run on a project's own route. ``cycle_days`` is the time "
            "from start to completion and is unset while it is still running."
        ),
        fields={
            "cycle_days": KIND_NUMERIC,
            "current_step_ordinal": KIND_NUMERIC,
            "amount": KIND_NUMERIC,
            "status": KIND_TEXT,
            "target_kind": KIND_TEXT,
            "route_name": KIND_TEXT,
            "amount_currency": KIND_TEXT,
            "route_id": KIND_UUID,
            "current_assignee_user_id": KIND_UUID,
        },
        display_name_for={"route_id": "route_name"},
        dimensions={"amount": ("amount_currency",)},
    ),
    "approval_step": CatalogEntity(
        name="approval_step",
        source_module="oe_approval_routes",
        description=(
            "One decision recorded on an approval step, with the step's role and the "
            "instance it belongs to. ``decided`` is 1 once a decision time is set."
        ),
        fields={
            "decided": KIND_NUMERIC,
            "ordinal": KIND_NUMERIC,
            "decision": KIND_TEXT,
            "approver_role": KIND_TEXT,
            "instance_status": KIND_TEXT,
            "target_kind": KIND_TEXT,
            "route_name": KIND_TEXT,
            "approver_user_id": KIND_UUID,
        },
    ),
}


def _bind_asbuilt_record() -> BoundEntity:
    from app.modules.construction_control.models import AsBuiltRecord as R

    zone = func.coalesce(R.metadata_["zone"].as_string(), R.metadata_["level"].as_string())
    return BoundEntity(
        model=R,
        project_column=R.project_id,
        period_column=R.created_at,
        record_columns={"id": R.id, "ref": R.record_number, "description": R.title},
        fields={
            "ready": _flag(R.status.in_(ASBUILT_READY_STATUSES)),
            "status": BoundField(R.status, KIND_TEXT),
            "discipline": BoundField(R.discipline, KIND_TEXT, nullable_source=R.discipline),
            "zone": BoundField(zone, KIND_TEXT, nullable_source=zone),
            "capture_method": BoundField(R.capture_method, KIND_TEXT),
            "accuracy_class": BoundField(R.accuracy_class, KIND_TEXT),
            "tolerance_result": BoundField(R.tolerance_result, KIND_TEXT, nullable_source=R.tolerance_result),
            "source_kind": BoundField(R.source_kind, KIND_TEXT),
            "valid_for_legal_record": BoundField(R.valid_for_legal_record, KIND_BOOL),
            "record_number": BoundField(R.record_number, KIND_TEXT),
        },
        json_fields={"metadata": _json_text(R.metadata_)},
    )


def _bind_hold_gate() -> BoundEntity:
    from app.modules.construction_control.models import HoldGate as G

    return BoundEntity(
        model=G,
        project_column=G.project_id,
        period_column=G.created_at,
        record_columns={"id": G.id, "ref": G.gate_number, "description": G.title},
        fields={
            "open": _flag(G.status == "pending"),
            "status": BoundField(G.status, KIND_TEXT),
            "point_type": BoundField(G.point_type, KIND_TEXT),
            "required_party_role": BoundField(G.required_party_role, KIND_TEXT),
            "blocks_progress": BoundField(G.blocks_progress, KIND_BOOL),
            "package_ref": BoundField(G.package_ref, KIND_TEXT, nullable_source=G.package_ref),
            "attached_kind": BoundField(G.attached_kind, KIND_TEXT, nullable_source=G.attached_kind),
            "gate_number": BoundField(G.gate_number, KIND_TEXT),
        },
        json_fields={"metadata": _json_text(G.metadata_)},
    )


def _bind_site_inspection() -> BoundEntity:
    from app.modules.construction_control.models import Inspection as I  # noqa: E741

    return BoundEntity(
        model=I,
        project_column=I.project_id,
        period_column=I.created_at,
        record_columns={"id": I.id, "ref": I.inspection_number, "description": I.title},
        fields={
            "passed": _flag(I.result.in_(("pass", "conditional"))),
            "inspection_type": BoundField(I.inspection_type, KIND_TEXT),
            "party_role": BoundField(I.party_role, KIND_TEXT),
            "intervention_point": BoundField(I.intervention_point, KIND_TEXT, nullable_source=I.intervention_point),
            "status": BoundField(I.status, KIND_TEXT),
            "result": BoundField(I.result, KIND_TEXT, nullable_source=I.result),
            "inspection_number": BoundField(I.inspection_number, KIND_TEXT),
        },
        json_fields={"metadata": _json_text(I.metadata_)},
    )


def _bind_quality_inspection() -> BoundEntity:
    from app.modules.inspections.models import QualityInspection as Q

    return BoundEntity(
        model=Q,
        project_column=Q.project_id,
        period_column=Q.created_at,
        record_columns={"id": Q.id, "ref": Q.inspection_number, "description": Q.title},
        fields={
            "inspection_type": BoundField(Q.inspection_type, KIND_TEXT),
            "status": BoundField(Q.status, KIND_TEXT),
            "result": BoundField(Q.result, KIND_TEXT, nullable_source=Q.result),
            "location": BoundField(Q.location, KIND_TEXT, nullable_source=Q.location),
            "inspection_number": BoundField(Q.inspection_number, KIND_TEXT),
        },
    )


def _bind_ncr() -> BoundEntity:
    from app.modules.ncr.models import NCR

    return BoundEntity(
        model=NCR,
        project_column=NCR.project_id,
        period_column=NCR.created_at,
        record_columns={"id": NCR.id, "ref": NCR.ncr_number, "description": NCR.title},
        fields={
            "open": _flag(NCR.status.notin_(NCR_CLOSED_STATUSES)),
            "cost_impact": BoundField(numeric_value(NCR.cost_impact), KIND_NUMERIC, nullable_source=NCR.cost_impact),
            "schedule_impact_days": BoundField(
                NCR.schedule_impact_days, KIND_NUMERIC, nullable_source=NCR.schedule_impact_days
            ),
            "status": BoundField(NCR.status, KIND_TEXT),
            "severity": BoundField(NCR.severity, KIND_TEXT),
            "ncr_type": BoundField(NCR.ncr_type, KIND_TEXT),
            "root_cause_category": BoundField(
                NCR.root_cause_category, KIND_TEXT, nullable_source=NCR.root_cause_category
            ),
            "package_ref": BoundField(NCR.package_ref, KIND_TEXT, nullable_source=NCR.package_ref),
            "ncr_number": BoundField(NCR.ncr_number, KIND_TEXT),
        },
        json_fields={"metadata": _json_text(NCR.metadata_)},
    )


def _bind_punch_item() -> BoundEntity:
    from app.modules.punchlist.models import PunchItem as P

    return BoundEntity(
        model=P,
        project_column=P.project_id,
        period_column=P.created_at,
        record_columns={"id": P.id, "ref": P.title, "description": P.description},
        fields={
            "open": _flag(P.status.notin_(PUNCH_CLOSED_STATUSES)),
            "rework_cost": BoundField(numeric_value(P.rework_cost), KIND_NUMERIC, nullable_source=P.rework_cost),
            "status": BoundField(P.status, KIND_TEXT),
            "priority": BoundField(P.priority, KIND_TEXT),
            "category": BoundField(P.category, KIND_TEXT, nullable_source=P.category),
            "trade": BoundField(P.trade, KIND_TEXT, nullable_source=P.trade),
            "area": BoundField(P.area, KIND_TEXT, nullable_source=P.area),
            "rework_cost_currency": BoundField(P.rework_cost_currency, KIND_TEXT),
        },
    )


def _bind_rfi() -> BoundEntity:
    from app.modules.rfi.models import RFI

    return BoundEntity(
        model=RFI,
        project_column=RFI.project_id,
        period_column=RFI.created_at,
        record_columns={"id": RFI.id, "ref": RFI.rfi_number, "description": RFI.subject},
        fields={
            "open": _flag(RFI.status.notin_(RFI_CLOSED_STATUSES)),
            "schedule_impact_days": BoundField(
                RFI.schedule_impact_days, KIND_NUMERIC, nullable_source=RFI.schedule_impact_days
            ),
            "status": BoundField(RFI.status, KIND_TEXT),
            "priority": BoundField(RFI.priority, KIND_TEXT, nullable_source=RFI.priority),
            "discipline": BoundField(RFI.discipline, KIND_TEXT, nullable_source=RFI.discipline),
            "request_type": BoundField(RFI.request_type, KIND_TEXT),
            "cost_impact": BoundField(RFI.cost_impact, KIND_BOOL),
            "schedule_impact": BoundField(RFI.schedule_impact, KIND_BOOL),
            "rfi_number": BoundField(RFI.rfi_number, KIND_TEXT),
        },
    )


def _bind_transmittal() -> BoundEntity:
    from app.modules.transmittals.models import Transmittal as T

    return BoundEntity(
        model=T,
        project_column=T.project_id,
        period_column=T.created_at,
        record_columns={"id": T.id, "ref": T.transmittal_number, "description": T.subject},
        fields={
            "status": BoundField(T.status, KIND_TEXT),
            "purpose_code": BoundField(T.purpose_code, KIND_TEXT),
            "is_locked": BoundField(T.is_locked, KIND_BOOL),
            "transmittal_number": BoundField(T.transmittal_number, KIND_TEXT),
        },
    )


def _org_wip_filter(viewer: Any) -> list[Any]:
    """Another organisation's WIP never counts; without a viewer (snapshots, alerts) no org WIP counts."""
    from app.modules.cde.organisations import viewer_container_visible

    return [viewer_container_visible(viewer)]


def _bind_cde_container(viewer: Any = None) -> BoundEntity:
    from app.modules.cde.models import DocumentContainer as C

    def text(col: Any) -> BoundField:
        return BoundField(col, KIND_TEXT, nullable_source=col)

    return BoundEntity(
        model=C,
        project_column=C.project_id,
        period_column=C.created_at,
        where=_org_wip_filter(viewer),
        record_columns={"id": C.id, "ref": C.container_code, "description": C.title},
        fields={
            "cde_state": BoundField(C.cde_state, KIND_TEXT),
            "suitability_code": text(C.suitability_code),
            "discipline_code": text(C.discipline_code),
            "originator_code": text(C.originator_code),
            "spatial_breakdown": text(C.spatial_breakdown),
            "functional_breakdown": text(C.functional_breakdown),
            "form_code": text(C.form_code),
            "classification_code": text(C.classification_code),
            "security_classification": text(C.security_classification),
            "container_code": BoundField(C.container_code, KIND_TEXT),
        },
    )


def _bind_cde_revision(viewer: Any = None) -> BoundEntity:
    from app.modules.cde.models import DocumentContainer as C
    from app.modules.cde.models import DocumentRevision as R

    return BoundEntity(
        model=R,
        project_column=C.project_id,
        period_column=R.created_at,
        joins=[(C, R.container_id == C.id)],
        where=_org_wip_filter(viewer),
        record_columns={"id": R.id, "ref": C.container_code, "description": R.file_name},
        fields={
            "revision_number": BoundField(R.revision_number, KIND_NUMERIC),
            "status": BoundField(R.status, KIND_TEXT),
            "revision_code": BoundField(R.revision_code, KIND_TEXT),
            "is_preliminary": BoundField(R.is_preliminary, KIND_BOOL),
            "mime_type": BoundField(R.mime_type, KIND_TEXT, nullable_source=R.mime_type),
            "container_code": BoundField(C.container_code, KIND_TEXT),
            "cde_state": BoundField(C.cde_state, KIND_TEXT),
            "discipline_code": BoundField(C.discipline_code, KIND_TEXT, nullable_source=C.discipline_code),
            "container_id": BoundField(R.container_id, KIND_UUID),
        },
    )


def _bind_approval_instance() -> BoundEntity:
    from app.modules.approval_routes.models import Instance, Route

    cycle = func.extract("epoch", Instance.completed_at - Instance.started_at) / literal(86400.0)
    return BoundEntity(
        model=Instance,
        project_column=Route.project_id,
        period_column=Instance.started_at,
        joins=[(Route, Instance.route_id == Route.id)],
        record_columns={"id": Instance.id, "ref": Route.name, "description": Instance.target_kind},
        fields={
            "cycle_days": BoundField(cycle, KIND_NUMERIC, nullable_source=Instance.completed_at),
            "current_step_ordinal": BoundField(Instance.current_step_ordinal, KIND_NUMERIC),
            "amount": BoundField(Instance.amount, KIND_NUMERIC, nullable_source=Instance.amount),
            "status": BoundField(Instance.status, KIND_TEXT),
            "target_kind": BoundField(Instance.target_kind, KIND_TEXT),
            "route_name": BoundField(Route.name, KIND_TEXT),
            "amount_currency": BoundField(
                Instance.amount_currency, KIND_TEXT, nullable_source=Instance.amount_currency
            ),
            "route_id": BoundField(Instance.route_id, KIND_UUID),
            "current_assignee_user_id": BoundField(
                Instance.current_assignee_user_id, KIND_UUID, nullable_source=Instance.current_assignee_user_id
            ),
        },
    )


def _bind_approval_step() -> BoundEntity:
    from app.modules.approval_routes.models import Instance, Route, Step, StepState

    return BoundEntity(
        model=StepState,
        project_column=Route.project_id,
        period_column=StepState.created_at,
        joins=[
            (Instance, StepState.instance_id == Instance.id),
            (Route, Instance.route_id == Route.id),
            (Step, StepState.step_id == Step.id),
        ],
        record_columns={"id": StepState.id, "ref": Route.name, "description": StepState.decision},
        fields={
            "decided": _flag(StepState.decided_at.is_not(None)),
            "ordinal": BoundField(Step.ordinal, KIND_NUMERIC),
            "decision": BoundField(StepState.decision, KIND_TEXT),
            "approver_role": BoundField(Step.approver_role, KIND_TEXT, nullable_source=Step.approver_role),
            "instance_status": BoundField(Instance.status, KIND_TEXT),
            "target_kind": BoundField(Instance.target_kind, KIND_TEXT),
            "route_name": BoundField(Route.name, KIND_TEXT),
            "approver_user_id": BoundField(
                StepState.approver_user_id, KIND_UUID, nullable_source=StepState.approver_user_id
            ),
        },
    )


#: Entities whose rows depend on who is looking (organisation-owned WIP).
VIEWER_SCOPED = frozenset({"cde_container", "cde_revision"})

SITE_BINDERS = {
    "asbuilt_record": _bind_asbuilt_record,
    "hold_gate": _bind_hold_gate,
    "site_inspection": _bind_site_inspection,
    "quality_inspection": _bind_quality_inspection,
    "ncr": _bind_ncr,
    "punch_item": _bind_punch_item,
    "rfi": _bind_rfi,
    "transmittal": _bind_transmittal,
    "cde_container": _bind_cde_container,
    "cde_revision": _bind_cde_revision,
    "approval_instance": _bind_approval_instance,
    "approval_step": _bind_approval_step,
}
