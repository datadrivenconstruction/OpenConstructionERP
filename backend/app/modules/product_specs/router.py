# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Product-spec API routes (mounted at /api/v1/product-specs).

GET    /specs/?project_id=X                         list specs
POST   /specs/                                      create a spec (placeholder)
GET    /specs/{id}                                  one spec with candidates
PATCH  /specs/{id}                                  edit (re-checks candidates when params change)
DELETE /specs/{id}                                  delete (not once procured)
POST   /specs/{id}/positions                        link BOQ positions
DELETE /specs/{id}/positions/{position_id}          unlink one position
POST   /specs/{id}/candidates                       propose a catalogue item
POST   /specs/{id}/candidates/{cid}/reject          reject with a reason
POST   /specs/{id}/approve                          human approval (override / change reason)
POST   /specs/{id}/procure                          mark procured
GET    /specs/{id}/events                           approval and supplier history
GET    /exposure?project_id=X                       cost on unconfirmed vs approved specs
POST   /validate?project_id=X                       run the product_specs rule set
GET    /elements/{element_id}/derived-items         positions + assembly lines behind an element
GET    /positions/{position_id}/elements            element ids to highlight in 3D
GET    /components/{component_id}/elements?project_id=X
"""

import uuid

from fastapi import APIRouter, Depends, Query, status

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.product_specs.models import ProductSpec
from app.modules.product_specs.schemas import (
    ApproveRequest,
    CandidateCreate,
    CandidateReject,
    CandidateResponse,
    ClientApprovalRequest,
    DerivedItemsResponse,
    DerivedLinesResponse,
    EvidenceCreate,
    ExposureResponse,
    Page,
    ParentElementsResponse,
    PositionLinkRequest,
    ProductSpecCreate,
    ProductSpecResponse,
    ProductSpecSettings,
    ProductSpecUpdate,
    SendForApprovalRequest,
    SpecEventResponse,
)
from app.modules.product_specs.service import ProductSpecService, _not_found, candidate_missing_evidence

router = APIRouter(tags=["product_specs"])
_READ = [Depends(RequirePermission("product_specs.read"))]
_WRITE = [Depends(RequirePermission("product_specs.write"))]
_APPROVE = [Depends(RequirePermission("product_specs.approve"))]


def _service(session: SessionDep) -> ProductSpecService:
    return ProductSpecService(session)


def _out(spec: ProductSpec) -> ProductSpecResponse:
    return ProductSpecResponse.model_validate(spec).model_copy(
        update={
            "position_ids": [link.boq_position_id for link in spec.position_links],
            "candidates": [
                CandidateResponse.model_validate(c).model_copy(
                    update={"missing_evidence": candidate_missing_evidence(spec, c)}
                )
                for c in spec.candidates
            ],
        }
    )


async def _owned(spec_id: uuid.UUID, user_id: str, session: SessionDep, service: ProductSpecService) -> ProductSpec:
    spec = await service.get_spec(spec_id)
    await verify_project_access(spec.project_id, user_id, session)
    return spec


@router.get("/specs/", response_model=Page[ProductSpecResponse], dependencies=_READ)
async def list_specs(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    status_filter: str | None = Query(default=None, alias="status"),
    service: ProductSpecService = Depends(_service),
) -> Page[ProductSpecResponse]:
    """List a project's product specs."""
    await verify_project_access(project_id, user_id, session)
    items = [_out(s) for s in await service.list_specs(project_id, status_filter)]
    return Page(items=items, total=len(items), limit=len(items))


