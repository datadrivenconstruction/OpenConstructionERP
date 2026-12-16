# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""CDE document naming mask API (mounted inside the CDE router).

GET    /naming/presets/                  - shipped presets per standard and country
GET    /naming/?project_id=              - the project's mask, mode and folder overrides
PUT    /naming/?project_id=              - set the project's mask and mode
GET    /naming/effective/?project_id=    - the mask in force (optionally in a folder)
GET    /naming/folders/?project_id=      - every folder with its own or inherited mask
PUT    /naming/folders/{folder_id}       - give a folder its own mask or mode
DELETE /naming/folders/{folder_id}       - drop a folder's override
POST   /naming/test/?project_id=         - check a name field by field, with a suggestion
GET    /naming/compliance/?project_id=   - compliance of stored names
GET    /naming/validation/?project_id=   - the ``cde_naming`` rule set's results
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Response

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.cde import naming_service as svc
from app.modules.cde.naming import list_presets
from app.modules.cde.organisations import org_scope
from app.modules.cde.schemas import FolderNamingUpdate, NamingRulesUpdate, NamingTestRequest

router = APIRouter(prefix="/naming", tags=["cde"])

READ = Depends(RequirePermission("cde.read"))
MANAGE = Depends(RequirePermission("cde.naming.manage"))


@router.get("/presets/", dependencies=[READ])
async def naming_presets() -> dict[str, Any]:
    """The shipped masks; a project copies one and may edit it."""
    return {"items": list_presets()}


@router.get("/", dependencies=[READ])
async def get_project_naming(
    user_id: CurrentUserId, session: SessionDep, project_id: uuid.UUID = Query(...)
) -> dict[str, Any]:
    await verify_project_access(project_id, user_id, session)
    return await svc.project_settings(session, project_id)


@router.put("/", dependencies=[MANAGE])
async def put_project_naming(
    data: NamingRulesUpdate, user_id: CurrentUserId, session: SessionDep, project_id: uuid.UUID = Query(...)
) -> dict[str, Any]:
    await verify_project_access(project_id, user_id, session)
    await svc.save_project_rules(
        session,
        project_id,
        mode=data.mode,
        preset_id=data.preset_id,
        scheme=data.scheme,
        user_id=str(user_id) if user_id else None,
    )
    return await svc.project_settings(session, project_id)


@router.get("/effective/", dependencies=[READ])
async def effective_naming(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    folder_id: uuid.UUID | None = Query(default=None),
) -> dict[str, Any]:
    await verify_project_access(project_id, user_id, session)
    return (await svc.effective_rules(session, project_id, folder_id)).as_dict()


@router.get("/folders/", dependencies=[READ])
async def folder_naming(
    user_id: CurrentUserId, session: SessionDep, project_id: uuid.UUID = Query(...)
) -> dict[str, Any]:
    await verify_project_access(project_id, user_id, session)
    return {"items": await svc.folder_rules(session, project_id)}


@router.put("/folders/{folder_id}", dependencies=[MANAGE])
async def put_folder_naming(
    folder_id: uuid.UUID,
    data: FolderNamingUpdate,
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
) -> dict[str, Any]:
    await verify_project_access(project_id, user_id, session)
    rules = await svc.save_folder_rules(
        session,
        project_id,
        folder_id,
        mode=data.mode,
        preset_id=data.preset_id,
        scheme=data.scheme,
        user_id=str(user_id) if user_id else None,
    )
    return rules.as_dict()


@router.delete("/folders/{folder_id}", dependencies=[MANAGE], status_code=204)
async def delete_folder_naming(
    folder_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep, project_id: uuid.UUID = Query(...)
) -> Response:
    await verify_project_access(project_id, user_id, session)
    await svc.delete_folder_rules(session, project_id, folder_id)
    return Response(status_code=204)


@router.post("/test/", dependencies=[READ])
async def test_naming(
    data: NamingTestRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),  # noqa: PT028 - route handler, not a test
) -> dict[str, Any]:
    await verify_project_access(project_id, user_id, session)
    return await svc.try_name(
        session, project_id, data.name, folder_id=data.folder_id, scheme=data.scheme, file_kind=data.file_kind
    )


@router.get("/compliance/", dependencies=[READ])
async def naming_compliance(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    limit: int = Query(default=200, ge=0, le=2000),
) -> dict[str, Any]:
    await verify_project_access(project_id, user_id, session)
    check = await svc.check_project(session, project_id, await org_scope(session, project_id, user_id))
    if check is None:
        return {"configured": False, "checked": 0, "valid": 0, "compliance": None, "files": []}
    failing = [f for f in check["files"] if not f["valid"]]
    return {**check, "configured": True, "files": failing[:limit], "failing": len(failing)}


@router.get("/validation/", dependencies=[READ])
async def naming_validation(
    user_id: CurrentUserId, session: SessionDep, project_id: uuid.UUID = Query(...)
) -> dict[str, Any]:
    from app.core.i18n import get_locale
    from app.core.validation.engine import ValidationContext, rule_registry
    from app.modules.cde.validators import CDE_NAMING_RULE_SET, payload

    await verify_project_access(project_id, user_id, session)
    context = ValidationContext(
        data=payload(await svc.check_project(session, project_id, await org_scope(session, project_id, user_id))),
        metadata={"locale": get_locale() or "en"},
    )
    results = []
    for rule in rule_registry.get_rules_for_sets([CDE_NAMING_RULE_SET]):
        for r in await rule.validate(context):
            results.append(
                {
                    "rule_id": r.rule_id,
                    "passed": r.passed,
                    "severity": str(getattr(r.severity, "value", r.severity)),
                    "message": r.message,
                    "element_ref": r.element_ref,
                    "suggestion": r.suggestion,
                }
            )
    return {"items": results, "total": len(results)}
