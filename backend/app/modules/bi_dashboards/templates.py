# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Prebuilt project dashboards: CDE health, site control, executive summary.

A template is data: a list of widgets, each naming a KPI, a widget type and a
``drill_link`` to the register that explains the number. Installing one on a
project writes an ordinary project-scoped dashboard, so everything after that
(editing, sharing, snapshots) is the normal dashboard path.

Installing is idempotent per project: the dashboard remembers the template in
``layout_json.template_code`` and a second install returns the first one.

A KPI another module registers under the ``cde`` category (naming compliance,
say) joins the CDE health template automatically, so that module does not
have to edit this file to appear there.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.bi_dashboards.models import Dashboard, DashboardWidget
from app.modules.bi_dashboards.widget_registry import validate_widget

#: Category whose registered KPIs join the CDE health template on install.
AUTO_INCLUDE_CATEGORY = "cde"
GRID_COLUMNS = 12
TILE_WIDTH = 3
TILE_HEIGHT = 2
WIDE_WIDTH = 6
WIDE_HEIGHT = 3


@dataclass(frozen=True)
class TemplateWidget:
    widget_type: str
    kpi_code: str
    title: str
    drill_link: str | None = None
    config: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DashboardTemplate:
    code: str
    name: str
    description: str
    widgets: tuple[TemplateWidget, ...]
    auto_include_category: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "description": self.description,
            "widgets": [
                {"widget_type": w.widget_type, "kpi_code": w.kpi_code, "title": w.title, "drill_link": w.drill_link}
                for w in self.widgets
            ],
            "auto_include_category": self.auto_include_category,
        }


_CC = "/projects/{project_id}/construction-control"
_CDE = "/projects/{project_id}/cde"
_APPROVALS = "/governance?tab=approvals"

TEMPLATES: dict[str, DashboardTemplate] = {
    t.code: t
    for t in (
        DashboardTemplate(
            code="cde_health",
            name="CDE health",
            description="Publishing throughput, review rejections and who holds approvals in the common data environment.",
            widgets=(
                TemplateWidget("kpi_card", "cde_published_per_week", "Published per week", _CDE),
                TemplateWidget("kpi_card", "cde_rejection_rate_pct", "Review rejection rate", _CDE),
                TemplateWidget(
                    "breakdown_bar",
                    "approvals_held_now",
                    "Approvals held now",
                    _APPROVALS,
                    {"group_key": "by_holder"},
                ),
                TemplateWidget(
                    "breakdown_bar",
                    "approval_lag_days",
                    "Approval lag by role (days)",
                    _APPROVALS,
                    {"group_key": "by_role"},
                ),
            ),
            auto_include_category=AUTO_INCLUDE_CATEGORY,
        ),
        DashboardTemplate(
            code="site_control",
            name="Site control",
            description="As-built and hidden-works readiness, blocking hold points and overdue issues by company.",
            widgets=(
                TemplateWidget(
                    "breakdown_bar",
                    "asbuilt_readiness_pct",
                    "As-built readiness by discipline",
                    f"{_CC}?tab=asbuilt",
                    {"group_key": "by_discipline", "value_key": "pct", "drill_param": "discipline"},
                ),
                TemplateWidget(
                    "breakdown_bar",
                    "asbuilt_readiness_pct",
                    "As-built readiness by zone",
                    f"{_CC}?tab=asbuilt",
                    {"group_key": "by_zone", "value_key": "pct", "drill_param": "zone"},
                ),
                TemplateWidget(
                    "breakdown_bar",
                    "hidden_works_readiness_pct",
                    "Hidden-works readiness by zone",
                    f"{_CC}?tab=inspections",
                    {"group_key": "by_zone", "value_key": "pct"},
                ),
                TemplateWidget("kpi_card", "hold_gates_blocking", "Hold points blocking work", f"{_CC}?tab=gates"),
                TemplateWidget(
                    "breakdown_bar",
                    "overdue_issues_by_company",
                    "Overdue issues by company",
                    "/deadlines",
                    {"group_key": "by_company"},
                ),
                TemplateWidget("kpi_card", "ncr_open_count", "Open NCRs", "/projects/{project_id}/ncr"),
                TemplateWidget("kpi_card", "punch_close_rate", "Punch close rate", "/punchlist"),
            ),
        ),
        DashboardTemplate(
            code="executive_summary",
            name="Executive project summary",
            description="Cost and schedule performance with the site and CDE readings that explain them.",
            widgets=(
                TemplateWidget("kpi_card", "cpi", "Cost performance (CPI)"),
                TemplateWidget("kpi_card", "spi", "Schedule performance (SPI)"),
                TemplateWidget("kpi_card", "budget_consumed_pct", "Budget consumed"),
                TemplateWidget("kpi_card", "milestone_slippage_days", "Milestone slippage"),
                TemplateWidget("kpi_card", "asbuilt_readiness_pct", "As-built readiness", f"{_CC}?tab=asbuilt"),
                TemplateWidget("kpi_card", "overdue_issues_by_company", "Overdue issues", "/deadlines"),
                TemplateWidget("kpi_card", "approvals_held_now", "Approvals waiting", _APPROVALS),
                TemplateWidget("kpi_card", "rfi_close_avg_days", "RFI turnaround", "/projects/{project_id}/rfi"),
            ),
        ),
    )
}


