# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read tools for the cost database: one item by id, and ranked suggestions for a bill line."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.mcp.auth import McpPrincipal
from app.modules.mcp.registry import register_read_tool
from app.modules.mcp.tools import McpTool, ToolError, ToolOutcome, _int_arg, _money, _schema, _str_arg, _uuid_arg

_PERMS = ("costs.read",)
_MODS = ("oe_costs",)


def _item_row(item: Any) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "code": item.code,
        "description": item.description or "",
        "unit": item.unit or "",
        "rate": _money(item.rate),
        "currency": getattr(item, "currency", "") or "",
        "source": getattr(item, "source", "") or "",
        "region": getattr(item, "region", "") or "",
    }


async def _get_item(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.costs.models import CostItem

    item = await session.get(CostItem, _uuid_arg(args, "item_id"))
    if item is None:
        raise ToolError("cost_item_not_found", "Cost item not found.")
    row = _item_row(item)
    return ToolOutcome(
        data={"item": row},
        summary=f"{row['code']}: {row['description'][:80]}".strip(),
    )


async def _suggest(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.costs.repository import CostItemRepository

    description = _str_arg(args, "description", 300)
    if not description:
        raise ToolError("invalid_arguments", "'description' is required.")
    unit = _str_arg(args, "unit", 20)
    region = _str_arg(args, "region", 40)
    limit = _int_arg(args, "limit", 8, 1, 20)
    items, _total, _more = await CostItemRepository(session).search(
        q=description, unit=unit, region=region, limit=limit, skip_count=True
    )
    rows = [_item_row(i) for i in items]
    return ToolOutcome(
        data={"description": description, "unit": unit, "candidates": rows},
        summary=f"{len(rows)} candidate cost item(s). Cite the one you use as cost_item evidence and use its rate as given.",
    )


register_read_tool(
    McpTool(
        name="get_cost_item",
        title="Get a cost item",
        description="One cost database item by id: code, description, unit, rate, currency, source and region.",
        input_schema=_schema({"item_id": {"type": "string", "format": "uuid"}}, ["item_id"]),
        kind="read",
        handler=_get_item,
        permissions=_PERMS,
        modules=_MODS,
        stage="revise",
        keywords=("price", "rate", "lookup"),
    )
)
register_read_tool(
    McpTool(
        name="suggest_cost_items",
        title="Suggest cost items for a line",
        description=(
            "Candidate cost items for a bill line described in words, optionally restricted to its unit and a "
            "region. Rates are exactly as stored; a proposal that uses one must cite it as evidence."
        ),
        input_schema=_schema(
            {
                "description": {
                    "type": "string",
                    "description": "The work item, e.g. 'reinforced concrete wall C30/37'.",
                },
                "unit": {"type": "string", "description": "Required unit, e.g. m3."},
                "region": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            ["description"],
        ),
        kind="read",
        handler=_suggest,
        permissions=_PERMS,
        modules=_MODS,
        stage="revise",
        keywords=("price match", "rate", "unit price", "pricing"),
    )
)
