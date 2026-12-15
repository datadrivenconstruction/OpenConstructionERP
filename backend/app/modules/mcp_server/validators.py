# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""MCP server validation rules (pure, DB-free).

Rules:
    * A suggestion carries a confidence between 0 and 1. An agent that cannot
      say how sure it is does not get to write anything (principle 7).
    * Only three kinds of draft exist (boq_position, rfi, note), each with the
      fields its target needs. Nothing else can be written through MCP.
    * A draft moves pending -> accepted or pending -> rejected, once.
    * The tool catalogue itself is checked: every tool names the permission it
      needs, documents itself, rejects unknown arguments, and every writing tool
      is a non-destructive draft tool.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

DRAFT_KINDS: frozenset[str] = frozenset({"boq_position", "rfi", "note"})
DRAFT_STATUSES: frozenset[str] = frozenset({"pending", "accepted", "rejected"})
WRITE_TOOL_PREFIXES: tuple[str, ...] = ("suggest_", "draft_")

_REQUIRED: dict[str, tuple[str, ...]] = {
    "boq_position": ("boq_id", "ordinal", "description", "unit", "quantity"),
    "rfi": ("subject", "question"),
    "note": ("body",),
}


class McpValidationError(ValueError):
    """A rule was broken. ``key`` is a message key under ``mcp_server.*``."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


def normalise_confidence(value: Any) -> str:
    """Return the confidence as a decimal string in [0, 1], or raise."""
    if value is None or isinstance(value, bool):
        raise McpValidationError("mcp_server.confidence_invalid")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise McpValidationError("mcp_server.confidence_invalid") from exc
    if not number.is_finite() or number < 0 or number > 1:
        raise McpValidationError("mcp_server.confidence_invalid")
    return format(number.quantize(Decimal("0.01")), "f")


def validate_draft(kind: str, payload: Mapping[str, Any]) -> None:
    """Check a draft's kind and the fields its target record needs."""
    if kind not in DRAFT_KINDS:
        raise McpValidationError("mcp_server.draft_kind_unknown", kind=kind)
    missing = [f for f in _REQUIRED[kind] if payload.get(f) in (None, "")]
    if missing:
        raise McpValidationError("mcp_server.draft_field_missing", fields=", ".join(missing))
    if kind == "boq_position":
        for field in ("quantity", "unit_rate"):
            raw = payload.get(field)
            if raw is None:
                continue
            try:
                number = Decimal(str(raw))
            except (InvalidOperation, ValueError) as exc:
                raise McpValidationError("mcp_server.number_invalid", field=field) from exc
            if not number.is_finite() or number < 0:
                raise McpValidationError("mcp_server.number_invalid", field=field)


def validate_transition(current: str, target: str) -> None:
    """A draft is decided once: pending -> accepted | rejected."""
    if current != "pending" or target not in {"accepted", "rejected"}:
        raise McpValidationError("mcp_server.draft_already_decided", status=current)


def catalogue_faults(tools: Iterable[Mapping[str, Any]]) -> list[str]:
    """Return every rule the tool catalogue breaks (empty list = clean)."""
    faults: list[str] = []
    seen: set[str] = set()
    for tool in tools:
        name = str(tool.get("name", ""))
        if name in seen:
            faults.append(f"{name}: duplicate name")
        seen.add(name)
        if not tool.get("permission"):
            faults.append(f"{name}: no permission")
        if len(str(tool.get("description", ""))) < 40:
            faults.append(f"{name}: description too short")
        schema = tool.get("input_schema") or {}
        if schema.get("type") != "object" or schema.get("additionalProperties") is not False:
            faults.append(f"{name}: input schema must be a closed object")
        writes = not tool.get("read_only", True)
        if writes and not name.startswith(WRITE_TOOL_PREFIXES):
            faults.append(f"{name}: writing tool is not a draft tool")
        if writes and tool.get("destructive", False):
            faults.append(f"{name}: writing tool is destructive")
    return faults
