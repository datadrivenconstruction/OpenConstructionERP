# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Rule providers this module registers itself.

* ``project_skills`` answers from the project's own stored skills: a naming
  rule, a required sheet set (compared with the codes of the project's CDE
  containers), status codes and listed norms.
* ``cde_numbering`` asks whatever container code checker is registered in
  :mod:`app.core.cde_naming` (the design management numbering scheme today),
  so a name the CDE would refuse is reported before anyone tries to save it.

Other modules (naming scheme per folder, sheet set completeness, norms
registry) register their own provider with
:func:`app.core.project_skills.register_skill_provider`; nothing here imports
them.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select

from app.core.project_skills import (
    OP_CHECK_COMPLETENESS,
    OP_CHECK_NAME,
    OP_FIND_NORM,
    register_skill_provider,
)
from app.modules.project_skills import logic


def _source(skill: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "project_skill", "id": skill["id"], "key": skill["key"], "version": skill["version"]}


async def _container_codes(session: Any, project_id: uuid.UUID) -> list[str]:
    from app.modules.cde.models import DocumentContainer

    stmt = select(DocumentContainer.container_code).where(
        DocumentContainer.project_id == project_id, DocumentContainer.cde_state != "archived"
    )
    return [str(c) for c in (await session.execute(stmt)).scalars().all() if c]


async def stored_skills_provider(
    session: Any, project_id: uuid.UUID, op: str, args: dict[str, Any]
) -> dict[str, Any] | None:
    """Answer from the project's own skills; ``None`` when no skill covers ``op``."""
    from app.modules.project_skills.service import ProjectSkillService

    service = ProjectSkillService(session)
    if op == OP_CHECK_NAME:
        skill = await service.skill_of_kind(project_id, "naming")
        name = str(args.get("name") or "")
        if skill is None or not name:
            return None
        result = logic.check_name(skill["rule"], name)
        if not result.get("configured"):
            return None
        return {**result, "rule_key": skill["key"], "sources": [_source(skill)]}
    if op == OP_CHECK_COMPLETENESS:
        skill = await service.skill_of_kind(project_id, "sheet_set")
        if skill is None:
            return None
        sheets = args.get("sheet_numbers")
        if not isinstance(sheets, list):
            sheets = await _container_codes(session, project_id)
        result = logic.check_sheets(skill["rule"], [str(s) for s in sheets])
        if not result.get("configured"):
            return None
        return {**result, "rule_key": skill["key"], "sources": [_source(skill)]}
    if op == OP_FIND_NORM:
        skills = [s for s in await service.entries(project_id) if s["kind"] == "norms"]
        norms = logic.find_norms(skills, str(args.get("query") or ""), int(args.get("limit") or 10))
        return {"norms": norms} if norms else None
    return None


async def cde_numbering_provider(
    session: Any, project_id: uuid.UUID, op: str, args: dict[str, Any]
) -> dict[str, Any] | None:
    """Report what the registered CDE container code checkers say about a name."""
    if op != OP_CHECK_NAME or not args.get("name"):
        return None
    from app.core import cde_naming

    if not getattr(cde_naming, "_CHECKERS", None):
        return None
    name = str(args["name"])
    parts = {"container_code": name, **{k: v for k, v in (args.get("parts") or {}).items() if isinstance(k, str)}}
    try:
        await cde_naming.check_container_code(session, project_id, name, parts)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return {"ok": False, "configured": True, "violations": list(detail.get("violations") or [])}
    # A pass may only mean the project pins no scheme, so it is no evidence either way.
    return None


def register_builtin_providers() -> None:
    """Idempotent: registering again replaces by name."""
    register_skill_provider("project_skills", stored_skills_provider)
    register_skill_provider("cde_numbering", cde_numbering_provider)
