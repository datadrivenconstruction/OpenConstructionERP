# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The extension point for MCP tools: stages, and how another module adds a tool.

Contract (kept small on purpose, enforced by ``tests/modules/mcp/test_tool_contract.py``):

* a **read tool** is a plain async handler ``(session, args, principal) -> ToolOutcome``
  registered with :func:`register_read_tool`. It reads under the caller's rights, calls
  :func:`app.modules.mcp.tools.require_project` for any project it touches, and returns
  numbers only as values that exist in its ``data`` (the grounding check at dispatch
  rejects a summary that states a number the data does not contain);
* a **write** is never a tool of its own. A module that wants an agent to change something
  registers an ``ActionSpec`` with :func:`app.modules.erp_chat.actions.registry.register_spec`;
  the ``propose_*`` tool, the proposal row, the review gate, apply, undo and audit all come
  from that one path. Set ``mcp_stage`` on the spec to place it in a stage (default: by the
  prefix of its action type, see :data:`ACTION_STAGE_BY_PREFIX`);
* to have a module's tools loaded, add its dotted name to :data:`TOOL_MODULES`. The module
  calls ``register_read_tool`` at import time.

Stages give an agent a short ``tools/list`` instead of every schema at once:

``setup``    orient: projects, rules, documents, validation
``measure``  takeoff: sheets, scales, measurements, evidence
``revise``   BOQ, prices, BIM quantities, schedule
``handoff``  review state, exports, issues for people

``find_tools`` (always listed) ranks every allowed tool by BM25 and ``call_tool`` runs any of
them through the same permission, scope, rate-limit, audit and grounding path as a direct call.
"""

from __future__ import annotations

import importlib
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.modules.mcp.tools import McpTool

logger = logging.getLogger(__name__)

STAGES: tuple[str, ...] = ("setup", "measure", "revise", "handoff")
META_STAGE = "meta"
DEFAULT_STAGES: tuple[str, ...] = ("setup",)
STAGE_BLURB: dict[str, str] = {
    "setup": "Orient: projects, project rules, documents, validation findings.",
    "measure": "Takeoff: sheets, scales, measurements, with evidence.",
    "revise": "Bill of quantities, cost database, BIM quantities, schedule.",
    "handoff": "Review status of your proposals, exports, issues for people.",
}

# Tools written before stages existed, by name.
_STAGE_BY_NAME: dict[str, str] = {
    "list_projects": "setup",
    "get_project_summary": "setup",
    "get_validation_results": "setup",
    "get_site_issues_summary": "setup",
    "list_documents": "setup",
    "get_risk_register": "setup",
    "list_project_rules": "setup",
    "check_document_name": "setup",
    "check_package_completeness": "setup",
    "find_norm": "setup",
    "get_boq": "revise",
    "search_cost_database": "revise",
    "get_schedule": "revise",
}

# A proposal tool lands in the stage of the module its action type belongs to.
ACTION_STAGE_BY_PREFIX: dict[str, str] = {
    "takeoff": "measure",
    "boq": "revise",
    "schedule": "revise",
    "bim": "revise",
}
_DEFAULT_PROPOSAL_STAGE = "handoff"

# Modules whose import registers read tools. Add a line here to ship tools from another lane.
TOOL_MODULES: tuple[str, ...] = (
    "app.modules.mcp.tools_takeoff",
    "app.modules.mcp.tools_boq",
    "app.modules.mcp.tools_costs",
    "app.modules.mcp.tools_bim",
    "app.modules.mcp.tools_schedule",
    "app.modules.mcp.tools_handoff",
    "app.modules.mcp.tools_model_pricing",
    "app.modules.mcp.tools_commercial",
)

_registered: dict[str, McpTool] = {}
_modules_loaded = False


def register_read_tool(tool: McpTool) -> McpTool:
    """Add a read tool. Raises ``ValueError`` for a write kind, a duplicate name or an unknown stage."""
    if tool.kind != "read":
        raise ValueError(f"{tool.name}: only read tools are registered directly; writes are ActionSpecs")
    if tool.stage and tool.stage not in STAGES:
        raise ValueError(f"{tool.name}: unknown stage {tool.stage!r}")
    existing = _registered.get(tool.name)
    if existing is not None and existing is not tool:
        raise ValueError(f"duplicate tool name {tool.name}")
    _registered[tool.name] = tool
    return tool


def registered_tools() -> list[McpTool]:
    """Tools added through :func:`register_read_tool`, loading :data:`TOOL_MODULES` on first use."""
    global _modules_loaded
    if not _modules_loaded:
        _modules_loaded = True
        for dotted in TOOL_MODULES:
            try:
                importlib.import_module(dotted)
            except ModuleNotFoundError as exc:
                if exc.name != dotted:
                    raise
                logger.debug("mcp: tool module %s not present", dotted)
    return list(_registered.values())


def stage_of(tool: McpTool) -> str:
    """The stage a tool is listed under."""
    if tool.stage:
        return tool.stage
    if tool.name in _STAGE_BY_NAME:
        return _STAGE_BY_NAME[tool.name]
    if tool.kind == "propose":
        from app.modules.erp_chat.actions.registry import get_spec_for_tool

        spec = get_spec_for_tool(tool.name)
        if spec is not None:
            declared = getattr(spec, "mcp_stage", "")
            if declared:
                return str(declared)
            return ACTION_STAGE_BY_PREFIX.get(spec.action_type.split(".", 1)[0], _DEFAULT_PROPOSAL_STAGE)
        return _DEFAULT_PROPOSAL_STAGE
    return "setup"


def parse_stages(raw: str | None) -> tuple[str, ...] | None:
    """``"measure,revise"`` or ``"all"`` to a stage tuple; None when nothing usable was given."""
    if not raw:
        return None
    parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    if "all" in parts:
        return STAGES
    chosen = tuple(s for s in STAGES if s in parts)
    return chosen or None
