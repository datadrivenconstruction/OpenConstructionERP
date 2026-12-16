# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A rule's definition: its shape, validation, condition evaluation and action rendering.

Pure functions only (no database), so the builder UI, the dry run and the live run all agree on
what a rule means. A definition is::

    {
      "trigger": {"type": "manual" | "schedule" | "event", "cron": "0 7 * * 1-5", "event": "rfi.updated"},
      "source": "rfis",
      "match": "all" | "any",
      "conditions": [{"field": "days_overdue", "op": "gt", "value": 0}, ...],
      "actions": [{"tool": "propose_create_task", "args": {"title": "Chase {{rfi_number}}", ...}}]
    }

Action arguments are text templates; ``{{field}}`` is replaced with the matched record's value.
Only fields of the rule's own source can be referenced, so a rule cannot pull data its source
(and therefore its read permission) does not cover.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.agent_rules.sources import SOURCES, Source, event_names, to_date, to_number

TRIGGER_TYPES = ("manual", "schedule", "event")
MATCH_MODES = ("all", "any")
OPERATORS: dict[str, tuple[str, ...]] = {
    # operator -> the field types it applies to
    "eq": ("text", "number", "date", "bool"),
    "ne": ("text", "number", "date", "bool"),
    "gt": ("number", "date"),
    "gte": ("number", "date"),
    "lt": ("number", "date"),
    "lte": ("number", "date"),
    "contains": ("text",),
    "not_contains": ("text",),
    "in": ("text",),
    "not_in": ("text",),
    "is_empty": ("text", "number", "date"),
    "is_not_empty": ("text", "number", "date"),
    "is_true": ("bool",),
    "is_false": ("bool",),
}
NO_VALUE_OPS = frozenset({"is_empty", "is_not_empty", "is_true", "is_false"})

# The proposal tools a rule may use. Each is an existing action spec; the rule can only ever propose.
ACTION_TOOLS: dict[str, dict[str, Any]] = {
    "propose_create_task": {
        "label": "Create a task",
        "fields": ("title", "description", "priority", "due_date", "assignee"),
        "required": ("title",),
    },
    "propose_create_risk": {
        "label": "Raise a risk",
        "fields": (
            "title",
            "description",
            "category",
            "probability",
            "impact_severity",
            "impact_cost",
            "impact_schedule_days",
            "owner",
        ),
        "required": ("title",),
    },
    "propose_create_rfi": {
        "label": "Draft an RFI",
        "fields": ("subject", "question", "priority", "response_due_date", "assignee"),
        "required": ("subject", "question"),
    },
    "propose_update_boq_position": {
        "label": "Update the BOQ line",
        "fields": ("position_id", "unit_rate", "quantity", "description"),
        "required": ("position_id",),
        "sources": ("boq_lines",),
    },
}
MAX_CONDITIONS = 12
MAX_ACTIONS = 4
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
# Fields every record carries, usable in templates regardless of source.
COMMON_FIELDS = ("id", "label", "link")


class Trigger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = "manual"
    cron: str | None = Field(default=None, max_length=64)
    event: str | None = Field(default=None, max_length=64)


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1, max_length=48)
    op: str
    value: Any = None


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    args: dict[str, Any] = Field(default_factory=dict)

    @field_validator("args")
    @classmethod
    def _flat(cls, v: dict[str, Any]) -> dict[str, Any]:
        for key, val in v.items():
            if not isinstance(val, str | int | float | bool) and val is not None:
                raise ValueError(f"argument '{key}' must be a plain value")
            if isinstance(val, str) and len(val) > 5000:
                raise ValueError(f"argument '{key}' is too long")
        return v


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trigger: Trigger = Field(default_factory=Trigger)
    source: str
    match: str = "all"
    conditions: list[Condition] = Field(default_factory=list, max_length=MAX_CONDITIONS)
    actions: list[Action] = Field(min_length=1, max_length=MAX_ACTIONS)


@dataclass(slots=True)
class Problem:
    path: str
    code: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "code": self.code, "message": self.message}


