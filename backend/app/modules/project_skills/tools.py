# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The four project-rule tools every agent may call, and the one function behind them.

``run_skill_tool`` is shared by the agent tool registry, the document
controller and the MCP server, so an answer reads the same everywhere. Each
tool asks the registered rule providers; when none answers, the result is
``{"status": "not_configured"}`` with a plain message, never an error.

All four are read-only. The agent versions take the project and the user from
the runner's trusted ``__agent_context__`` and re-check project access.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.core.project_skills import (
    OP_CHECK_COMPLETENESS,
    OP_CHECK_NAME,
    OP_FIND_NORM,
    OP_RULES,
    call_skill_providers,
)
from app.modules.project_skills import logic

TOOL_CHECK_NAME = "check_document_name"
TOOL_COMPLETENESS = "check_package_completeness"
TOOL_FIND_NORM = "find_norm"
TOOL_LIST_RULES = "list_project_rules"
SKILL_TOOLS = (TOOL_CHECK_NAME, TOOL_COMPLETENESS, TOOL_FIND_NORM, TOOL_LIST_RULES)

_NOT_CONFIGURED = {
    TOOL_CHECK_NAME: "No naming rule is configured for this project.",
    TOOL_COMPLETENESS: "No required sheet set or package completeness check is configured for this project.",
    TOOL_FIND_NORM: "No norms registry or norms skill answered for this project.",
    TOOL_LIST_RULES: "This project has no rules (project skills) yet.",
}


def _not_configured(tool: str) -> dict[str, Any]:
    return {"status": "not_configured", "message": _NOT_CONFIGURED[tool]}


def _sources(answers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for a in answers:
        out.extend(a.get("sources") or [{"kind": "provider", "id": a.get("provider")}])
    return out


async def run_skill_tool(session: Any, project_id: uuid.UUID, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute one project-rule tool for ``project_id``; the caller has checked access."""
    if tool == TOOL_CHECK_NAME:
        name = str(args.get("name") or "").strip()
        if not name:
            return {"status": "invalid_arguments", "message": "'name' is required."}
        req = {"name": name, "folder_id": args.get("folder_id"), "parts": args.get("parts") or {}}
        answers = [
            a for a in await call_skill_providers(session, project_id, OP_CHECK_NAME, req) if a.get("configured", True)
        ]
        if not answers:
            return _not_configured(tool)
        suggestion = next((a["suggestion"] for a in answers if a.get("suggestion")), None)
        return {
            "status": "checked",
            "name": name,
            "ok": all(a.get("ok") for a in answers),
            "violations": [{**v, "provider": a["provider"]} for a in answers for v in a.get("violations") or []],
            "suggestion": suggestion,
            "sources": _sources(answers),
        }
    if tool == TOOL_COMPLETENESS:
        req = {k: args[k] for k in ("package_id", "container_ids", "sheet_numbers") if args.get(k) is not None}
        answers = [
            a
            for a in await call_skill_providers(session, project_id, OP_CHECK_COMPLETENESS, req)
            if a.get("configured", True)
        ]
        if not answers:
            return _not_configured(tool)
        missing: list[str] = []
        for a in answers:
            missing.extend(m for m in a.get("missing") or [] if m not in missing)
        return {
            "status": "checked",
            "complete": all(a.get("complete") for a in answers),
            "missing": missing,
            "expected": max(int(a.get("expected") or 0) for a in answers),
            "results": answers,
            "sources": _sources(answers),
        }
    if tool == TOOL_FIND_NORM:
        query = str(args.get("query") or "").strip()
        limit = max(1, min(int(args.get("limit") or 10), 50))
        answers = await call_skill_providers(session, project_id, OP_FIND_NORM, {"query": query, "limit": limit})
        norms = [{**n, "provider": a["provider"]} for a in answers for n in a.get("norms") or []]
        if not norms:
            return _not_configured(tool)
        return {"status": "found", "norms": norms[:limit]}
    if tool == TOOL_LIST_RULES:
        from app.modules.project_skills.service import ProjectSkillService

        skills = await ProjectSkillService(session).entries(project_id)
        key = str(args.get("key") or "").strip()
        if key:
            skills = [s for s in skills if s["key"] == key]
        elif args.get("query"):
            skills = logic.rank_skills(skills, str(args["query"]))
        live = await call_skill_providers(session, project_id, OP_RULES, {"key": key or None})
        live_rules = [{**r, "provider": a["provider"]} for a in live for r in a.get("rules") or []]
        if not skills and not live_rules:
            return _not_configured(tool)
        return {
            "status": "found",
            "rules": [
                {
                    "key": s["key"],
                    "kind": s["kind"],
                    "title": s["title"],
                    "version": s["version"],
                    "text": logic.skill_text(s),
                }
                for s in skills[:20]
            ],
            "live_rules": live_rules[:20],
        }
    return {"status": "unknown_tool", "message": tool}


# ── Agent tool registry adapters ────────────────────────────────────────────


def _session_factory() -> Any:
    from app.database import async_session_factory

    return async_session_factory()


async def _agent_call(tool: str, kwargs: dict[str, Any]) -> dict[str, Any]:
    from app.modules.ai_agents.agents._access import assert_user_can_access_project, coerce_user_id

    context = kwargs.pop("__agent_context__", None) or {}
    user_id = coerce_user_id(context)
    try:
        project_id = uuid.UUID(str(context.get("project_id")))
    except (TypeError, ValueError):
        return {"status": "no_project", "message": "Run the agent inside a project to use project rules."}
    async with _session_factory() as session:
        if user_id is None or not await assert_user_can_access_project(session, project_id, user_id):
            return {"status": "unavailable", "message": "Project not found or not accessible."}
        return await run_skill_tool(session, project_id, tool, kwargs)


def _adapter(tool: str) -> Any:
    async def run(**kwargs: Any) -> dict[str, Any]:
        return await _agent_call(tool, kwargs)

    run.__name__ = f"tool_{tool}"
    return run


TOOL_SPECS: dict[str, tuple[str, dict[str, Any]]] = {
    TOOL_CHECK_NAME: (
        "Check a document or container name against this project's naming rule. Read-only. Returns the "
        "failing fields and a suggested name, or status not_configured.",
        {
            "type": "object",
            "properties": {"name": {"type": "string"}, "folder_id": {"type": "string"}},
            "required": ["name"],
        },
    ),
    TOOL_COMPLETENESS: (
        "Check whether a package or sheet set holds every required sheet. Read-only. Returns the missing sheet "
        "numbers, or status not_configured.",
        {
            "type": "object",
            "properties": {
                "package_id": {"type": "string"},
                "sheet_numbers": {"type": "array", "items": {"type": "string"}},
            },
        },
    ),
    TOOL_FIND_NORM: (
        "Find a standard or norm that applies to this project (code, title, clause, edition). Read-only.",
        {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
            "required": ["query"],
        },
    ),
    TOOL_LIST_RULES: (
        "List this project's rules (project skills): naming, status codes, sheet sets, approval stages, "
        "procedures, house style. Pass key for one rule in full, or query to rank by relevance. Read-only.",
        {"type": "object", "properties": {"key": {"type": "string"}, "query": {"type": "string"}}},
    ),
}


def register_skill_tools() -> None:
    """Put the four tools in the agent registry and make them available to every agent."""
    from app.modules.ai_agents.base import FunctionTool, global_tool_registry, register_always_available_tool

    for name, (description, schema) in TOOL_SPECS.items():
        global_tool_registry.register(FunctionTool(name, description, schema, _adapter(name)))
        register_always_available_tool(name)
