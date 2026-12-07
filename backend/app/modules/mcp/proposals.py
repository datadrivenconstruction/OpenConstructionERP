# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""How an agent's write becomes a proposal: provenance, evidence, grounding and idempotency in one path.

``agent_propose`` is the only way an MCP client changes anything, and "change" means a row of
``oe_erp_chat_action`` with status ``proposed``. The steps, in order:

1. the arguments are split into the action's own and the agent metadata (``evidence``, ``method``,
   ``idempotency_key``);
2. an idempotency key already on file for this person either replays the stored proposal (same
   arguments) or is refused (different arguments);
3. the action spec validates and stores the proposal in a savepoint;
4. the evidence is resolved inside the project; a reference to nothing is refused;
5. every number the agent claimed (quantity, rate, height) must trace to that evidence, else the
   proposal is refused and rolled back;
6. the origin record (actor, method, evidence with links, grounding) is stored and an audit row written.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit_log import log_activity
from app.modules.erp_chat.actions.base import ActionError
from app.modules.erp_chat.actions.service import ChatActionService, _describe_for_model
from app.modules.erp_chat.models import ChatAction
from app.modules.mcp.auth import McpPrincipal
from app.modules.mcp.grounding import ground_claims
from app.modules.mcp.provenance import (
    DEFAULT_METHOD,
    MAX_EVIDENCE,
    METHODS,
    Actor,
    EvidenceRef,
    Origin,
    payload_hash,
    verify_evidence,
)
from app.modules.mcp.tools import ToolError, ToolOutcome

logger = logging.getLogger(__name__)

AGENT_ARGS = ("evidence", "method", "idempotency_key")
# Payload keys that are numbers the agent asserts rather than the server derives.
CLAIM_KEYS = ("quantity", "unit_rate", "depth", "height", "count_value")

EVIDENCE_SCHEMA: dict[str, Any] = {
    "type": "array",
    "minItems": 1,
    "maxItems": MAX_EVIDENCE,
    "description": (
        "Sources this proposal rests on; each must exist in the project. Cite the measurement, bill position, "
        "cost item, model element or sheet (with page and the exact quote or figure) that supports every number."
    ),
    "items": EvidenceRef.model_json_schema(),
}
METHOD_SCHEMA: dict[str, Any] = {
    "type": "string",
    "enum": list(METHODS),
    "default": DEFAULT_METHOD,
    "description": "How you arrived at this (for the reviewer and the audit trail).",
}
IDEMPOTENCY_SCHEMA: dict[str, Any] = {
    "type": "string",
    "maxLength": 128,
    "description": "A key you choose; sending the same proposal again with it returns the first one instead of a duplicate.",
}


# Changes to quantities and prices must cite their sources; a task or an RFI may, but need not.
EVIDENCE_REQUIRED_PREFIXES = ("takeoff", "boq", "bim")


def evidence_required(action_type: str) -> bool:
    """Whether a proposal of this kind must carry evidence."""
    return action_type.split(".", 1)[0] in EVIDENCE_REQUIRED_PREFIXES


def with_agent_schema(schema: dict[str, Any], action_type: str = "") -> dict[str, Any]:
    """The action's input schema plus the agent metadata every proposal carries."""
    out = dict(schema)
    props = dict(out.get("properties", {}))
    props["evidence"] = EVIDENCE_SCHEMA
    props["method"] = METHOD_SCHEMA
    props["idempotency_key"] = IDEMPOTENCY_SCHEMA
    out["properties"] = props
    needed = {"confidence", "rationale"} | ({"evidence"} if evidence_required(action_type) else set())
    out["required"] = sorted({*out.get("required", []), *needed})
    return out


def _parse_evidence(raw: Any, *, required: bool) -> list[EvidenceRef]:
    if raw in (None, []) and not required:
        return []
    if not isinstance(raw, list) or not raw:
        raise ToolError("evidence_required", "This proposal must cite at least one source in 'evidence'.")
    if len(raw) > MAX_EVIDENCE:
        raise ToolError("invalid_arguments", f"At most {MAX_EVIDENCE} evidence references per proposal.")
    refs = []
    for index, item in enumerate(raw):
        try:
            refs.append(EvidenceRef.model_validate(item))
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first.get("loc", ()))
            raise ToolError("invalid_arguments", f"evidence[{index}].{where}: {first.get('msg')}") from None
    return refs


def _claims(payload: dict[str, Any], supplied: dict[str, Any]) -> dict[str, Decimal]:
    """Numbers the agent itself put in the request (values the server derived are not claims)."""
    out: dict[str, Decimal] = {}
    for key in CLAIM_KEYS:
        if supplied.get(key) in (None, ""):
            continue
        raw = payload.get(key)
        if raw in (None, ""):
            continue
        try:
            value = Decimal(str(raw))
        except (InvalidOperation, ValueError):
            continue
        # Zero means "not priced / not given", which asserts nothing a source could support.
        if value.is_finite() and value != 0:
            out[key] = value
    return out


async def find_by_key(session: AsyncSession, user_id: uuid.UUID, key: str) -> ChatAction | None:
    """The proposal this person already stored under ``key``."""
    stmt = select(ChatAction).where(ChatAction.requested_by == user_id, ChatAction.idempotency_key == key)
    return (await session.execute(stmt)).scalar_one_or_none()


