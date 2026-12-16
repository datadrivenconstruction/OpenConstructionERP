"""The tool registry contract: stages, search, extension rules. No database."""

from __future__ import annotations

import pytest

from app.modules.mcp import registry
from app.modules.mcp.registry import META_STAGE, STAGES, register_read_tool, stage_of
from app.modules.mcp.search import SearchDoc, rank, tokenize
from app.modules.mcp.tools import McpTool, ToolOutcome, all_tools, find_tool

READS = 35


def test_catalogue_size_and_unique_names() -> None:
    tools = all_tools()
    names = [t.name for t in tools]
    assert len(names) == len(set(names))
    # Read tools are pinned exactly: adding one means raising this number consciously in the same PR.
    # Proposal tools follow the enabled action specs, so they are compared with those instead of a number.
    from app.modules.erp_chat.actions.registry import all_specs

    assert len([t for t in tools if t.kind != "propose"]) == READS
    assert sorted(t.name for t in tools if t.kind == "propose") == sorted(
        s.tool_name for s in all_specs(available_only=True)
    )


def test_every_tool_has_a_stage_and_every_stage_is_used() -> None:
    stages = {stage_of(t) for t in all_tools()}
    assert stages <= {*STAGES, META_STAGE}
    assert set(STAGES) <= stages


def test_every_write_tool_resolves_to_an_action_spec() -> None:
    from app.modules.erp_chat.actions.registry import get_spec_for_tool

    writers = [t for t in all_tools() if t.kind == "propose"]
    assert writers
    for tool in writers:
        spec = get_spec_for_tool(tool.name)
        assert spec is not None, tool.name
        assert tool.action_type == spec.action_type


def test_quantity_and_price_proposals_require_evidence_but_a_task_does_not() -> None:
    boq = find_tool("propose_add_boq_position")
    task = find_tool("propose_create_task")
    meas = find_tool("propose_measurement")
    assert "evidence" in boq.input_schema["required"]
    assert "evidence" in meas.input_schema["required"]
    assert "evidence" not in task.input_schema["required"]
    assert {"idempotency_key", "method", "evidence"} <= set(task.input_schema["properties"])


async def _noop(session, args, principal) -> ToolOutcome:
    return ToolOutcome(data={}, summary="")


def _read(name: str, **kw) -> McpTool:
    return McpTool(
        name=name, title=name, description="x", input_schema={"type": "object"}, kind="read", handler=_noop, **kw
    )


def test_register_read_tool_refuses_writes_duplicates_and_unknown_stages() -> None:
    with pytest.raises(ValueError, match="writes are ActionSpecs"):
        register_read_tool(
            McpTool(name="x_w", title="x", description="x", input_schema={}, kind="propose", handler=_noop)
        )
    with pytest.raises(ValueError, match="unknown stage"):
        register_read_tool(_read("x_stage", stage="nowhere"))
    tool = register_read_tool(_read("x_dup_probe"))
    try:
        assert register_read_tool(tool) is tool
        with pytest.raises(ValueError, match="duplicate"):
            register_read_tool(_read("x_dup_probe"))
    finally:
        registry._registered.pop("x_dup_probe", None)


def test_parse_stages() -> None:
    assert registry.parse_stages("measure, revise") == ("measure", "revise")
    assert registry.parse_stages("ALL") == STAGES
    assert registry.parse_stages("bogus") is None
    assert registry.parse_stages(None) is None


def test_tokenize_folds_plurals_and_snake_case() -> None:
    assert tokenize("list_measurements Areas") == ["list", "measurement", "area"]


def _top(query: str, n: int = 3) -> list[str]:
    docs = [
        SearchDoc(t.name, t.name, t.title, " ".join(t.keywords), t.description)
        for t in all_tools()
        if t.name not in ("find_tools", "call_tool")
    ]
    return [d.name for d, _ in rank(docs, query, n)]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("measure wall area on a sheet", {"propose_measurement", "get_takeoff_sheet", "list_takeoff_sheets"}),
        ("price for reinforced concrete", {"suggest_cost_items", "search_cost_database"}),
        ("quote scale note text on a drawing", {"search_sheet_text", "get_takeoff_sheet"}),
        ("what happened to my proposals reviewer rejected", {"list_my_proposals", "get_proposal"}),
        ("ifc model quantities per storey", {"get_bim_quantities", "list_bim_models"}),
    ],
)
def test_search_finds_the_right_tool_in_the_top_three(query: str, expected: set[str]) -> None:
    assert expected & set(_top(query))


def test_search_returns_nothing_for_gibberish_and_empty_query() -> None:
    assert _top("zzzqqq") == []
    assert _top("") == []