@router.post("/specs/", response_model=ProductSpecResponse, status_code=status.HTTP_201_CREATED, dependencies=_WRITE)
async def create_spec(
    data: ProductSpecCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Create a placeholder spec, optionally linked to positions."""
    await verify_project_access(data.project_id, user_id, session)
    spec = await service.create_spec(data, user_id)
    await session.commit()
    return _out(await service.get_spec(spec.id))


@router.get("/specs/{spec_id}", response_model=ProductSpecResponse, dependencies=_READ)
async def get_spec(
    spec_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, service: ProductSpecService = Depends(_service)
) -> ProductSpecResponse:
    """One spec with its candidates and linked positions."""
    return _out(await _owned(spec_id, user_id, session, service))


@router.patch("/specs/{spec_id}", response_model=ProductSpecResponse, dependencies=_WRITE)
async def update_spec(
    spec_id: uuid.UUID,
    data: ProductSpecUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Edit a spec; changed parameters re-check every candidate."""
    await _owned(spec_id, user_id, session, service)
    spec = await service.update_spec(spec_id, data, user_id)
    await session.commit()
    return _out(spec)


@router.delete("/specs/{spec_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=_WRITE)
async def delete_spec(
    spec_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, service: ProductSpecService = Depends(_service)
) -> None:
    """Delete a spec that is not procured."""
    await _owned(spec_id, user_id, session, service)
    await service.delete_spec(spec_id)
    await session.commit()


@router.post("/specs/{spec_id}/positions", response_model=ProductSpecResponse, dependencies=_WRITE)
async def link_positions(
    spec_id: uuid.UUID,
    data: PositionLinkRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Link BOQ positions of the same project."""
    spec = await _owned(spec_id, user_id, session, service)
    spec = await service.link_positions(spec, data.position_ids)
    await session.commit()
    return _out(spec)


@router.delete("/specs/{spec_id}/positions/{position_id}", response_model=ProductSpecResponse, dependencies=_WRITE)
async def unlink_position(
    spec_id: uuid.UUID,
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Unlink one position."""
    spec = await _owned(spec_id, user_id, session, service)
    spec = await service.unlink_position(spec, position_id)
    await session.commit()
    return _out(spec)


@router.post("/specs/{spec_id}/candidates", response_model=ProductSpecResponse, dependencies=_WRITE)
async def add_candidate(
    spec_id: uuid.UUID,
    data: CandidateCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Propose a catalogue item; compliance is computed at once."""
    await _owned(spec_id, user_id, session, service)
    spec = await service.add_candidate(spec_id, data, user_id)
    await session.commit()
    return _out(spec)


@router.post(
    "/specs/{spec_id}/candidates/{candidate_id}/reject", response_model=ProductSpecResponse, dependencies=_WRITE
)
async def reject_candidate(
    spec_id: uuid.UUID,
    candidate_id: uuid.UUID,
    data: CandidateReject,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Reject a candidate with a reason."""
    await _owned(spec_id, user_id, session, service)
    spec = await service.reject_candidate(spec_id, candidate_id, data.reason, user_id)
    await session.commit()
    return _out(spec)


@router.post("/specs/{spec_id}/approve", response_model=ProductSpecResponse, dependencies=_APPROVE)
async def approve(
    spec_id: uuid.UUID,
    data: ApproveRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Approve a candidate. Non-compliant needs an override reason; a supplier change needs a change reason."""
    await _owned(spec_id, user_id, session, service)
    spec = await service.approve(spec_id, data, user_id)
    await session.commit()
    return _out(spec)


@router.post(
    "/specs/{spec_id}/candidates/{candidate_id}/evidence", response_model=ProductSpecResponse, dependencies=_WRITE
)
async def add_evidence(
    spec_id: uuid.UUID,
    candidate_id: uuid.UUID,
    data: EvidenceCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Record a document (type, reference, issuer, expiry) a candidate holds."""
    await _owned(spec_id, user_id, session, service)
    spec = await service.add_evidence(spec_id, candidate_id, data, user_id)
    await session.commit()
    return _out(spec)


@router.delete(
    "/specs/{spec_id}/candidates/{candidate_id}/evidence/{evidence_id}",
    response_model=ProductSpecResponse,
    dependencies=_WRITE,
)
async def remove_evidence(
    spec_id: uuid.UUID,
    candidate_id: uuid.UUID,
    evidence_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Remove an evidence record entered by mistake."""
    await _owned(spec_id, user_id, session, service)
    spec = await service.remove_evidence(spec_id, candidate_id, evidence_id)
    await session.commit()
    return _out(spec)


@router.post("/specs/{spec_id}/client-approval", response_model=ProductSpecResponse, dependencies=_APPROVE)
async def client_approval(
    spec_id: uuid.UUID,
    data: ClientApprovalRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Record the client's sign-off (letter, instruction or submittal reference)."""
    await _owned(spec_id, user_id, session, service)
    spec = await service.client_approve(spec_id, data.reference, user_id)
    await session.commit()
    return _out(spec)


@router.post("/specs/{spec_id}/send-for-approval", response_model=ProductSpecResponse, dependencies=_WRITE)
async def send_for_approval(
    spec_id: uuid.UUID,
    data: SendForApprovalRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ProductSpecService = Depends(_service),
) -> ProductSpecResponse:
    """Open a product-data submittal for a candidate and link it to the spec."""
    await _owned(spec_id, user_id, session, service)
    spec = await service.send_for_approval(spec_id, data.candidate_id, user_id)
    await session.commit()
    return _out(await service.get_spec(spec.id))


@router.get("/specs/{spec_id}/derived", response_model=DerivedLinesResponse, dependencies=_READ)
async def derived_lines(
    spec_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, service: ProductSpecService = Depends(_service)
) -> DerivedLinesResponse:
    """Items the model does not draw, quantified from the linked positions. Unsourced factors are not applied."""
    await _owned(spec_id, user_id, session, service)
    return DerivedLinesResponse.model_validate(await service.derived(spec_id))


@router.get("/settings", response_model=ProductSpecSettings, dependencies=_READ)
async def get_settings(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    service: ProductSpecService = Depends(_service),
) -> ProductSpecSettings:
    """Project settings: benchmark pricing, cut-off stage, client-approval threshold, public procurement."""
    await verify_project_access(project_id, user_id, session)
    return await service.get_settings(project_id)


@router.put("/settings", response_model=ProductSpecSettings, dependencies=_APPROVE)
async def save_settings(
    data: ProductSpecSettings,
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    service: ProductSpecService = Depends(_service),
) -> ProductSpecSettings:
    """Save the project settings (manager)."""
    await verify_project_access(project_id, user_id, session)
    out = await service.save_settings(project_id, data)
    await session.commit()
    return out


@router.get("/positions/specs", dependencies=_READ)
async def specs_by_position(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    service: ProductSpecService = Depends(_service),
) -> dict[str, list[dict[str, str]]]:
    """Specs per BOQ position of a project, for the chip on the BOQ grid."""
    await verify_project_access(project_id, user_id, session)
    out: dict[str, list[dict[str, str]]] = {}
    for spec in await service.list_specs(project_id):
        for link in spec.position_links:
            out.setdefault(str(link.boq_position_id), []).append(
                {"id": str(spec.id), "code": spec.code, "status": spec.status}
            )
    return out


@router.post("/specs/{spec_id}/procure", response_model=ProductSpecResponse, dependencies=_APPROVE)
async def procure(
    spec_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, service: ProductSpecService = Depends(_service)
) -> ProductSpecResponse:
    """Mark an approved spec procured; its supplier is then locked."""
    await _owned(spec_id, user_id, session, service)
    spec = await service.mark_procured(spec_id, user_id)
    await session.commit()
    return _out(spec)


@router.get("/specs/{spec_id}/events", response_model=Page[SpecEventResponse], dependencies=_READ)
async def list_events(
    spec_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, service: ProductSpecService = Depends(_service)
) -> Page[SpecEventResponse]:
    """Approval and supplier history, newest first."""
    await _owned(spec_id, user_id, session, service)
    items = [SpecEventResponse.model_validate(e) for e in await service.list_events(spec_id)]
    return Page(items=items, total=len(items), limit=len(items))


@router.get("/exposure", response_model=ExposureResponse, dependencies=_READ)
async def exposure(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    service: ProductSpecService = Depends(_service),
) -> ExposureResponse:
    """Cost still on unconfirmed specs at benchmark, approved cost and variance."""
    await verify_project_access(project_id, user_id, session)
    return ExposureResponse.model_validate(await service.exposure(project_id))


@router.post("/validate", response_model=None, dependencies=_READ)
async def validate(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    cutoff_stage: str | None = Query(default=None, max_length=32),
    service: ProductSpecService = Depends(_service),
) -> dict:
    """Run the product_specs rule set for a project."""
    await verify_project_access(project_id, user_id, session)
    return await service.validate(project_id, cutoff_stage)


@router.get("/elements/{element_id}/derived-items", response_model=DerivedItemsResponse, dependencies=_READ)
async def derived_items(
    element_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, service: ProductSpecService = Depends(_service)
) -> DerivedItemsResponse:
    """BOQ positions linked to an element and the assembly lines priced through them."""
    project_id = await service.repo.element_project(element_id)
    if project_id is None:
        raise _not_found("BIM element")
    await verify_project_access(project_id, user_id, session)
    return await service.derived_items(element_id)


@router.get("/positions/{position_id}/elements", response_model=ParentElementsResponse, dependencies=_READ)
async def position_elements(
    position_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, service: ProductSpecService = Depends(_service)
) -> ParentElementsResponse:
    """Element ids a position is linked to, for highlighting in the 3D viewer."""
    project_id = await service.repo.position_project(position_id)
    if project_id is None:
        raise _not_found("BOQ position")
    await verify_project_access(project_id, user_id, session)
    return ParentElementsResponse.model_validate(await service.parent_elements_for_positions([position_id]))


@router.get("/components/{component_id}/elements", response_model=ParentElementsResponse, dependencies=_READ)
async def component_elements(
    component_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    service: ProductSpecService = Depends(_service),
) -> ParentElementsResponse:
    """Parent elements of an assembly component through the project's positions built from it."""
    await verify_project_access(project_id, user_id, session)
    return ParentElementsResponse.model_validate(await service.parent_elements_for_component(project_id, component_id))
