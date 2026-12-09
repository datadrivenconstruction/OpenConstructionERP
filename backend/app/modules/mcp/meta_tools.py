# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Tools that are always listed: ``find_tools`` and ``call_tool``.

The server is stateless and answers ``tools/list`` once per client, so a tool that
is not listed cannot be called by name by a model that only knows the list. These
two close that gap: ``find_tools`` ranks every tool the caller may use (BM25) and
returns the schema of each match; ``call_tool`` runs any of them through the same
dispatch path as a direct call. :meth:`McpServer.tools_call` unwraps ``call_tool``
before permission, scope, rate-limit, audit and grounding run, so the inner tool is
what those see.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.mcp.auth import McpPrincipal
from app.modules.mcp.registry import META_STAGE, STAGE_BLURB, STAGES, stage_of
from app.modules.mcp.search import SearchDoc, rank
from app.modules.mcp.tools import McpTool, ToolError, ToolOutcome, _int_arg, _schema, _str_arg, tools_for

FIND_TOOLS = "find_tools"
CALL_TOOL = "call_tool"
META_NAMES = frozenset({FIND_TOOLS, CALL_TOOL})


def _doc(tool: McpTool) -> SearchDoc:
    return SearchDoc(
        key=tool.name,
        name=tool.name,
        title=tool.title,
        keywords=" ".join(tool.keywords),
        description=tool.description,
    )


async def _find_tools(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    query = _str_arg(args, "query", 300) or ""
    stage = _str_arg(args, "stage", 20)
    if stage is not None and stage not in STAGES:
        raise ToolError("invalid_arguments", f"'stage' must be one of {', '.join(STAGES)}.")
    limit = _int_arg(args, "limit", 8, 1, 25)
    allowed = [t for t in tools_for(principal) if t.name not in META_NAMES]
    by_stage = {s: [t for t in allowed if stage_of(t) == s] for s in STAGES}
    overview = [{"stage": s, "tools": len(by_stage[s]), "about": STAGE_BLURB[s]} for s in STAGES]
    pool = by_stage[stage] if stage else allowed
    if query:
        ranked = rank([_doc(t) for t in pool], query, limit)
        lookup = {t.name: t for t in pool}
        hits = [(lookup[d.key], score) for d, score in ranked]
    else:
        hits = [(t, 0.0) for t in pool[:limit]]
    matches = [
        {
            "name": t.name,
            "stage": stage_of(t),
            "kind": t.kind,
            "title": t.title,
            "description": t.description,
            "input_schema": t.input_schema,
            "score": score,
        }
        for t, score in hits
    ]
    return ToolOutcome(
        data={"query": query, "matches": matches, "stages": overview},
        summary=(
            f"{len(matches)} tool(s) found. Call one with call_tool(name, arguments) if it is not in your tool list."
        ),
    )


async def _call_tool_unreachable(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    raise ToolError("invalid_arguments", "call_tool cannot call itself.")


META_TOOLS: tuple[McpTool, ...] = (
    McpTool(
        name=FIND_TOOLS,
        title="Find tools",
        description=(
            "Search the tools you may use by what you need to do (for example 'measure wall area on a sheet' or "
            "'propose a bill position'). Returns names, stages and input schemas. Use it before guessing a tool name."
        ),
        input_schema=_schema(
            {
                "query": {"type": "string", "description": "What you want to do, in plain words."},
                "stage": {"type": "string", "enum": list(STAGES)},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 8},
            },
            [],
        ),
        kind="read",
        handler=_find_tools,
        stage=META_STAGE,
        keywords=("search", "discover", "help", "which tool"),
    ),
    McpTool(
        name=CALL_TOOL,
        title="Call a tool by name",
        description=(
            "Run any tool you found with find_tools that is not in your tool list. Same permissions, limits and "
            "audit as calling it directly. Writes still only create proposals."
        ),
        input_schema=_schema(
            {
                "name": {"type": "string", "description": "Tool name from find_tools."},
                "arguments": {"type": "object", "description": "Arguments for that tool.", "default": {}},
            },
            ["name"],
        ),
        kind="read",
        handler=_call_tool_unreachable,
        stage=META_STAGE,
        annotations={"readOnlyHint": False, "idempotentHint": False},
    ),
)
