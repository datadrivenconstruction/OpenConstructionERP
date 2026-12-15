# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Business logic of AI drafts left through the MCP server.

A draft is written by an agent and decided by a person. Accepting one creates
the real record through the target module's own REST route, called with the
reviewer's credential, so the reviewer's role and project access decide whether
the line, RFI or note may exist. Nothing here writes into another module's
tables.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.mcp_server.gateway import Gateway, McpToolError
from app.modules.mcp_server.models import McpDraft
from app.modules.mcp_server.repository import DraftRepository
from app.modules.mcp_server.validators import (
    McpValidationError,
    normalise_confidence,
    validate_draft,
    validate_transition,
)


def draft_to_dict(draft: McpDraft) -> dict[str, Any]:
    """Compact, JSON-safe view of a draft for tool output."""
    return {
        "id": str(draft.id),
        "project_id": str(draft.project_id),
        "kind": draft.kind,
        "status": draft.status,
        "title": draft.title,
        "confidence": draft.confidence,
        "rationale": draft.rationale,
        "result_id": draft.result_id,
        "created_at": draft.created_at.isoformat() if draft.created_at else None,
    }


def _as_tool_error(exc: McpValidationError) -> McpToolError:
    return McpToolError(exc.key, **exc.params)


class DraftService:
    """Create, list and decide drafts."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = DraftRepository(session)

    async def create(
        self,
        *,
        project_id: str | uuid.UUID,
        kind: str,
        title: str,
        payload: dict[str, Any],
        confidence: Any,
        rationale: str,
        created_by: str | uuid.UUID,
        client_name: str = "",
    ) -> McpDraft:
        """Validate and store a pending draft. The caller has checked project access."""
        try:
            conf = normalise_confidence(confidence)
            validate_draft(kind, payload)
        except McpValidationError as exc:
            raise _as_tool_error(exc) from exc
        draft = McpDraft(
            project_id=uuid.UUID(str(project_id)),
            kind=kind,
            status="pending",
            title=title,
            payload=payload,
            confidence=conf,
            rationale=rationale[:2000],
            client_name=client_name[:200],
            created_by=uuid.UUID(str(created_by)),
        )
        return await self.repo.add(draft)

    async def list(
        self,
        project_id: uuid.UUID | None,
        *,
        project_ids: set[uuid.UUID] | None = None,
        status: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[McpDraft], int]:
        """Drafts of one project, or of the given projects. The caller has checked access."""
        return await self.repo.list_for_project(
            project_id, project_ids=project_ids, status=status, offset=offset, limit=limit
        )

    async def get(self, draft_id: uuid.UUID) -> McpDraft | None:
        """One draft, or ``None``."""
        return await self.repo.get(draft_id)

    async def reject(self, draft: McpDraft, reviewer_id: str) -> McpDraft:
        """Mark a pending draft rejected."""
        validate_transition(draft.status, "rejected")
        draft.status = "rejected"
        draft.reviewed_by = uuid.UUID(str(reviewer_id))
        await self.session.flush()
        return draft

    async def accept(
        self,
        draft: McpDraft,
        reviewer_id: str,
        gateway: Gateway,
        override: dict[str, Any] | None = None,
    ) -> McpDraft:
        """Create the target record as the reviewer, then mark the draft accepted."""
        validate_transition(draft.status, "accepted")
        payload = {**(draft.payload or {}), **(override or {})}
        validate_draft(draft.kind, payload)
        result_id = ""
        if draft.kind == "boq_position":
            body: dict[str, Any] = {
                "boq_id": payload["boq_id"],
                "ordinal": str(payload["ordinal"]),
                "description": str(payload["description"]),
                "unit": str(payload["unit"]),
                "quantity": float(Decimal(str(payload["quantity"]))),
                "unit_rate": str(payload.get("unit_rate") or "0"),
                "classification": payload.get("classification") or {},
                "source": "ai_match",
                "confidence": float(Decimal(draft.confidence)),
                "metadata": {"mcp_draft_id": str(draft.id), "cost_item_code": payload.get("cost_item_code") or ""},
            }
            if payload.get("parent_id"):
                body["parent_id"] = payload["parent_id"]
            created = await gateway.post(f"/api/v1/boq/boqs/{payload['boq_id']}/positions/", body)
            result_id = str((created or {}).get("id", ""))
        elif draft.kind == "rfi":
            body = {
                "project_id": str(draft.project_id),
                "subject": str(payload["subject"]),
                "question": str(payload["question"]),
                "status": "draft",
            }
            for key in ("priority", "discipline"):
                if payload.get(key):
                    body[key] = payload[key]
            created = await gateway.post("/api/v1/rfi/", body)
            result_id = str((created or {}).get("id", ""))
        draft.payload = payload
        draft.status = "accepted"
        draft.reviewed_by = uuid.UUID(str(reviewer_id))
        draft.result_id = result_id
        await self.session.flush()
        return draft

    # ── Entry points for tools, which run outside a request session ──────

    @classmethod
    async def create_with_new_session(cls, **kwargs: Any) -> dict[str, Any]:
        """Create a draft in its own transaction and return its dict view."""
        from app.database import async_session_factory

        async with async_session_factory() as session:
            draft = await cls(session).create(**kwargs)
            await session.commit()
            return draft_to_dict(draft)

    @classmethod
    async def list_with_new_session(
        cls, *, project_id: str, status: str | None, offset: int, limit: int
    ) -> tuple[list[dict[str, Any]], int]:
        """List drafts in a read-only session."""
        from app.database import async_session_factory

        async with async_session_factory() as session:
            rows, total = await cls(session).list(uuid.UUID(project_id), status=status, offset=offset, limit=limit)
            return [draft_to_dict(r) for r in rows], total
