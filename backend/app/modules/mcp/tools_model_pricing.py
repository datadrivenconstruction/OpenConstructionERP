# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read tool: price class-to-rate mappings over a BIM model without proposing anything.

The agent iterates here (which classes are still unmapped, which lines fail on unit or currency) and then sends the
same mappings, with the returned ``input_hash``, to ``propose_boq_from_model``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.mcp.auth import McpPrincipal
from app.modules.mcp.registry import register_read_tool
from app.modules.mcp.tools import McpTool, ToolError, ToolOutcome, _schema, _uuid_arg, require_project

_LISTED_IDS = 20


def _compact(line: dict[str, Any]) -> dict[str, Any]:
    p = line["provenance"]
    row = p.get("cost_row") or {}
    return {
        "code": line["code"],
        "unit": line["unit"],
        "quantity": line["quantity"],
        "unit_rate": line["unit_rate"],
        "total": line["total"],
        "status": line["status"],
        "flags": line["flags"],
        "element_count": p["element_count"],
        "element_ids": p["element_ids"][:_LISTED_IDS],
        "cost_item": {k: row.get(k) for k in ("cost_item_id", "code", "unit", "rate", "currency", "database")}
        if row
        else None,
        "rule_version": p["rule"]["version"],
    }


async def _preview(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.design import model_pricing as mp
    from app.modules.design.mcp_pricing import load_inputs, project_currency
    from app.modules.erp_chat.actions.base import ActionNotFoundError

    project_id = _uuid_arg(args, "project_id")
    model_id = _uuid_arg(args, "model_id")
    project = await require_project(session, project_id, principal)
    try:
        mappings = mp.validate_mappings(args.get("mappings"))
    except mp.MappingError as exc:
        raise ToolError("invalid_arguments", str(exc)[:500]) from None
    try:
        elements, prices = await load_inputs(session, project, model_id, mappings)
    except ActionNotFoundError:
        raise ToolError("model_not_found", "Model not found in this project.") from None
    res = mp.price(elements, mappings, prices, currency=project_currency(project), model_id=str(model_id))
    t = res["totals"]
    data = {
        "project_id": str(project_id),
        "model_id": str(model_id),
        "engine": res["engine"],
        "input_hash": res["input_hash"],
        "output_hash": res["output_hash"],
        "currency": res["currency"],
        "totals": t,
        "coverage": res["coverage"],
        "unclaimed_by_class": res["unclaimed_by_class"],
        "lines": [_compact(ln) for ln in res["lines"]],
    }
    summary = (
        f"{t['lines']} line(s), {t['priced_lines']} priced, total {t['total']} {res['currency']}. "
        f"Unmapped classes are in unclaimed_by_class. Send these mappings with input_hash to propose_boq_from_model."
    )
    return ToolOutcome(data=data, summary=summary, project_id=str(project_id))


register_read_tool(
    McpTool(
        name="preview_boq_from_model",
        title="Preview bill lines from a model",
        description=(
            "Price class-to-rate mappings over a BIM model and return the lines, the total, element coverage and "
            "the element classes no mapping covers. Quantities come from the model and rates from the cost rows; "
            "nothing is stored. Same mapping format as propose_boq_from_model."
        ),
        input_schema=_schema(
            {
                "project_id": {"type": "string", "format": "uuid"},
                "model_id": {"type": "string", "format": "uuid"},
                "mappings": {"type": "array", "minItems": 1, "items": {"type": "object"}},
            },
            ["project_id", "model_id", "mappings"],
        ),
        kind="read",
        handler=_preview,
        permissions=("bim.read", "costs.read"),
        modules=("oe_bim_hub", "oe_costs"),
        stage="revise",
        keywords=("price model", "quantities", "estimate from model", "mapping", "boq from bim"),
    )
)