async def _outcome(
    service: ChatActionService, session: AsyncSession, action: ChatAction, principal: McpPrincipal, *, replayed: bool
) -> ToolOutcome:
    viewer = await service.viewer(principal.user_id)
    dto = (await service.to_dtos([action], viewer))[0]
    prov = action.provenance or {}
    data = {
        "action_id": str(dto.id),
        "status": dto.status,
        "title": dto.title,
        "project_id": str(dto.project_id) if dto.project_id else None,
        "confidence": dto.confidence,
        "fields": [f.model_dump(mode="json") for f in dto.fields],
        "grounding": (prov.get("grounding") or {}).get("level"),
        "replayed": replayed,
    }
    summary = (
        f"Already proposed under this idempotency key (status {dto.status}); nothing new was created."
        if replayed
        else _describe_for_model(dto)
    )
    return ToolOutcome(
        data=data,
        summary=summary,
        project_id=data["project_id"],
        action_id=data["action_id"],
    )


async def _replay_or_conflict(
    service: ChatActionService, session: AsyncSession, existing: ChatAction, fingerprint: str, principal: McpPrincipal
) -> ToolOutcome:
    if (existing.provenance or {}).get("payload_hash") != fingerprint:
        raise ToolError(
            "idempotency_conflict",
            "This idempotency key was already used for a different proposal. Use a new key for a new proposal.",
        )
    return await _outcome(service, session, existing, principal, replayed=True)


async def agent_propose(
    session: AsyncSession, tool_name: str, action_type: str, args: dict[str, Any], principal: McpPrincipal
) -> ToolOutcome:
    """Store one agent proposal with provenance, or refuse it. See the module docstring for the steps."""
    if args.get("confidence") is None or not str(args.get("rationale") or "").strip():
        raise ToolError("invalid_arguments", "'confidence' and 'rationale' are required for every proposal.")
    refs = _parse_evidence(args.get("evidence"), required=evidence_required(action_type))
    method = args.get("method") or DEFAULT_METHOD
    if method not in METHODS:
        raise ToolError("invalid_arguments", f"'method' must be one of {', '.join(METHODS)}.")
    key = str(args["idempotency_key"]).strip()[:128] if args.get("idempotency_key") else None
    action_args = {k: v for k, v in args.items() if k not in AGENT_ARGS}
    fingerprint = payload_hash(tool_name, {**action_args, "evidence": args.get("evidence"), "method": method})
    service = ChatActionService(session)

    if key:
        existing = await find_by_key(session, principal.user_id, key)
        if existing is not None:
            return await _replay_or_conflict(service, session, existing, fingerprint, principal)

    try:
        async with session.begin_nested():
            action = await service.propose(
                tool_name=tool_name,
                args=action_args,
                user_id=principal.user_id,
                batch_id=f"mcp:{uuid.uuid4().hex}",
                source="mcp",
                idempotency_key=key,
                token_id=principal.token_id,
            )
    except ActionError as exc:
        result = exc.to_tool_result()
        data = result["data"]
        code = str(data.get("error") or "proposal_refused")
        return ToolOutcome(data=data, summary=str(result["summary"]), is_error=True, error_code=code)
    except IntegrityError:
        # A concurrent call with the same key won the unique constraint between our lookup and insert.
        existing = await find_by_key(session, principal.user_id, key) if key else None
        if existing is None:
            raise
        return await _replay_or_conflict(service, session, existing, fingerprint, principal)

    if not principal.allows_project(action.project_id):
        raise ToolError("project_not_found", "Project not found or not accessible.")
    project_id = action.project_id
    checks = await verify_evidence(session, project_id, refs) if project_id else []
    missing = [c for c in checks if c.status == "missing"]
    if missing:
        raise ToolError(
            "evidence_not_found",
            "These evidence references do not resolve in the project: "
            + "; ".join(f"evidence[{checks.index(c)}] {c.ref.kind} {c.ref.id} ({c.detail})" for c in missing),
        )
    report = ground_claims(
        _claims(action.payload or {}, action_args),
        checks,
        rationale=str(args.get("rationale") or ""),
        payload=action.payload,
    )
    if report.ungrounded:
        names = ", ".join(f"{c.field}={format(c.value.normalize(), 'f')}" for c in report.ungrounded)
        raise ToolError(
            "ungrounded_number",
            f"No cited source supports {names}. Cite the measurement, bill position, cost item, model element or "
            "sheet quote that gives each number, or use the figure the source gives.",
        )
    origin = Origin(
        actor=Actor(
            kind="agent",
            user_id=str(principal.user_id),
            token_id=str(principal.token_id),
            token_prefix=principal.token_prefix,
            role=principal.agent_role,
        ),
        method=method,
        confidence=action.confidence,
        evidence=[c.public() for c in checks],
        grounding=report.public(),
    ).dump()
    origin["payload_hash"] = fingerprint
    action.provenance = origin
    await session.flush()
    await log_activity(
        session,
        actor_id=principal.user_id,
        entity_type="agent_proposal",
        entity_id=str(action.id),
        action="proposed",
        module="mcp",
        parent_entity_type="project" if project_id else None,
        parent_entity_id=project_id,
        metadata={
            "action_type": action.action_type,
            "method": method,
            "token_id": str(principal.token_id),
            "token_prefix": principal.token_prefix,
            "role": principal.agent_role,
            "confidence": action.confidence,
            "evidence": len(checks),
            "grounding": report.level,
            "idempotency_key": key,
        },
    )
    return await _outcome(service, session, action, principal, replayed=False)
