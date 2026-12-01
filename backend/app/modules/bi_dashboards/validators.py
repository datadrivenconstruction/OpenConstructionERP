# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Dashboard validation rules (rule set ``bi_dashboards``).

Rules run over a plain dict context built by the caller::

    {"dashboard": {"id", "name"},
     "widgets": [{"id", "widget_type", "kpi_code"}],
     "kpi_codes": ["cpi", ...]}   # the defined KPI codes, system and custom

They report what the write path no longer lets in but older rows may still
carry: a widget type nobody registers any more, or a KPI that was deleted.
"""

from __future__ import annotations

from app.core.validation.engine import RuleResult, Severity, ValidationContext, rule_registry
from app.core.validation.money_rules import data_of, rows
from app.core.validation.quality_rules import QualityRule

BI_RULE_SET = "bi_dashboards"


class _BiRule(QualityRule):
    standard = BI_RULE_SET
    message_section = "bi_dashboards"
    severity = Severity.WARNING


class WidgetTypeRegisteredRule(_BiRule):
    """Every widget is of a registered type, so it renders as intended."""

    rule_id = "bi.widget_type_registered"
    name = "Widget type is registered"
    description = "a widget of an unregistered type renders only as a fallback card"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        from app.modules.bi_dashboards.widget_registry import WIDGET_TYPES

        out: list[RuleResult] = []
        for widget in rows(context, "widgets"):
            ref = str(widget.get("id", ""))
            wtype = str(widget.get("widget_type") or "")
            if wtype in WIDGET_TYPES:
                out.append(self.ok(ref))
            else:
                out.append(self.fail(context, "widget_type_unknown", ref=ref, widget_type=wtype))
        return out


class WidgetKpiDefinedRule(_BiRule):
    """Every widget reads a KPI that is still defined."""

    rule_id = "bi.widget_kpi_defined"
    name = "Widget KPI is defined"
    description = "a widget whose KPI was removed shows no value"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        known = {str(c) for c in (data_of(context).get("kpi_codes") or [])}
        out: list[RuleResult] = []
        for widget in rows(context, "widgets"):
            ref = str(widget.get("id", ""))
            code = widget.get("kpi_code")
            if not code or code in known:
                out.append(self.ok(ref))
            else:
                out.append(self.fail(context, "widget_kpi_unknown", ref=ref, kpi_code=code))
        return out


BI_RULES = (WidgetTypeRegisteredRule, WidgetKpiDefinedRule)


def register_bi_validation_rules() -> None:
    """Register the dashboard rules with the platform rule registry."""
    for rule_class in BI_RULES:
        rule_registry.register(rule_class(), [BI_RULE_SET])


__all__ = ["BI_RULES", "BI_RULE_SET", "register_bi_validation_rules"]
