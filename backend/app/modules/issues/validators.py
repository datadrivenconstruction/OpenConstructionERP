# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issues register validation rules (rule set ``issues``).

* ``issues.overdue_open`` (WARNING): an open issue is past its due date.
* ``issues.unassigned_open`` (INFO): an open issue has nobody to act on it.
* ``issues.stale_revision`` (WARNING): an issue was raised on a revision that
  has since been superseded, so it may no longer apply as written.
* ``issues.urgent_without_due`` (WARNING): a critical or high issue carries no
  due date, so the deadlines sweeper can never chase it.

The rules read ``{"items": [IssueOut dicts], "as_of": "yyyy-mm-dd"}``, the
shape ``GET /api/v1/issues/`` returns, so they stay pure.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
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

logger = logging.getLogger(__name__)

OPEN_BUCKETS = frozenset({"open", "in_progress"})


def _items(context: ValidationContext) -> list[dict[str, Any]]:
    data = context.data
    raw = data.get("items", []) if isinstance(data, dict) else data if isinstance(data, list) else []
    return [i for i in raw if isinstance(i, dict)]


def _as_of(context: ValidationContext) -> date:
    data = context.data if isinstance(context.data, dict) else {}
    try:
        return date.fromisoformat(str(data.get("as_of"))[:10])
    except ValueError:
        return datetime.now(tz=UTC).date()


def _due(item: dict[str, Any]) -> date | None:
    raw = item.get("due_date")
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def _locale(context: ValidationContext) -> str | None:
    value = (context.metadata or {}).get("locale")
    return str(value) if value else None


class _IssueRule(ValidationRule):
    standard = "issues"
    message_key = ""

    def applies(self, item: dict[str, Any]) -> bool:
        return str(item.get("status") or "") in OPEN_BUCKETS

    def passes(self, item: dict[str, Any], as_of: date) -> bool:  # pragma: no cover - abstract
        raise NotImplementedError

    def context_of(self, item: dict[str, Any]) -> dict[str, Any]:
        return {"title": item.get("title") or item.get("id") or ""}

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        as_of = _as_of(context)
        out: list[RuleResult] = []
        for item in _items(context):
            if not self.applies(item):
                continue
            ok = self.passes(item, as_of)
            out.append(
                RuleResult(
                    rule_id=self.rule_id,
                    rule_name=self.name,
                    severity=self.severity,
                    category=self.category,
                    passed=ok,
                    message="OK" if ok else t(self.message_key, _locale(context), **self.context_of(item)),
                    element_ref=str(item.get("id") or ""),
                )
            )
        return out


class OverdueOpenIssueRule(_IssueRule):
    rule_id = "issues.overdue_open"
    name = "Open issues are within their due date"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "An open issue should not be past its due date"
    message_key = "issues_register.overdue"

    def passes(self, item: dict[str, Any], as_of: date) -> bool:
        due = _due(item)
        return due is None or due >= as_of

    def context_of(self, item: dict[str, Any]) -> dict[str, Any]:
        return {**super().context_of(item), "due": str(item.get("due_date") or "")[:10]}


class UnassignedOpenIssueRule(_IssueRule):
    rule_id = "issues.unassigned_open"
    name = "Open issues have an assignee"
    severity = Severity.INFO
    category = RuleCategory.COMPLETENESS
    description = "An open issue should name the person or party who acts on it"
    message_key = "issues_register.unassigned"

    def passes(self, item: dict[str, Any], as_of: date) -> bool:
        return bool(item.get("assignee"))


class StaleRevisionIssueRule(_IssueRule):
    rule_id = "issues.stale_revision"
    name = "Open issues refer to the current revision"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "An open issue raised on a superseded revision should be re-checked against the current one"
    message_key = "issues_register.stale"

    def applies(self, item: dict[str, Any]) -> bool:
        return super().applies(item) and isinstance(item.get("staleness"), dict)

    def passes(self, item: dict[str, Any], as_of: date) -> bool:
        return not item["staleness"].get("is_stale")

    def context_of(self, item: dict[str, Any]) -> dict[str, Any]:
        s = item.get("staleness") or {}
        return {
            **super().context_of(item),
            "raised": s.get("raised_label") or "",
            "current": s.get("current_label") or "",
        }


class UrgentIssueWithoutDueRule(_IssueRule):
    rule_id = "issues.urgent_without_due"
    name = "Urgent issues have a due date"
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "A critical or high priority issue should carry a due date"
    message_key = "issues_register.urgent_no_due"

    def applies(self, item: dict[str, Any]) -> bool:
        return super().applies(item) and item.get("priority") in ("critical", "high")

    def passes(self, item: dict[str, Any], as_of: date) -> bool:
        return _due(item) is not None


RULES: tuple[type[_IssueRule], ...] = (
    OverdueOpenIssueRule,
    UnassignedOpenIssueRule,
    StaleRevisionIssueRule,
    UrgentIssueWithoutDueRule,
)


def register_issues_validation_rules() -> None:
    for rule in RULES:
        rule_registry.register(rule(), ["issues"])
    logger.debug("issues: registered %d validation rules", len(RULES))
