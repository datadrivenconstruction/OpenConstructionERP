"""Site-control and CDE KPIs, and the custom-KPI entities behind them.

Each formula is checked against a small seeded project whose answer is worked
out by hand, plus one record in a second project that must never leak into
the first project's reading.

Test isolation: a transaction-isolated PostgreSQL session on the shared
schema-loaded ``oe_test_unit`` database, rolled back on teardown.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.bi_dashboards import kpi_spec, kpis
from app.modules.bi_dashboards.kpi_spec_site import SITE_CATALOG
from tests._pg import transactional_session

OWNER_ID = uuid.uuid4()


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as s:
        from app.modules.users.models import User

        s.add(User(id=OWNER_ID, email=f"site-kpi-{uuid.uuid4().hex[:6]}@test.io", hashed_password="x", full_name="O"))
        await s.flush()
        yield s


async def _project(session: AsyncSession) -> uuid.UUID:
    from app.modules.projects.models import Project

    pid = uuid.uuid4()
    session.add(Project(id=pid, name=f"Site {pid.hex[:6]}", owner_id=OWNER_ID, currency="EUR"))
    await session.flush()
    return pid


def _n() -> str:
    return uuid.uuid4().hex[:8]


async def _asbuilt(
    session: AsyncSession, pid: uuid.UUID, status: str, discipline: str | None, zone: str | None
) -> None:
    from app.modules.construction_control.models import AsBuiltRecord

    session.add(
        AsBuiltRecord(
            project_id=pid,
            record_number=f"AB-{_n()}",
            title="Survey",
            status=status,
            discipline=discipline,
            metadata_={"zone": zone} if zone else {},
        )
    )


# ── kpi_spec entities ────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("entity", sorted(SITE_CATALOG))
async def test_every_site_entity_compiles_and_counts_on_postgres(session: AsyncSession, entity: str) -> None:
    pid = await _project(session)
    spec = kpi_spec.validate_spec({"entity": entity, "aggregation": "count"})
    result = await kpi_spec.evaluate_spec(spec, session, project_id=pid)
    assert result.value == Decimal("0")


@pytest.mark.asyncio
async def test_asbuilt_entity_reads_readiness_by_discipline_and_stays_in_its_project(session: AsyncSession) -> None:
    pid, other = await _project(session), await _project(session)
    await _asbuilt(session, pid, "verified", "structural", "Z1")
    await _asbuilt(session, pid, "draft", "structural", "Z1")
    await _asbuilt(session, pid, "recorded", "mep", "Z2")
    await _asbuilt(session, other, "draft", "mep", "Z2")
    await session.flush()

    spec = kpi_spec.validate_spec(
        {"entity": "asbuilt_record", "aggregation": "avg", "field": "ready", "group_by": "discipline"}
    )
    result = await kpi_spec.evaluate_spec(spec, session, project_id=pid)
    assert result.source_record_count == 3
    groups = {k: Decimal(str(v)) for k, v in result.breakdown.items() if k in ("structural", "mep")}
    assert groups == {"structural": Decimal("0.5"), "mep": Decimal("1")}


@pytest.mark.asyncio
async def test_approval_step_entity_reaches_its_project_through_the_route(session: AsyncSession) -> None:
    from app.modules.approval_routes.models import Instance, Route, Step, StepState

    pid, other = await _project(session), await _project(session)
    for project, n in ((pid, 2), (other, 1)):
        route = Route(name=f"R-{_n()}", target_kind="rfi", project_id=project)
        session.add(route)
        await session.flush()
        step = Step(route_id=route.id, ordinal=1, approver_role="engineer")
        session.add(step)
        await session.flush()
        for _ in range(n):
            inst = Instance(route_id=route.id, target_kind="rfi", target_id=uuid.uuid4(), started_at=datetime.now(UTC))
            session.add(inst)
            await session.flush()
            session.add(StepState(instance_id=inst.id, step_id=step.id, decision="pending"))
    await session.flush()

    spec = kpi_spec.validate_spec({"entity": "approval_step", "aggregation": "count", "group_by": "approver_role"})
    result = await kpi_spec.evaluate_spec(spec, session, project_id=pid)
    assert result.value == Decimal("2")


# ── Formulas ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_asbuilt_readiness_by_discipline_and_zone(session: AsyncSession) -> None:
    pid, other = await _project(session), await _project(session)
    await _asbuilt(session, pid, "verified", "structural", "Z1")
    await _asbuilt(session, pid, "draft", "structural", "Z1")
    await _asbuilt(session, pid, "recorded", "mep", "Z2")
    await _asbuilt(session, pid, "surveyed", None, None)
    await _asbuilt(session, pid, "void", "mep", "Z2")  # out of the population
    await _asbuilt(session, other, "draft", "mep", "Z2")
    await session.flush()

    reading = await kpis.compute("asbuilt_readiness_pct", session, project_id=pid)
    assert reading.value == Decimal("50.0")
    assert reading.source_record_count == 4
    assert reading.breakdown["by_discipline"]["structural"] == {"ready": 1, "total": 2, "pct": 50.0}
    assert reading.breakdown["by_discipline"]["unspecified"]["total"] == 1
    assert reading.breakdown["by_zone"]["Z2"] == {"ready": 1, "total": 1, "pct": 100.0}


@pytest.mark.asyncio
async def test_readiness_with_no_records_is_unavailable_not_zero(session: AsyncSession) -> None:
    pid = await _project(session)
    reading = await kpis.compute("asbuilt_readiness_pct", session, project_id=pid)
    assert reading.unavailable_reason == kpi_spec.UNAVAILABLE_ZERO_DENOMINATOR


@pytest.mark.asyncio
async def test_hidden_works_readiness_counts_only_hidden_works(session: AsyncSession) -> None:
    from app.modules.construction_control.models import Inspection

    pid = await _project(session)
    for itype, result, status in (
        ("hidden_works", "pass", "closed"),
        ("hidden_works", "fail", "failed"),
        ("hidden_works", None, "scheduled"),
        ("hidden_works", "pass", "void"),
        ("mir", "pass", "closed"),
    ):
        session.add(
            Inspection(
                project_id=pid,
                inspection_number=f"I-{_n()}",
                inspection_type=itype,
                title="x",
                result=result,
                status=status,
                location_description="Level 2",
            )
        )
    await session.flush()
    reading = await kpis.compute("hidden_works_readiness_pct", session, project_id=pid)
    assert reading.source_record_count == 3
    assert reading.value == Decimal("33.33")
    assert reading.breakdown["by_zone"]["Level 2"]["total"] == 3


@pytest.mark.asyncio
async def test_hold_gates_blocking_counts_pending_blockers(session: AsyncSession) -> None:
    from app.modules.construction_control.models import HoldGate

    pid = await _project(session)
    for status, blocks in (("pending", True), ("pending", False), ("released", True), ("pending", True)):
        session.add(HoldGate(project_id=pid, gate_number=f"G-{_n()}", title="x", status=status, blocks_progress=blocks))
    await session.flush()
    reading = await kpis.compute("hold_gates_blocking", session, project_id=pid)
    assert reading.value == Decimal("2")


async def _route_with_instances(
    session: AsyncSession, pid: uuid.UUID, *, assignee: uuid.UUID | None, pending: int
) -> uuid.UUID:
    from app.modules.approval_routes.models import Instance, Route, Step

    route = Route(name=f"Review {_n()}", target_kind="rfi", project_id=pid)
    session.add(route)
    await session.flush()
    session.add(Step(route_id=route.id, ordinal=1, approver_role="design_lead"))
    for _ in range(pending):
        session.add(
            Instance(
                route_id=route.id,
                target_kind="rfi",
                target_id=uuid.uuid4(),
                started_at=datetime.now(UTC),
                status="pending",
                current_step_ordinal=1,
                current_assignee_user_id=assignee,
            )
        )
    await session.flush()
    return route.id


@pytest.mark.asyncio
async def test_approvals_held_now_names_the_holder_else_the_role(session: AsyncSession) -> None:
    pid, other = await _project(session), await _project(session)
    await _route_with_instances(session, pid, assignee=OWNER_ID, pending=2)
    await _route_with_instances(session, pid, assignee=None, pending=1)
    await _route_with_instances(session, other, assignee=None, pending=4)

    reading = await kpis.compute("approvals_held_now", session, project_id=pid)
    assert reading.value == Decimal("3")
    assert reading.breakdown["by_holder"] == {"O": 2, "design_lead": 1}
    assert reading.breakdown["by_role"] == {"design_lead": 3}


@pytest.mark.asyncio
async def test_approval_lag_reads_held_time_per_role(session: AsyncSession) -> None:
    from app.modules.approval_routes.models import Instance, Route, Step, StepState

    pid = await _project(session)
    route = Route(name="Lag route", target_kind="rfi", project_id=pid)
    session.add(route)
    await session.flush()
    step = Step(route_id=route.id, ordinal=1, approver_role="engineer")
    session.add(step)
    await session.flush()
    start = datetime.now(UTC) - timedelta(days=10)
    for held_days in (2, 4):
        inst = Instance(
            route_id=route.id,
            target_kind="rfi",
            target_id=uuid.uuid4(),
            started_at=start,
            completed_at=start + timedelta(days=held_days),
            status="approved",
        )
        session.add(inst)
        await session.flush()
        session.add(
            StepState(
                instance_id=inst.id,
                step_id=step.id,
                decision="approved",
                decided_at=start + timedelta(days=held_days),
                approver_user_id=OWNER_ID,
            )
        )
    await session.flush()

    reading = await kpis.compute("approval_lag_days", session, project_id=pid)
    assert reading.source_record_count == 2
    assert reading.value == Decimal("3.0")
    assert reading.breakdown["by_role"]["engineer"] == 3.0


@pytest.mark.asyncio
async def test_overdue_issues_grouped_by_owner_company(session: AsyncSession) -> None:
    from app.modules.contacts.models import Contact
    from app.modules.punchlist.models import PunchItem

    pid, other = await _project(session), await _project(session)
    contact_a = Contact(contact_type="subcontractor", company_name="Contractor A")
    contact_b = Contact(contact_type="subcontractor", company_name="Contractor B", user_id=OWNER_ID)
    session.add_all([contact_a, contact_b])
    await session.flush()
    past = datetime.now(UTC) - timedelta(days=5)
    for project, owner in (
        (pid, str(contact_a.id)),
        (pid, str(contact_a.id)),
        (pid, str(OWNER_ID)),  # a user who is a contact of Contractor B
        (pid, None),
        (other, str(contact_a.id)),
    ):
        session.add(PunchItem(project_id=project, title="Fix", status="open", due_date=past, assigned_to=owner))
    session.add(PunchItem(project_id=pid, title="Done", status="closed", due_date=past, assigned_to=str(contact_a.id)))
    await session.flush()

    reading = await kpis.compute("overdue_issues_by_company", session, project_id=pid)
    assert reading.value == Decimal("4")
    assert reading.breakdown["by_company"] == {"Contractor A": 2, "Contractor B": 1, "unassigned": 1}
    assert reading.breakdown["by_module"] == {"punchlist": 4}


async def _container(session: AsyncSession, pid: uuid.UUID) -> uuid.UUID:
    from app.modules.cde.models import DocumentContainer

    c = DocumentContainer(project_id=pid, container_code=f"C-{_n()}", title="Drawing")
    session.add(c)
    await session.flush()
    return c.id


@pytest.mark.asyncio
async def test_cde_published_per_week_over_the_window(session: AsyncSession) -> None:
    from app.modules.cde.models import StateTransition

    pid, other = await _project(session), await _project(session)
    now = datetime.now(UTC)
    for project, to_state, ago in (
        (pid, "published", 3),
        (pid, "published", 10),
        (pid, "shared", 3),
        (pid, "published", 200),  # outside the default window
        (other, "published", 3),
    ):
        cid = await _container(session, project)
        session.add(
            StateTransition(
                container_id=cid, from_state="shared", to_state=to_state, transitioned_at=now - timedelta(days=ago)
            )
        )
    await session.flush()

    reading = await kpis.compute("cde_published_per_week", session, project_id=pid)
    assert reading.source_record_count == 2
    assert reading.value == Decimal(str(round(2 / 12, 2)))
    assert sum(reading.breakdown["by_week"].values()) == 2


@pytest.mark.asyncio
async def test_cde_rejection_rate_reads_the_projects_review_route(session: AsyncSession) -> None:
    from app.modules.approval_routes.models import Instance, Route
    from app.modules.cde.models import CdeSettings

    pid = await _project(session)
    review = Route(name="CDE review", target_kind="submittal", project_id=pid)
    unrelated = Route(name="Other", target_kind="submittal", project_id=pid)
    session.add_all([review, unrelated])
    await session.flush()
    session.add(CdeSettings(project_id=pid, review_route_id=review.id))
    done = datetime.now(UTC) - timedelta(days=1)
    for route, status in (
        (review, "approved"),
        (review, "approved"),
        (review, "approved"),
        (review, "rejected"),
        (review, "pending"),
        (unrelated, "rejected"),
    ):
        session.add(
            Instance(
                route_id=route.id,
                target_kind="submittal",
                target_id=uuid.uuid4(),
                started_at=done - timedelta(days=2),
                completed_at=None if status == "pending" else done,
                status=status,
            )
        )
    await session.flush()

    reading = await kpis.compute("cde_rejection_rate_pct", session, project_id=pid)
    assert reading.value == Decimal("25.0")
    assert reading.breakdown == {"rejected": 1, "decided": 4}


@pytest.mark.asyncio
async def test_portfolio_reading_is_limited_to_allowed_projects(session: AsyncSession) -> None:
    pid, other = await _project(session), await _project(session)
    await _asbuilt(session, pid, "verified", "mep", None)
    await _asbuilt(session, other, "draft", "mep", None)
    await session.flush()
    reading = await kpis.compute("asbuilt_readiness_pct", session, allowed_project_ids={pid})
    assert reading.value == Decimal("100.0")
    empty = await kpis.compute("hold_gates_blocking", session, allowed_project_ids=set())
    assert empty.value == Decimal("0")
