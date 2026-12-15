# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Validation rules of the MCP server module (pure)."""

from __future__ import annotations

import pytest

from app.modules.mcp_server.tools import TOOLS
from app.modules.mcp_server.validators import (
    McpValidationError,
    catalogue_faults,
    normalise_confidence,
    validate_draft,
    validate_transition,
)


@pytest.mark.parametrize(("raw", "expected"), [(0, "0.00"), (1, "1.00"), (0.857, "0.86"), ("0.5", "0.50")])
def test_confidence_is_normalised_to_two_decimals(raw, expected) -> None:
    assert normalise_confidence(raw) == expected


@pytest.mark.parametrize("raw", [None, True, -0.01, 1.01, "abc", float("nan")])
def test_confidence_outside_zero_to_one_is_refused(raw) -> None:
    with pytest.raises(McpValidationError) as err:
        normalise_confidence(raw)
    assert err.value.key == "mcp_server.confidence_invalid"


def test_position_draft_needs_the_fields_a_bill_line_needs() -> None:
    with pytest.raises(McpValidationError) as err:
        validate_draft("boq_position", {"boq_id": "x", "ordinal": "01", "description": "Wall"})
    assert err.value.key == "mcp_server.draft_field_missing"
    assert "unit" in err.value.params["fields"]
    assert "quantity" in err.value.params["fields"]


def test_negative_quantity_is_refused() -> None:
    payload = {"boq_id": "x", "ordinal": "01", "description": "Wall", "unit": "m2", "quantity": "-3"}
    with pytest.raises(McpValidationError) as err:
        validate_draft("boq_position", payload)
    assert err.value.key == "mcp_server.number_invalid"


def test_only_three_draft_kinds_exist() -> None:
    with pytest.raises(McpValidationError):
        validate_draft("invoice", {"body": "pay"})
    validate_draft("note", {"body": "Checked 120 lines"})
    validate_draft("rfi", {"subject": "Rebar cover", "question": "Which cover applies to the basement walls?"})


def test_a_draft_is_decided_once() -> None:
    validate_transition("pending", "accepted")
    validate_transition("pending", "rejected")
    for current in ("accepted", "rejected"):
        with pytest.raises(McpValidationError):
            validate_transition(current, "accepted")
    with pytest.raises(McpValidationError):
        validate_transition("pending", "deleted")


def test_shipped_catalogue_breaks_no_rule() -> None:
    assert catalogue_faults(t.as_rule_input() for t in TOOLS) == []


def test_catalogue_rule_catches_a_destructive_writer() -> None:
    bad = {
        "name": "delete_boq",
        "description": "Deletes a bill of quantities and every position under it for good.",
        "permission": "boq.delete",
        "input_schema": {"type": "object", "additionalProperties": False},
        "read_only": False,
        "destructive": True,
    }
    faults = catalogue_faults([bad])
    assert any("not a draft tool" in f for f in faults)
    assert any("destructive" in f for f in faults)


def test_every_writing_tool_is_a_draft_tool() -> None:
    writers = [t.name for t in TOOLS if not t.read_only]
    assert writers == ["suggest_boq_position", "draft_rfi", "draft_note"]
    for tool in TOOLS:
        if not tool.read_only:
            assert "mcp_server.draft" in tool.permissions
            assert "confidence" in tool.input_schema["required"]