def validate_definition(raw: Any) -> tuple[Definition | None, list[Problem]]:
    """Parse and check a definition; returns every problem found, not just the first."""
    try:
        d = Definition.model_validate(raw)
    except Exception as exc:  # pydantic ValidationError
        errors = getattr(exc, "errors", None)
        if callable(errors):
            return None, [
                Problem(".".join(str(p) for p in e.get("loc", ())), "invalid", str(e.get("msg", ""))) for e in errors()
            ]
        return None, [Problem("", "invalid", str(exc))]
    problems: list[Problem] = []
    source = SOURCES.get(d.source)
    if source is None:
        problems.append(Problem("source", "unknown_source", f"Unknown data source '{d.source}'."))
    if d.match not in MATCH_MODES:
        problems.append(Problem("match", "invalid", "match must be 'all' or 'any'."))
    _check_trigger(d.trigger, source, problems)
    if source is not None:
        for i, cond in enumerate(d.conditions):
            _check_condition(i, cond, source, problems)
        for i, action in enumerate(d.actions):
            _check_action(i, action, source, problems)
    return (d if not problems else None), problems


def _check_trigger(t: Trigger, source: Source | None, problems: list[Problem]) -> None:
    if t.type not in TRIGGER_TYPES:
        problems.append(Problem("trigger.type", "invalid", "Trigger must be manual, schedule or event."))
        return
    if t.type == "schedule":
        from app.modules.reporting.cron import CronParseError, next_occurrence

        try:
            from datetime import UTC, datetime

            next_occurrence(t.cron or "", datetime.now(UTC))
        except (CronParseError, ValueError, TypeError):
            problems.append(
                Problem("trigger.cron", "invalid_cron", "Give a five-field cron schedule, e.g. '0 7 * * 1-5'.")
            )
    if t.type == "event":
        known = event_names()
        if t.event not in known:
            problems.append(Problem("trigger.event", "unknown_event", f"Unknown event '{t.event}'."))
        elif source is not None and known[t.event] != source.key:
            problems.append(
                Problem("trigger.event", "event_source_mismatch", f"'{t.event}' does not refresh {source.label}.")
            )


def _check_condition(i: int, c: Condition, source: Source, problems: list[Problem]) -> None:
    path = f"conditions.{i}"
    fdef = source.field(c.field)
    if fdef is None:
        problems.append(Problem(f"{path}.field", "unknown_field", f"{source.label} have no field '{c.field}'."))
        return
    allowed = OPERATORS.get(c.op)
    if allowed is None or fdef.type not in allowed:
        problems.append(Problem(f"{path}.op", "invalid_operator", f"'{c.op}' does not apply to a {fdef.type} field."))
        return
    if c.op in NO_VALUE_OPS:
        return
    if c.op in ("in", "not_in"):
        if not isinstance(c.value, list) or not c.value or not all(isinstance(v, str) for v in c.value):
            problems.append(Problem(f"{path}.value", "invalid_value", "Give a list of values."))
        return
    if fdef.type == "number" and to_number(c.value) is None:
        problems.append(Problem(f"{path}.value", "invalid_value", "Give a number."))
    elif fdef.type == "date" and resolve_date(c.value, datetime.now(UTC).date()) is None:
        problems.append(Problem(f"{path}.value", "invalid_value", "Give a date (YYYY-MM-DD) or 'today+N' / 'today-N'."))
    elif fdef.type == "bool" and not isinstance(c.value, bool):
        problems.append(Problem(f"{path}.value", "invalid_value", "Give true or false."))
    elif fdef.type == "text" and not isinstance(c.value, str):
        problems.append(Problem(f"{path}.value", "invalid_value", "Give a text value."))


