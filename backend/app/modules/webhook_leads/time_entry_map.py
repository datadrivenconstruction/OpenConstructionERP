# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Neutral field map: incoming webhook payload -> one time entry.

The map is data stored per source, never code. Shape::

    {
      "external_id": "data.id",
      "fields": {
        "date": {"path": "data.day", "type": "date"},
        "hours": {"path": "data.minutes", "type": "decimal", "divide": 60},
        "resource_id": {"path": "data.user.id", "type": "resource_ref"},
        "cost_code": "data.task.code",
        "hour_type": {"path": "data.kind", "map": {"ot": "overtime"}, "default": "regular"}
      }
    }

A bare string is shorthand for ``{"path": ...}``. Everything here is pure: the
one lookup that needs the database (``resource_ref``) is returned as a raw
string for the service to resolve.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

TARGET_FIELDS: frozenset[str] = frozenset(
    {
        "project_id",
        "date",
        "hours",
        "resource_id",
        "equipment_id",
        "cost_code",
        "wbs",
        "note",
        "started_at",
        "ended_at",
        "break_minutes",
        "hour_type",
        "is_daywork",
        "boq_position_id",
    }
)
TYPES: frozenset[str] = frozenset({"str", "int", "decimal", "date", "datetime", "bool", "uuid", "resource_ref"})
# Natural type of a target when the rule names none.
_DEFAULT_TYPE: dict[str, str] = {
    "project_id": "uuid",
    "date": "date",
    "hours": "decimal",
    "resource_id": "uuid",
    "equipment_id": "uuid",
    "boq_position_id": "uuid",
    "started_at": "datetime",
    "ended_at": "datetime",
    "break_minutes": "int",
    "is_daywork": "bool",
}
_RULE_KEYS = {"path", "const", "type", "divide", "multiply", "map", "default", "required"}
_TRUE = {"1", "true", "yes", "y", "t", "on"}
_FALSE = {"0", "false", "no", "n", "f", "off", ""}
_MAX_PATH = 255


def _normalise(rule: Any) -> dict[str, Any] | None:
    if isinstance(rule, str):
        return {"path": rule}
    if isinstance(rule, dict):
        return rule
    return None


def validate_field_map(field_map: Any) -> list[str]:
    """Return human-readable problems with a map; an empty list means usable."""
    if not isinstance(field_map, dict):
        return ["field map must be an object"]
    errors: list[str] = []
    ext = field_map.get("external_id")
    if not isinstance(ext, str) or not ext.strip() or len(ext) > _MAX_PATH:
        errors.append("external_id must be a non-empty payload path")
    fields = field_map.get("fields")
    if not isinstance(fields, dict) or not fields:
        return [*errors, "fields must be a non-empty object"]
    for target, raw in fields.items():
        rule = _normalise(raw)
        if target not in TARGET_FIELDS:
            errors.append(f"'{target}' is not a time entry field")
            continue
        if rule is None:
            errors.append(f"{target}: rule must be a path string or an object")
            continue
        unknown = set(rule) - _RULE_KEYS
        if unknown:
            errors.append(f"{target}: unknown key(s) {', '.join(sorted(unknown))}")
        path = rule.get("path")
        if (path is None) == ("const" not in rule):
            errors.append(f"{target}: give exactly one of path / const")
        if path is not None and (not isinstance(path, str) or not path.strip() or len(path) > _MAX_PATH):
            errors.append(f"{target}: path must be a non-empty string")
        typ = rule.get("type")
        if typ is not None and typ not in TYPES:
            errors.append(f"{target}: type '{typ}' is not supported")
        if typ == "resource_ref" and target != "resource_id":
            errors.append(f"{target}: resource_ref only applies to resource_id")
        for key in ("divide", "multiply"):
            if key in rule and (isinstance(rule[key], bool) or not isinstance(rule[key], (int, float, str))):
                errors.append(f"{target}: {key} must be a number")
            elif key in rule:
                try:
                    factor = Decimal(str(rule[key]))
                except InvalidOperation:
                    errors.append(f"{target}: {key} must be a number")
                    continue
                if key == "divide" and factor == 0:
                    errors.append(f"{target}: divide cannot be zero")
        if "map" in rule and not isinstance(rule["map"], dict):
            errors.append(f"{target}: map must be an object")
    return errors