def list_templates() -> list[dict[str, Any]]:
    return [TEMPLATES[c].as_dict() for c in TEMPLATES]


def _auto_widgets(template: DashboardTemplate) -> list[TemplateWidget]:
    if not template.auto_include_category:
        return []
    from app.modules.bi_dashboards.kpis import SYSTEM_KPI_META

    present = {w.kpi_code for w in template.widgets}
    return [
        TemplateWidget("kpi_card", code, meta.get("name") or code)
        for code, meta in SYSTEM_KPI_META.items()
        if meta.get("category") == template.auto_include_category and code not in present
    ]


def resolve_widgets(template: DashboardTemplate, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """The template's widgets as validated rows, links resolved to the project."""
    rows: list[dict[str, Any]] = []
    x = y = row_height = 0
    for idx, w in enumerate([*template.widgets, *_auto_widgets(template)]):
        width, height = (WIDE_WIDTH, WIDE_HEIGHT) if w.widget_type == "breakdown_bar" else (TILE_WIDTH, TILE_HEIGHT)
        if x + width > GRID_COLUMNS:
            x, y, row_height = 0, y + row_height, 0
        config: dict[str, Any] = {"title": w.title, "project_id": str(project_id), **w.config}
        if w.drill_link:
            config["drill_link"] = w.drill_link.format(project_id=project_id)
        rows.append(
            {
                "widget_type": w.widget_type,
                "kpi_code": w.kpi_code,
                "config_json": validate_widget(w.widget_type, w.kpi_code, config),
                "position_x": x,
                "position_y": y,
                "width": width,
                "height": height,
                "order_seq": idx,
            }
        )
        x += width
        row_height = max(row_height, height)
    return rows


async def find_installed(session: AsyncSession, code: str, project_id: uuid.UUID) -> Dashboard | None:
    stmt = select(Dashboard).where(Dashboard.project_id == project_id, Dashboard.scope == "project")
    for dashboard in (await session.execute(stmt)).scalars().all():
        if isinstance(dashboard.layout_json, dict) and dashboard.layout_json.get("template_code") == code:
            return dashboard
    return None


async def install_template(
    session: AsyncSession,
    code: str,
    project_id: uuid.UUID,
    owner_user_id: uuid.UUID | None,
) -> tuple[Dashboard, bool]:
    """Install a template on a project; return ``(dashboard, created)``.

    Raises:
        KeyError: No template has this code.
    """
    template = TEMPLATES[code]
    existing = await find_installed(session, code, project_id)
    if existing is not None:
        return existing, False
    dashboard = Dashboard(
        name=template.name,
        description=template.description,
        owner_user_id=owner_user_id,
        scope="project",
        project_id=project_id,
        layout_json={"template_code": code},
        refresh_interval_seconds=300,
    )
    session.add(dashboard)
    await session.flush()
    for row in resolve_widgets(template, project_id):
        session.add(DashboardWidget(dashboard_id=dashboard.id, **row))
    await session.flush()
    return dashboard, True


__all__ = [
    "TEMPLATES",
    "DashboardTemplate",
    "TemplateWidget",
    "find_installed",
    "install_template",
    "list_templates",
    "resolve_widgets",
]
