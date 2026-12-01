"""Prebuilt dashboard templates: install per project, idempotent, deep links.

Test isolation: a transaction-isolated PostgreSQL session on the shared
schema-loaded ``oe_test_unit`` database, rolled back on teardown.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.bi_dashboards import kpis, templates
from app.modules.bi_dashboards.models import DashboardWidget
from app.modules.bi_dashboards.service import BIDashboardsService
from app.modules.bi_dashboards.widget_registry import WIDGET_TYPES
from tests._pg import transactional_session

OWNER_ID = uuid.uuid4()


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as s:
        from app.modules.users.models import User

        s.add(User(id=OWNER_ID, email=f"tpl-{uuid.uuid4().hex[:6]}@test.io", hashed_password="x", full_name="O"))
        await s.flush()
        yield s


async def _project(session: AsyncSession) -> uuid.UUID:
    from app.modules.projects.models import Project

    pid = uuid.uuid4()
    session.add(Project(id=pid, name=f"Tpl {pid.hex[:6]}", owner_id=OWNER_ID, currency="EUR"))
    await session.flush()
    return pid


def test_the_three_templates_exist_and_name_only_known_kpis_and_types() -> None:
    assert set(templates.TEMPLATES) == {"cde_health", "site_control", "executive_summary"}
    for template in templates.TEMPLATES.values():
        for w in template.widgets:
            assert w.kpi_code in kpis.KPI_FORMULAS, w.kpi_code
            assert w.widget_type in WIDGET_TYPES


def test_links_resolve_to_the_project_and_stay_in_app() -> None:
    pid = uuid.uuid4()
    rows = templates.resolve_widgets(templates.TEMPLATES["site_control"], pid)
    links = [r["config_json"].get("drill_link") for r in rows]
    assert f"/projects/{pid}/construction-control?tab=asbuilt" in links
    assert all(link is None or (link.startswith("/") and "{" not in link) for link in links)
    assert all(r["config_json"]["project_id"] == str(pid) for r in rows)
    assert all(r["position_x"] + r["width"] <= templates.GRID_COLUMNS for r in rows)


def test_a_registered_cde_kpi_joins_the_cde_template(monkeypatch: pytest.MonkeyPatch) -> None:
    meta = dict(kpis.SYSTEM_KPI_META)
    meta["naming_compliance_pct"] = {"name": "Naming compliance", "category": "cde"}
    monkeypatch.setattr(kpis, "SYSTEM_KPI_META", meta)
    rows = templates.resolve_widgets(templates.TEMPLATES["cde_health"], uuid.uuid4())
    assert "naming_compliance_pct" in {r["kpi_code"] for r in rows}
    site = templates.resolve_widgets(templates.TEMPLATES["site_control"], uuid.uuid4())
    assert "naming_compliance_pct" not in {r["kpi_code"] for r in site}


@pytest.mark.asyncio
async def test_install_is_per_project_and_idempotent(session: AsyncSession) -> None:
    pid, other = await _project(session), await _project(session)
    first, created = await templates.install_template(session, "site_control", pid, OWNER_ID)
    again, created_again = await templates.install_template(session, "site_control", pid, OWNER_ID)
    elsewhere, _ = await templates.install_template(session, "site_control", other, OWNER_ID)
    assert created and not created_again
    assert again.id == first.id and elsewhere.id != first.id
    assert first.scope == "project" and first.project_id == pid
    widgets = (await session.execute(select(DashboardWidget).where(DashboardWidget.dashboard_id == first.id))).scalars()
    assert len(list(widgets)) == len(templates.TEMPLATES["site_control"].widgets)


@pytest.mark.asyncio
async def test_an_installed_dashboard_reads_its_own_project(session: AsyncSession) -> None:
    from app.modules.construction_control.models import HoldGate

    pid, other = await _project(session), await _project(session)
    for project in (pid, other, other):
        session.add(
            HoldGate(
                project_id=project,
                gate_number=f"G-{uuid.uuid4().hex[:6]}",
                title="x",
                status="pending",
                blocks_progress=True,
            )
        )
    await session.flush()
    dashboard, _ = await templates.install_template(session, "site_control", pid, OWNER_ID)
    rendered = await BIDashboardsService(session).render_dashboard(dashboard.id, allowed_project_ids={pid, other})
    gates = next(w for w in rendered.widgets if w.widget.kpi_code == "hold_gates_blocking")
    assert gates.value == Decimal("1")
