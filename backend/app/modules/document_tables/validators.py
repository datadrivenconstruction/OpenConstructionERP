# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Validation rules of extracted and uploaded tables (rule set ``document_tables``).

* ``document_tables.table_not_empty``   - ERROR.   A table has columns and rows.
  An empty sheet cannot become a schedule version.
* ``document_tables.numeric_columns``   - WARNING. Every cell of a numeric column
  is a number; ``tbd`` in a quantity column is lost on the way to a BOQ.
* ``document_tables.header_detected``   - WARNING. The table has a header row, so
  its columns can be named and mapped.

``context.data`` is ``{"tables": [<stored table shape>, ...]}``.
"""

from __future__ import annotations

from typing import Any

from app.core.i18n import t
from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)
from app.modules.document_tables.tables import non_numeric_cells

__all__ = ["DOCUMENT_TABLES_RULES", "DOCUMENT_TABLES_RULE_SET", "register_document_tables_rules"]

DOCUMENT_TABLES_RULE_SET = "document_tables"
_MAX_LISTED = 50


def _tables(context: ValidationContext) -> list[dict[str, Any]]:
    data = context.data if isinstance(context.data, dict) else {}
    return [tb for tb in data.get("tables", []) if isinstance(tb, dict)]


def _msg(context: ValidationContext, key: str, **params: Any) -> str:
    meta = getattr(context, "metadata", None) or {}
    return t(f"document_tables.rules.{key}", locale=meta.get("locale") or None, **params)


def _ref(table: dict[str, Any]) -> str:
    return f"table:{table.get('index', 0)}"


def _label(table: dict[str, Any]) -> str:
    return str(table.get("title") or table.get("sheet") or f"#{int(table.get('index', 0)) + 1}")


def _result(rule: ValidationRule, passed: bool, message: str, *, ref: str, details: dict | None = None) -> RuleResult:
    return RuleResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        severity=rule.severity,
        category=rule.category,
        passed=passed,
        message=message,
        element_ref=ref,
        details=details or {},
    )


class TableNotEmpty(ValidationRule):
    """A table has at least one column and one row."""

    rule_id = "document_tables.table_not_empty"
    name = "Table is not empty"
    standard = "document_tables"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "An empty table cannot be stored as a schedule version or mapped anywhere."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        for table in _tables(context):
            empty = not table.get("columns") or not table.get("rows")
            key = "empty_fail" if empty else "empty_ok"
            results.append(_result(self, not empty, _msg(context, key, table=_label(table)), ref=_ref(table)))
        if not results:
            results.append(_result(self, False, _msg(context, "no_tables"), ref="table:none"))
        return results


class NumericColumns(ValidationRule):
    """Every cell of a numeric column parses as a number."""

    rule_id = "document_tables.numeric_columns"
    name = "Numeric columns hold numbers"
    standard = "document_tables"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "Text in a quantity or rate column is dropped by every importer downstream."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        for table in _tables(context):
            bad = non_numeric_cells(table)
            if not bad:
                results.append(_result(self, True, _msg(context, "numeric_ok", table=_label(table)), ref=_ref(table)))
                continue
            for row_id, header, value in bad[:_MAX_LISTED]:
                results.append(
                    _result(
                        self,
                        False,
                        _msg(context, "numeric_fail", table=_label(table), column=header, value=value),
                        ref=f"{_ref(table)}:{row_id}",
                        details={"row_id": row_id, "column": header, "value": value},
                    )
                )
        return results


class HeaderDetected(ValidationRule):
    """The table has a header row."""

    rule_id = "document_tables.header_detected"
    name = "Header row found"
    standard = "document_tables"
    severity = Severity.WARNING
    category = RuleCategory.STRUCTURE
    description = "Without a header the columns are named Column 1, 2, ... and a mapping cannot find them."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        for table in _tables(context):
            missing = "no_header" in (table.get("warnings") or [])
            key = "header_fail" if missing else "header_ok"
            results.append(_result(self, not missing, _msg(context, key, table=_label(table)), ref=_ref(table)))
        return results


DOCUMENT_TABLES_RULES: tuple[type[ValidationRule], ...] = (TableNotEmpty, NumericColumns, HeaderDetected)


def register_document_tables_rules() -> None:
    """Register the rule set (the registry is keyed by id, so this is idempotent)."""
    for rule in DOCUMENT_TABLES_RULES:
        rule_registry.register(rule(), rule_sets=[DOCUMENT_TABLES_RULE_SET])
