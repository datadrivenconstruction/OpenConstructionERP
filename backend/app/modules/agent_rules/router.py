# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Agent rules API (mounted at ``/api/v1/agent-rules``).

Every route works on the caller's own rules only; a rule id that is not theirs reads as 404.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.dependencies import CurrentUserPayload, RequirePermission, SessionDep
from app.modules.agent_rules.definition import ACTION_TOOLS, MATCH_MODES, NO_VALUE_OPS, OPERATORS, TRIGGER_TYPES
from app.modules.agent_rules.schemas import (
    AgentRuleRunsListResponse,
    AgentRulesListResponse,
    AgentRuleVersionsListResponse,
    EnableBody,
    RuleCreate,
    RuleOut,
    RuleUpdate,
    RunBody,
    RunOut,
    VersionOut,
)
from app.modules.agent_rules.service import AgentRuleService, RuleError
from app.modules.agent_rules.sources import SOURCES

router = APIRouter(tags=["agent_rules"])
_READ = Depends(RequirePermission("agent_rules.read"))
_MANAGE = Depends(RequirePermission("agent_rules.manage"))


def _uid(payload: dict) -> uuid.UUID:
    try:
        return uuid.UUID(str(payload.get("sub")))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=translate("errors.invalid_user", locale=get_locale())
        ) from exc


def _http(exc: RuleError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.to_detail())


@router.get("/catalog", dependencies=[_READ])
async def catalog() -> dict[str, Any]:
    """What the builder offers: sources and their fields, operators, actions, triggers and templates."""
    return {
        "sources": [s.to_dict() for s in SOURCES.values()],
        "operators": [
            {"op": op, "types": list(types), "needs_value": op not in NO_VALUE_OPS} for op, types in OPERATORS.items()
        ],
        "actions": [
            {
                "tool": tool,
                "label": spec["label"],
                "fields": list(spec["fields"]),
                "required": list(spec["required"]),
                "sources": list(spec.get("sources", ())),
            }
            for tool, spec in ACTION_TOOLS.items()
        ],
        "trigger_types": list(TRIGGER_TYPES),
        "match_modes": list(MATCH_MODES),
        "templates": AgentRuleService.templates(),
    }