class CoercionError(ValueError):
    """A payload value could not be turned into the target type."""


def _coerce(value: Any, typ: str) -> Any:
    if typ == "str":
        return str(value).strip()
    try:
        if typ == "int":
            return int(Decimal(str(value).strip()))
        if typ == "decimal":
            return Decimal(str(value).strip())
        if typ == "bool":
            s = str(value).strip().lower()
            if s in _TRUE:
                return True
            if s in _FALSE:
                return False
            raise CoercionError("not a boolean")
        if typ == "uuid":
            return uuid.UUID(str(value).strip())
        if typ == "resource_ref":
            ref = str(value).strip()
            if not ref:
                raise CoercionError("empty reference")
            return ref
        if typ == "date":
            return _parse_datetime(value).date()
        if typ == "datetime":
            return _parse_datetime(value)
    except (InvalidOperation, ValueError, TypeError, OverflowError, OSError) as exc:
        raise CoercionError(f"cannot read {value!r} as {typ}") from exc
    raise CoercionError(f"unsupported type {typ}")  # pragma: no cover


def _parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # Epoch seconds, or milliseconds when the number is too large to be seconds.
        seconds = value / 1000 if abs(value) > 10_000_000_000 else value
        from datetime import UTC

        return datetime.fromtimestamp(seconds, tz=UTC)
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return datetime.fromisoformat(text)
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def map_payload_to_time_entry(payload: Any, field_map: dict[str, Any]) -> tuple[str | None, dict[str, Any], list[str]]:
    """Apply a map to a payload.

    Returns ``(external_id, values, errors)``. ``values`` holds coerced target
    values (``resource_id`` stays a raw string when its type is
    ``resource_ref``). A non-empty ``errors`` list means the payload must be
    rejected; nothing is half-applied.
    """
    from app.modules.webhook_leads.service import extract_path

    errors: list[str] = []
    raw_ext = extract_path(payload, str(field_map.get("external_id", "")))
    ext = None if _is_empty(raw_ext) or isinstance(raw_ext, (dict, list)) else str(raw_ext).strip()
    if ext is None:
        errors.append("external_id is missing in the payload")
    elif len(ext) > 255:
        errors.append("external_id is longer than 255 characters")

    values: dict[str, Any] = {}
    for target, raw in (field_map.get("fields") or {}).items():
        rule = _normalise(raw) or {}
        value = rule["const"] if "const" in rule else extract_path(payload, rule.get("path", ""))
        if isinstance(value, (dict, list)):
            errors.append(f"{target}: payload value is not a scalar")
            continue
        if not _is_empty(value) and isinstance(rule.get("map"), dict):
            value = rule["map"].get(str(value), value)
        if _is_empty(value):
            value = rule.get("default")
        if _is_empty(value):
            if rule.get("required"):
                errors.append(f"{target}: required value is missing")
            continue
        typ = rule.get("type") or _DEFAULT_TYPE.get(target, "str")
        try:
            coerced = _coerce(value, typ)
            if typ in ("decimal", "int") and ("divide" in rule or "multiply" in rule):
                number = Decimal(coerced)
                if "multiply" in rule:
                    number *= Decimal(str(rule["multiply"]))
                if "divide" in rule:
                    number /= Decimal(str(rule["divide"]))
                coerced = number if typ == "decimal" else int(number)
            if typ == "decimal":
                coerced = coerced.quantize(Decimal("0.0001"))
        except (CoercionError, InvalidOperation, ZeroDivisionError) as exc:
            errors.append(f"{target}: {exc}")
            continue
        values[target] = coerced
    return ext, values, errors