def _check_action(i: int, a: Action, source: Source, problems: list[Problem]) -> None:
    path = f"actions.{i}"
    spec = ACTION_TOOLS.get(a.tool)
    if spec is None:
        problems.append(Problem(f"{path}.tool", "unknown_action", f"'{a.tool}' is not an action a rule can propose."))
        return
    only = spec.get("sources")
    if only and source.key not in only:
        problems.append(Problem(f"{path}.tool", "action_source_mismatch", f"{spec['label']} needs a {only[0]} rule."))
    for key in a.args:
        if key not in spec["fields"]:
            problems.append(Problem(f"{path}.args.{key}", "unknown_argument", f"{spec['label']} has no '{key}'."))
    for key in spec["required"]:
        if not str(a.args.get(key) or "").strip():
            problems.append(Problem(f"{path}.args.{key}", "required", f"'{key}' is required."))
    allowed = {f.key for f in source.fields} | set(COMMON_FIELDS)
    for key, val in a.args.items():
        if isinstance(val, str):
            for name in _PLACEHOLDER.findall(val):
                if name not in allowed:
                    problems.append(
                        Problem(
                            f"{path}.args.{key}",
                            "unknown_placeholder",
                            f"{{{{{name}}}}} is not a field of {source.label}.",
                        )
                    )


# ── evaluation ──────────────────────────────────────────────────────────────


def resolve_date(value: Any, today: date) -> date | None:
    from datetime import timedelta

    if isinstance(value, str) and value.strip().lower().startswith("today"):
        m = re.fullmatch(r"\s*today\s*(?:([+-])\s*(\d{1,4}))?\s*", value.lower())
        if not m:
            return None
        n = int(m.group(2) or 0)
        return today + timedelta(days=-n if m.group(1) == "-" else n)
    return to_date(value)


def _compare(op: str, left: Any, right: Any) -> bool:
    if left is None or right is None:
        return op == "ne" and left != right
    return {
        "eq": left == right,
        "ne": left != right,
        "gt": left > right,
        "gte": left >= right,
        "lt": left < right,
        "lte": left <= right,
    }[op]


def condition_holds(cond: Condition, ftype: str, value: Any, today: date) -> bool:
    """Evaluate one condition against a record value. A missing value never satisfies an ordering."""
    op = cond.op
    if op == "is_empty":
        return value is None or (isinstance(value, str) and not value.strip())
    if op == "is_not_empty":
        return not (value is None or (isinstance(value, str) and not value.strip()))
    if op == "is_true":
        return value is True
    if op == "is_false":
        return value is False
    if ftype == "text":
        left = str(value or "").casefold()
        if op in ("in", "not_in"):
            hit = left in {str(v).casefold() for v in (cond.value or [])}
            return hit if op == "in" else not hit
        right = str(cond.value or "").casefold()
        if op == "contains":
            return right in left
        if op == "not_contains":
            return right not in left
        return _compare(op, left, right)
    if ftype == "number":
        return _compare(op, to_number(value), to_number(cond.value))
    if ftype == "date":
        return _compare(op, to_date(value), resolve_date(cond.value, today))
    return _compare(op, value, cond.value)


def evaluate(
    definition: Definition, source: Source, record: dict[str, Any], today: date
) -> tuple[bool, list[dict[str, Any]]]:
    """Whether ``record`` matches, plus a trace of each condition (field, op, value seen, result)."""
    trace = []
    for cond in definition.conditions:
        fdef = source.field(cond.field)
        ftype = fdef.type if fdef else "text"
        held = condition_holds(cond, ftype, record.get(cond.field), today)
        trace.append(
            {"field": cond.field, "op": cond.op, "expected": cond.value, "seen": record.get(cond.field), "held": held}
        )
    if not trace:
        return True, trace
    results = [t["held"] for t in trace]
    return (all(results) if definition.match == "all" else any(results)), trace


def _format(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        # No thousands separators: the same text may feed a numeric argument.
        return f"{value:.2f}".rstrip("0").rstrip(".") if value != int(value) else str(int(value))
    return str(value)


def render_args(action: Action, record: dict[str, Any], today: date) -> dict[str, Any]:
    """Fill ``{{field}}`` placeholders from the record; 'today+N' in a date argument becomes a date."""
    out: dict[str, Any] = {}
    for key, val in action.args.items():
        if isinstance(val, str):
            text = _PLACEHOLDER.sub(lambda m: _format(record.get(m.group(1))), val)
            if key.endswith("date") and text.strip().lower().startswith("today"):
                resolved = resolve_date(text, today)
                text = resolved.isoformat() if resolved else text
            out[key] = text
        else:
            out[key] = val
    if action.tool == "propose_update_boq_position" and not out.get("position_id"):
        out["position_id"] = record.get("id")
    return out