@router.get("/", response_model=AgentRulesListResponse, dependencies=[_READ])
async def list_rules(
    payload: CurrentUserPayload,
    session: SessionDep,
    project_id: uuid.UUID | None = Query(default=None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> AgentRulesListResponse:
    rows, total = await AgentRuleService(session).list_rules(_uid(payload), project_id, offset=offset, limit=limit)
    return AgentRulesListResponse(items=[RuleOut.of(r) for r in rows], total=total, offset=offset, limit=limit)


@router.post("/", response_model=RuleOut, status_code=201, dependencies=[_MANAGE])
async def create_rule(body: RuleCreate, payload: CurrentUserPayload, session: SessionDep) -> RuleOut:
    try:
        rule = await AgentRuleService(session).create(
            _uid(payload),
            project_id=body.project_id,
            name=body.name,
            description=body.description,
            definition=body.definition,
            template_key=body.template_key,
        )
    except RuleError as exc:
        raise _http(exc) from exc
    await session.commit()
    return RuleOut.of(rule)


@router.get("/{rule_id}", response_model=RuleOut, dependencies=[_READ])
async def get_rule(rule_id: uuid.UUID, payload: CurrentUserPayload, session: SessionDep) -> RuleOut:
    try:
        return RuleOut.of(await AgentRuleService(session).get(rule_id, _uid(payload)))
    except RuleError as exc:
        raise _http(exc) from exc


@router.patch("/{rule_id}", response_model=RuleOut, dependencies=[_MANAGE])
async def update_rule(
    rule_id: uuid.UUID, body: RuleUpdate, payload: CurrentUserPayload, session: SessionDep
) -> RuleOut:
    try:
        rule = await AgentRuleService(session).update(
            rule_id,
            _uid(payload),
            name=body.name,
            description=body.description,
            definition=body.definition,
            note=body.note,
        )
    except RuleError as exc:
        raise _http(exc) from exc
    await session.commit()
    return RuleOut.of(rule)


@router.post("/{rule_id}/enabled", response_model=RuleOut, dependencies=[_MANAGE])
async def set_enabled(
    rule_id: uuid.UUID, body: EnableBody, payload: CurrentUserPayload, session: SessionDep
) -> RuleOut:
    try:
        rule = await AgentRuleService(session).set_enabled(rule_id, _uid(payload), body.enabled)
    except RuleError as exc:
        raise _http(exc) from exc
    await session.commit()
    return RuleOut.of(rule)


@router.delete("/{rule_id}", status_code=204, dependencies=[_MANAGE])
async def delete_rule(rule_id: uuid.UUID, payload: CurrentUserPayload, session: SessionDep) -> None:
    try:
        await AgentRuleService(session).delete(rule_id, _uid(payload))
    except RuleError as exc:
        raise _http(exc) from exc
    await session.commit()


@router.get("/{rule_id}/versions", response_model=AgentRuleVersionsListResponse, dependencies=[_READ])
async def versions(
    rule_id: uuid.UUID,
    payload: CurrentUserPayload,
    session: SessionDep,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> AgentRuleVersionsListResponse:
    try:
        rows, total = await AgentRuleService(session).versions(rule_id, _uid(payload), offset=offset, limit=limit)
        return AgentRuleVersionsListResponse(
            items=[VersionOut.of(v) for v in rows], total=total, offset=offset, limit=limit
        )
    except RuleError as exc:
        raise _http(exc) from exc


@router.post("/{rule_id}/versions/{version}/restore", response_model=RuleOut, dependencies=[_MANAGE])
async def restore(rule_id: uuid.UUID, version: int, payload: CurrentUserPayload, session: SessionDep) -> RuleOut:
    try:
        rule = await AgentRuleService(session).restore_version(rule_id, _uid(payload), version)
    except RuleError as exc:
        raise _http(exc) from exc
    await session.commit()
    return RuleOut.of(rule)


@router.post("/{rule_id}/run", response_model=RunOut, dependencies=[_MANAGE])
async def run(rule_id: uuid.UUID, body: RunBody, payload: CurrentUserPayload, session: SessionDep) -> RunOut:
    """Run now, or dry-run over records changed in the last ``window_days`` (default 30) without writing anything."""
    service = AgentRuleService(session)
    try:
        result = await service.run(rule_id, _uid(payload), dry_run=body.dry_run, window_days=body.window_days)
    except RuleError as exc:
        await session.commit()  # keep the refused run on the rule's history
        raise _http(exc) from exc
    await session.commit()
    return RunOut.of(result)


@router.get("/{rule_id}/runs", response_model=AgentRuleRunsListResponse, dependencies=[_READ])
async def runs(
    rule_id: uuid.UUID,
    payload: CurrentUserPayload,
    session: SessionDep,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> AgentRuleRunsListResponse:
    try:
        rows, total = await AgentRuleService(session).runs(rule_id, _uid(payload), offset=offset, limit=limit)
        return AgentRuleRunsListResponse(
            items=[RunOut.of(r, brief=True) for r in rows], total=total, offset=offset, limit=limit
        )
    except RuleError as exc:
        raise _http(exc) from exc


@router.get("/{rule_id}/runs/{run_id}", response_model=RunOut, dependencies=[_READ])
async def run_detail(rule_id: uuid.UUID, run_id: uuid.UUID, payload: CurrentUserPayload, session: SessionDep) -> RunOut:
    try:
        result, actions = await AgentRuleService(session).run_detail(rule_id, run_id, _uid(payload))
    except RuleError as exc:
        raise _http(exc) from exc
    return RunOut.of(result, actions=actions)


@router.post("/{rule_id}/runs/{run_id}/rollback", dependencies=[_MANAGE])
async def rollback(
    rule_id: uuid.UUID, run_id: uuid.UUID, payload: CurrentUserPayload, session: SessionDep
) -> dict[str, Any]:
    """Reject what the run proposed and is still waiting; undo what was applied."""
    try:
        report = await AgentRuleService(session).rollback_run(rule_id, run_id, _uid(payload))
    except RuleError as exc:
        raise _http(exc) from exc
    await session.commit()
    return report
