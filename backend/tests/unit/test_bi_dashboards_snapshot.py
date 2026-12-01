"""Dashboard snapshot to PDF: filed as a document, a CDE revision and a link.

Also pins the sweeper hook that finally fires due report schedules.

Test isolation: a transaction-isolated PostgreSQL session on the shared
schema-loaded ``oe_test_unit`` database, rolled back on teardown.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.bi_dashboards import snapshot, templates
from app.modules.bi_dashboards.models import ReportDefinition
from app.modules.bi_dashboards.service import BIDashboardsService
from tests._pg import transactional_session

OWNER_ID = uuid.uuid4()


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as s:
        from app.modules.users.models import User

        s.add(User(id=OWNER_ID, email=f"snap-{uuid.uuid4().hex[:6]}@test.io", hashed_password="x", full_name="O"))
        await s.flush()
        yield s


async def _snapshot_report(session: AsyncSession, include_in_digest: bool) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    from app.modules.projects.models import Project

    pid = uuid.uuid4()
    session.add(Project(id=pid, name="Snapshot project", owner_id=OWNER_ID, currency="EUR"))
    await session.flush()
    dashboard, _ = await templates.install_template(session, "site_control", pid, OWNER_ID)
    report = ReportDefinition(
        code=f"snap_{uuid.uuid4().hex[:8]}",
        name="Snapshot",
        description="",
        owner_user_id=OWNER_ID,
        source_modules=["oe_bi_dashboards"],
        query_spec_json={
            "kind": snapshot.SNAPSHOT_KIND,
            "dashboard_id": str(dashboard.id),
            "project_id": str(pid),
            "include_in_digest": include_in_digest,
        },
        output_format="xlsx",
        scope="personal",
    )
    session.add(report)
    await session.flush()
    return pid, dashboard.id, report.id


def test_a_snapshot_spec_needs_both_ids() -> None:
    with pytest.raises(ValueError):
        snapshot.snapshot_target({"kind": snapshot.SNAPSHOT_KIND, "dashboard_id": str(uuid.uuid4())})
    did, pid = uuid.uuid4(), uuid.uuid4()
    assert snapshot.snapshot_target({"dashboard_id": str(did)}, pid) == (did, pid)


@pytest.mark.asyncio
async def test_snapshot_is_filed_as_pdf_document_cde_revision_and_link(session: AsyncSession) -> None:
    from app.modules.cde.models import DocumentRevision
    from app.modules.documents.models import Document
    from app.modules.file_references.models import FileReference

    pid, dashboard_id, report_id = await _snapshot_report(session, include_in_digest=False)
    result = await BIDashboardsService(session).run_report(report_id, triggered_by_user_id=OWNER_ID)

    assert result is not None and result.output_format == "pdf"
    assert {r["kpi_code"] for r in result.rows} >= {"asbuilt_readiness_pct", "hold_gates_blocking"}
    docs = (await session.execute(select(Document).where(Document.project_id == pid))).scalars().all()
    assert len(docs) == 1 and docs[0].name.endswith(".pdf")
    link = (
        await session.execute(select(FileReference).where(FileReference.target_id == str(dashboard_id)))
    ).scalar_one()
    assert link.target_type == "dashboard" and link.file_id == str(docs[0].id)
    revisions = (
        (await session.execute(select(DocumentRevision).where(DocumentRevision.document_id == str(docs[0].id))))
        .scalars()
        .all()
    )
    assert len(revisions) == 1


@pytest.mark.asyncio
async def test_snapshot_offered_in_digest_queues_for_a_digest_reader(session: AsyncSession) -> None:
    from app.modules.notifications.models import NotificationDigestQueue, NotificationPreference

    session.add(
        NotificationPreference(user_id=OWNER_ID, event_type=snapshot.DIGEST_EVENT, channel="email", digest="daily")
    )
    await session.flush()
    _pid, _did, report_id = await _snapshot_report(session, include_in_digest=True)
    await BIDashboardsService(session).run_report(report_id, triggered_by_user_id=OWNER_ID)
    queued = (
        (await session.execute(select(NotificationDigestQueue).where(NotificationDigestQueue.user_id == OWNER_ID)))
        .scalars()
        .all()
    )
    assert [q.event_type for q in queued] == [snapshot.DIGEST_EVENT]


@pytest.mark.asyncio
async def test_sweeper_hooks_run_in_their_own_session_and_survive_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.deadlines import sweeper

    commits: list[str] = []

    class _Session:
        async def commit(self) -> None:
            commits.append("commit")

    @asynccontextmanager
    async def _factory():  # noqa: ANN202
        yield _Session()

    async def broken(_s: object) -> None:
        raise RuntimeError("boom")

    async def fine(_s: object) -> None:
        return None

    monkeypatch.setattr(sweeper, "async_session_factory", _factory)
    monkeypatch.setattr(sweeper, "SWEEP_HOOKS", {})
    sweeper.register_sweep_hook("broken", broken)
    sweeper.register_sweep_hook("fine", fine)
    assert await sweeper.run_sweep_hooks() == ["fine"]
    assert commits == ["commit"]
