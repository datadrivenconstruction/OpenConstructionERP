# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Ready-made rules a person starts from. Each is an ordinary definition they can edit."""

from __future__ import annotations

from typing import Any

TEMPLATES: dict[str, dict[str, Any]] = {
    "unpriced_boq_lines": {
        "name": "Unpriced BOQ lines",
        "description": "Every weekday morning, propose a task for each measured BOQ line that still has no unit rate.",
        "icon": "receipt",
        "definition": {
            "trigger": {"type": "schedule", "cron": "0 7 * * 1-5"},
            "source": "boq_lines",
            "match": "all",
            "conditions": [
                {"field": "is_section", "op": "is_false"},
                {"field": "quantity", "op": "gt", "value": 0},
                {"field": "is_priced", "op": "is_false"},
            ],
            "actions": [
                {
                    "tool": "propose_create_task",
                    "args": {
                        "title": "Price BOQ line {{ordinal}}",
                        "description": "{{boq_name}}: {{description}} ({{quantity}} {{unit}}) has no unit rate.",
                        "priority": "normal",
                        "due_date": "today+3",
                    },
                }
            ],
        },
    },
    "rfi_overdue": {
        "name": "Overdue RFIs",
        "description": "Daily, propose a high-priority chase task for every open RFI past its response date.",
        "icon": "clock",
        "definition": {
            "trigger": {"type": "schedule", "cron": "0 8 * * *"},
            "source": "rfis",
            "match": "all",
            "conditions": [
                {"field": "is_open", "op": "is_true"},
                {"field": "days_overdue", "op": "gt", "value": 0},
            ],
            "actions": [
                {
                    "tool": "propose_create_task",
                    "args": {
                        "title": "Chase RFI {{rfi_number}} ({{days_overdue}} days overdue)",
                        "description": "{{subject}} was due {{response_due_date}} and is still {{status}}.",
                        "priority": "high",
                        "due_date": "today+1",
                    },
                }
            ],
        },
    },
    "budget_overrun": {
        "name": "Budget overrun alert",
        "description": "Weekly, raise a financial risk for each budget line forecast more than 5 % over budget.",
        "icon": "trending-up",
        "definition": {
            "trigger": {"type": "schedule", "cron": "0 7 * * 1"},
            "source": "budget_lines",
            "match": "all",
            "conditions": [{"field": "overrun_pct", "op": "gt", "value": 5}],
            "actions": [
                {
                    "tool": "propose_create_risk",
                    "args": {
                        "title": "Budget overrun: {{category}} (+{{overrun_pct}} %)",
                        "description": (
                            "Forecast {{forecast_final}} against a budget of {{budget}} "
                            "(committed {{committed}}, actual {{actual}})."
                        ),
                        "category": "financial",
                        "probability": 80,
                        "impact_severity": "high",
                        "impact_cost": "{{overrun_amount}}",
                    },
                }
            ],
        },
    },
    "missing_submittal": {
        "name": "Missing submittal",
        "description": "Daily, propose a task for each submittal not yet submitted within 7 days of its required date.",
        "icon": "file-warning",
        "definition": {
            "trigger": {"type": "schedule", "cron": "30 7 * * 1-5"},
            "source": "submittals",
            "match": "all",
            "conditions": [
                {"field": "is_submitted", "op": "is_false"},
                {"field": "days_until_required", "op": "lte", "value": 7},
            ],
            "actions": [
                {
                    "tool": "propose_create_task",
                    "args": {
                        "title": "Submittal {{submittal_number}} needed by {{date_required}}",
                        "description": "{{title}} ({{spec_section}}) is still {{status}}.",
                        "priority": "high",
                        "due_date": "today+2",
                    },
                }
            ],
        },
    },
    "change_order_impact": {
        "name": "Change order impact",
        "description": "When a change order is approved, raise a risk if it moves more than 2 % of the budget.",
        "icon": "git-pull-request",
        "definition": {
            "trigger": {"type": "event", "event": "changeorder.approved"},
            "source": "change_orders",
            "match": "all",
            "conditions": [
                {"field": "status", "op": "in", "value": ["approved", "executed"]},
                {"field": "pct_of_budget", "op": "gte", "value": 2},
            ],
            "actions": [
                {
                    "tool": "propose_create_risk",
                    "args": {
                        "title": "Change order {{code}} moves {{pct_of_budget}} % of budget",
                        "description": "{{title}}: cost impact {{cost_impact}}, {{schedule_impact_days}} days.",
                        "category": "financial",
                        "probability": 100,
                        "impact_severity": "medium",
                        "impact_cost": "{{cost_impact_abs}}",
                        "impact_schedule_days": "{{schedule_impact_days}}",
                    },
                }
            ],
        },
    },
}
