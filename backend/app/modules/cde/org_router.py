# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project organisations API (mounted under ``/v1/cde/organisations``).

GET    /?project_id=X                 - organisations with members
GET    /roles/                        - ISO 19650 party responsibility matrix
GET    /mine/?project_id=X            - the caller's organisation and authority
POST   /                              - invite an organisation
PATCH  /{org_id}                      - edit name, code, role, lead
POST   /{org_id}/accept/              - the lead accepts the invitation
DELETE /{org_id}                      - take the organisation off the project
POST   /{org_id}/members/             - assign a user to its task team
DELETE /{org_id}/members/{user_id}    - unassign a user
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.cde import organisations as orgs
from app.modules.cde.models import ProjectOrganisation
from app.modules.cde.schemas import (
    MyOrganisationResponse,
    OrganisationInvite,
    OrganisationListResponse,
    OrganisationMemberAdd,
    OrganisationResponse,
    OrganisationRoleEntry,
    OrganisationUpdate,
)

router = APIRouter(prefix="/organisations", tags=["cde"])
READ = Depends(RequirePermission("cde.read"))
WRITE = Depends(RequirePermission("cde.update"))


async def _response(
    session: Any,
    org: ProjectOrganisation,
    counts: dict[uuid.UUID, int] | None = None,
    scheme: Any = None,
    actor: Any = None,
) -> OrganisationResponse:
    return OrganisationResponse(
        id=org.id,
        project_id=org.project_id,
        name=org.name,
        code=org.code,
        role=org.role,
        status=org.status,
        contact_id=org.contact_id,
        team_id=org.team_id,
        lead_user_id=org.lead_user_id,
        invited_by=org.invited_by,
        members=await orgs.members_of(session, org),
        container_count=(counts or {}).get(org.id, 0),
        can_manage_members=await orgs.can_manage_members(session, org, actor),
        warnings=orgs.code_warnings(org.code, scheme),
        created_at=org.created_at,
        updated_at=org.updated_at,
    )


@router.get("/roles/", response_model=list[OrganisationRoleEntry], dependencies=[READ])
async def organisation_roles() -> list[OrganisationRoleEntry]:
    return [OrganisationRoleEntry(**r) for r in orgs.ORG_ROLE_MATRIX]


@router.get("/", response_model=OrganisationListResponse, dependencies=[READ])
async def list_organisations(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    include_removed: bool = Query(default=False),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
) -> OrganisationListResponse:
    await verify_project_access(project_id, user_id, session)
    counts = await orgs.container_counts(session, project_id)
    scheme = await orgs._project_scheme(session, project_id)
    rows = await orgs.list_orgs(session, project_id, live_only=not include_removed)
    items = [await _response(session, o, counts, scheme, user_id) for o in rows[offset : offset + limit]]
    return OrganisationListResponse(items=items, total=len(rows), offset=offset, limit=limit)


@router.get("/mine/", response_model=MyOrganisationResponse, dependencies=[READ])
async def my_organisation(
    user_id: CurrentUserId, session: SessionDep, project_id: uuid.UUID = Query(...)
) -> MyOrganisationResponse:
    await verify_project_access(project_id, user_id, session)
    org = await orgs.org_of_user(session, project_id, user_id)
    scope = await orgs.org_scope(session, project_id, user_id)
    return MyOrganisationResponse(
        organisation=await _response(session, org, actor=user_id) if org else None,
        bypass=scope.bypass,
        can_manage=await orgs.can_manage_project(session, project_id, user_id),
    )


@router.post("/", response_model=OrganisationResponse, status_code=201, dependencies=[WRITE])
async def invite_organisation(
    data: OrganisationInvite, user_id: CurrentUserId, session: SessionDep
) -> OrganisationResponse:
    await verify_project_access(data.project_id, user_id, session)
    org = await orgs.invite_org(session, data, user_id)
    return await _response(session, org, actor=user_id)


async def _org(session: Any, org_id: uuid.UUID, user_id: str) -> ProjectOrganisation:
    org = await orgs.get_org(session, org_id)
    await verify_project_access(org.project_id, user_id, session)
    return org


@router.patch("/{org_id}", response_model=OrganisationResponse, dependencies=[WRITE])
async def update_organisation(
    org_id: uuid.UUID, data: OrganisationUpdate, user_id: CurrentUserId, session: SessionDep
) -> OrganisationResponse:
    org = await orgs.update_org(session, await _org(session, org_id, user_id), data, user_id)
    return await _response(session, org, actor=user_id)


@router.post("/{org_id}/accept/", response_model=OrganisationResponse, dependencies=[READ])
async def accept_organisation(org_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep) -> OrganisationResponse:
    org = await orgs.accept_org(session, await _org(session, org_id, user_id), user_id)
    return await _response(session, org, actor=user_id)


@router.delete("/{org_id}", status_code=204, dependencies=[WRITE])
async def remove_organisation(org_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep) -> None:
    await orgs.remove_org(session, await _org(session, org_id, user_id), user_id)


@router.post("/{org_id}/members/", response_model=OrganisationResponse, status_code=201, dependencies=[WRITE])
async def add_organisation_member(
    org_id: uuid.UUID, data: OrganisationMemberAdd, user_id: CurrentUserId, session: SessionDep
) -> OrganisationResponse:
    org = await _org(session, org_id, user_id)
    await orgs.add_member(session, org, data.user_id, data.role, user_id)
    return await _response(session, org, actor=user_id)


@router.delete("/{org_id}/members/{member_id}", status_code=204, dependencies=[WRITE])
async def remove_organisation_member(
    org_id: uuid.UUID, member_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep
) -> None:
    await orgs.remove_member(session, await _org(session, org_id, user_id), member_id, user_id)
