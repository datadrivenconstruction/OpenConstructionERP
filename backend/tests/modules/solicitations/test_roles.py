# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Who may approve a pre-bid estimate, decide an award and confirm a bond release: manager and above."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.projects.models import Project
from app.modules.solicitations.permissions import register_solicitations_permissions
from app.modules.solicitations.router import router
from app.modules.solicitations.schemas import AwardSet, BondCreate, EstimateCreate, SolicitationCreate
from app.modules.solicitations.service import SolicitationsService
from app.modules.users.models import User
from tests._pg import isolated_engine


@pytest_asyncio.fixture
async def ctx():
    register_solicitations_permissions()
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            svc = SolicitationsService(session)
            sol = await svc.create_solicitation(SolicitationCreate(title="Bridge", currency="USD"), "u")
            await svc.approve_estimating(sol.id, "u")
            yield SimpleNamespace(
                session=session,
                svc=svc,
                sol=sol,
                estimate=await svc.create_estimate(sol.id, EstimateCreate(), "u"),
                bond=await svc.create_bond(BondCreate(solicitation_id=sol.id, reference="BB-1", currency="USD"), "u"),
            )


@asynccontextmanager
async def _as(ctx, role: str):
    """A client signed in with ``role`` that owns one project."""
    user = User(email=f"{role}-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role=role)
    ctx.session.add(user)
    await ctx.session.flush()
    project = Project(name="Job", owner_id=user.id, currency="USD")
    ctx.session.add(project)
    await ctx.session.flush()

    async def _session():
        yield ctx.session

    app = FastAPI()
    app.include_router(router, prefix="/s")
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = lambda: str(user.id)
    app.dependency_overrides[get_current_user_payload] = lambda: {"sub": str(user.id), "role": role, "permissions": []}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        client.project_id = str(project.id)
        yield client


@pytest.mark.asyncio
@pytest.mark.parametrize(("role", "allowed"), [("viewer", False), ("editor", False), ("manager", True)])
async def test_approving_an_estimate_needs_a_manager(ctx, role, allowed) -> None:
    async with _as(ctx, role) as client:
        resp = await client.post(f"/s/estimates/{ctx.estimate.id}/approve/")
    assert resp.status_code == (200 if allowed else 403), resp.text
    assert ctx.estimate.status == ("approved" if allowed else "draft")


@pytest.mark.asyncio
@pytest.mark.parametrize(("role", "allowed"), [("viewer", False), ("editor", False), ("manager", True)])
async def test_recording_changing_and_deleting_an_award_needs_a_manager(ctx, role, allowed) -> None:
    url = f"/s/{ctx.sol.id}/awards/"
    async with _as(ctx, role) as client:
        recorded = await client.put(url, json={"lot_code": "L1", "awardee_name": "Acme"})
        assert recorded.status_code == (200 if allowed else 403), recorded.text
        assert len(await ctx.svc.list_awards(ctx.sol.id)) == (1 if allowed else 0)

        award = await ctx.svc.set_award(ctx.sol.id, AwardSet(lot_code="L1", awardee_name="Acme"))
        changed = await client.put(url, json={"lot_code": "L1", "awardee_name": "Best Co"})
        assert changed.status_code == (200 if allowed else 403), changed.text
        assert award.awardee_name == ("Best Co" if allowed else "Acme")

        deleted = await client.delete(f"{url}{award.id}/")
        assert deleted.status_code == (204 if allowed else 403), deleted.text
    assert len(await ctx.svc.list_awards(ctx.sol.id)) == (0 if allowed else 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(("role", "allowed"), [("viewer", False), ("editor", False), ("manager", True)])
async def test_confirming_a_release_needs_a_manager(ctx, role, allowed) -> None:
    async with _as(ctx, role) as client:
        resp = await client.post(f"/s/bonds/{ctx.bond.id}/confirm-release/", json={})
    assert resp.status_code == (200 if allowed else 403), resp.text
    assert ctx.bond.release_status == ("released_confirmed" if allowed else "held")


@pytest.mark.asyncio
async def test_a_viewer_reads_the_whole_module(ctx) -> None:
    sol, estimate, bond = ctx.sol.id, ctx.estimate.id, ctx.bond.id
    paths = ["", "capacity/", "surety-programs/", "bonds/", f"bonds/{bond}/", f"estimates/{estimate}/", f"{sol}/"]
    paths += [f"{sol}/{part}/" for part in ("offers", "documents", "awards", "results", "validation", "estimates")]
    async with _as(ctx, "viewer") as client:
        codes = {path: (await client.get(f"/s/{path}")).status_code for path in paths}
    assert codes == dict.fromkeys(paths, 200)


@pytest.mark.asyncio
async def test_an_editor_keeps_the_rest_and_writes_no_award_by_it(ctx) -> None:
    await ctx.svc.approve_estimate(ctx.estimate.id, "manager")
    async with _as(ctx, "editor") as client:
        requested = await client.post(f"/s/bonds/{ctx.bond.id}/request-release/")
        result = await client.put(f"/s/{ctx.sol.id}/our-result/", json={"our_result": "won"})
        carried = await client.post(f"/s/estimates/{ctx.estimate.id}/promote/", json={"project_id": client.project_id})
    assert (requested.status_code, result.status_code, carried.status_code) == (200, 200, 200), carried.text
    assert ctx.bond.release_status == "release_requested"
    assert await ctx.svc.list_awards(ctx.sol.id) == []


@pytest.mark.asyncio
async def test_a_solicitation_filed_under_a_project_is_closed_to_outsiders(ctx) -> None:
    async with _as(ctx, "manager") as owner:
        ctx.sol.project_id = uuid.UUID(owner.project_id)
        await ctx.session.flush()
        for path in (f"/s/{ctx.sol.id}/", f"/s/bonds/{ctx.bond.id}/", f"/s/estimates/{ctx.estimate.id}/"):
            assert (await owner.get(path)).status_code == 200, path
        assert (await owner.get("/s/")).json()["total"] == 1
    async with _as(ctx, "manager") as outsider:
        for path in (
            f"/s/{ctx.sol.id}/",
            f"/s/{ctx.sol.id}/offers/",
            f"/s/{ctx.sol.id}/results/",
            f"/s/bonds/{ctx.bond.id}/",
            f"/s/bonds/{ctx.bond.id}/estimating-cost/",
            f"/s/estimates/{ctx.estimate.id}/",
        ):
            assert (await outsider.get(path)).status_code == 404, path
        patch = await outsider.patch(f"/s/{ctx.sol.id}/", json={"title": "Taken"})
        approve = await outsider.post(f"/s/estimates/{ctx.estimate.id}/approve/")
        bond = await outsider.post(
            "/s/bonds/", json={"solicitation_id": str(ctx.sol.id), "reference": "BB-2", "currency": "USD"}
        )
        assert [r.status_code for r in (patch, approve, bond)] == [404, 404, 404]
        assert (await outsider.get("/s/")).json()["total"] == 0
        assert (await outsider.get("/s/bonds/")).json()["total"] == 0
        assert (await outsider.get("/s/capacity/")).json()["unassigned_bonds"] == []
    assert ctx.sol.title == "Bridge" and ctx.estimate.status == "draft"


@pytest.mark.asyncio
async def test_a_solicitation_without_a_project_stays_company_level(ctx) -> None:
    async with _as(ctx, "manager") as anyone:
        assert (await anyone.get(f"/s/{ctx.sol.id}/")).status_code == 200
        assert (await anyone.get("/s/bonds/")).json()["total"] == 1
