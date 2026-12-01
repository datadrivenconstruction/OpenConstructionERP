"""A refresh from the cost spine after cost moved to another WBS element.

The element that no longer receives the cost must drop to zero, so the report
total equals the spine total instead of counting the moved cost twice.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.cvr import spine_rollup
from app.modules.cvr.models import CvrReport
from app.modules.cvr.schemas import CvrLineUpdate
from app.modules.cvr.service import CvrService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

D = Decimal


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as s:
        yield s


async def _report(session: AsyncSession) -> CvrReport:
    user = User(email=f"cvr-mv-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", full_name="CVR", role="admin")
    session.add(user)
    await session.flush()
    proj = Project(name=f"CVR move {uuid.uuid4().hex[:6]}", owner_id=user.id, currency="EUR")
    session.add(proj)
    await session.flush()
    report = CvrReport(project_id=proj.id, period="2026-11", currency="EUR")
    session.add(report)
    await session.flush()
    return report


def _rollup(by_wbs: dict[str, spine_rollup.WbsFigures]) -> spine_rollup.Rollup:
    return spine_rollup.Rollup(by_wbs=by_wbs)


@pytest.fixture
def spine(monkeypatch: pytest.MonkeyPatch) -> dict[str, spine_rollup.Rollup]:
    state: dict[str, spine_rollup.Rollup] = {}

    async def fake_load(_session, _project_id):
        return state["rollup"], "EUR"

    async def fake_labels(_session, _project_id):
        return {}

    monkeypatch.setattr(spine_rollup, "load_rollup", fake_load)
    monkeypatch.setattr(spine_rollup, "wbs_labels", fake_labels)
    return state


async def test_moved_cost_is_not_counted_twice(session: AsyncSession, spine) -> None:
    report = await _report(session)
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    svc = CvrService(session)

    spine["rollup"] = _rollup({a: spine_rollup.WbsFigures(cost_to_date=D("100"), committed_cost=D("40"), positions=1)})
    await svc.populate_from_spine(report.id)

    spine["rollup"] = _rollup({b: spine_rollup.WbsFigures(cost_to_date=D("100"), committed_cost=D("40"), positions=1)})
    out = await svc.populate_from_spine(report.id)

    by_key = {ln.metadata_["wbs_key"]: ln for ln in out["lines"]}
    assert by_key[b].cost_to_date == D("100.00")
    assert by_key[a].cost_to_date == D("0.00")
    assert by_key[a].committed_cost == D("0.00")
    assert by_key[a].forecast_cost == D("0.00")
    assert sum(ln.cost_to_date for ln in out["lines"]) == out["totals"]["cost_to_date"] == D("100.00")


async def test_a_hand_edit_on_an_element_no_longer_fed_is_kept(session: AsyncSession, spine) -> None:
    report = await _report(session)
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    svc = CvrService(session)

    spine["rollup"] = _rollup({a: spine_rollup.WbsFigures(cost_to_date=D("100"), value_to_date=D("50"))})
    first = await svc.populate_from_spine(report.id)
    line_a = first["lines"][0]
    await svc.update_line(line_a.id, CvrLineUpdate(value_to_date=D("80"), accruals=D("7")))

    spine["rollup"] = _rollup({b: spine_rollup.WbsFigures(cost_to_date=D("100"))})
    out = await svc.populate_from_spine(report.id)

    stale = next(ln for ln in out["lines"] if ln.id == line_a.id)
    assert stale.cost_to_date == D("0.00")
    assert stale.value_to_date == D("80.00")
    assert stale.accruals == D("7.00")
