# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""Location at a sheet point: geometry edge cases, the service, the endpoint and the punch pin."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests._pg import transactional_session

import app.core.audit_log  # noqa: F401 - registers ActivityLog with Base
from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.locations.geometry import point_in_polygon, polygon_area
from app.modules.locations.models import ProjectLocation
from app.modules.locations.permissions import register_locations_permissions
from app.modules.locations.router import router as locations_router
from app.modules.locations.schemas import LocationCreate
from app.modules.locations.service import LocationService, location_id_at_point, locations_at_point
from app.modules.projects.models import Project
from app.modules.users.models import User

SQUARE = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
INNER = [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]
# U shape: the notch (0.4..0.6, 0.4..1.0) is outside.
U_SHAPE = [[0, 0], [1, 0], [1, 1], [0.6, 1], [0.6, 0.4], [0.4, 0.4], [0.4, 1], [0, 1]]


def test_inside_and_outside():
    assert point_in_polygon(0.5, 0.5, SQUARE)
    assert not point_in_polygon(1.5, 0.5, SQUARE)
    assert not point_in_polygon(0.5, -0.1, SQUARE)


def test_boundary_and_vertex_count_as_inside():
    assert point_in_polygon(0.5, 0.0, SQUARE)
    assert point_in_polygon(1.0, 0.5, SQUARE)
    assert point_in_polygon(0.0, 0.0, SQUARE)
    assert point_in_polygon(1.0, 1.0, SQUARE)
    assert not point_in_polygon(1.0000001, 0.5, SQUARE)


def test_concave_notch_is_outside():
    assert point_in_polygon(0.2, 0.8, U_SHAPE)
    assert point_in_polygon(0.5, 0.2, U_SHAPE)
    assert not point_in_polygon(0.5, 0.8, U_SHAPE)
    assert point_in_polygon(0.5, 0.4, U_SHAPE)  # on the notch floor


def test_ray_through_vertex_is_counted_once():
    diamond = [[0.5, 0.0], [1.0, 0.5], [0.5, 1.0], [0.0, 0.5]]
    assert point_in_polygon(0.3, 0.5, diamond)
    assert not point_in_polygon(1.2, 0.5, diamond)


def test_degenerate_rings_contain_nothing():
    assert not point_in_polygon(0.5, 0.5, [])
    assert not point_in_polygon(0.5, 0.5, [[0, 0], [1, 1]])
    assert not point_in_polygon(0.5, 0.5, [[0, 0], [1, 1], [0, 0]])


def test_closed_ring_and_orientation():
    assert point_in_polygon(0.5, 0.5, [*SQUARE, SQUARE[0]])
    assert point_in_polygon(0.5, 0.5, SQUARE[::-1])


def test_area():
    assert polygon_area(SQUARE) == pytest.approx(1.0)
    assert polygon_area(SQUARE[::-1]) == pytest.approx(1.0)
    assert polygon_area([[0, 0], [1, 1]]) == 0.0


def _loc(code, polygon, parent=None, doc="doc-1", page=1):
    return ProjectLocation(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        parent_id=parent.id if parent else None,
        kind="zone",
        code=code,
        name=code,
        sheet_document_id=doc,
        sheet_page=page,
        polygon=polygon,
    )


def test_nested_zones_pick_the_deepest_then_smallest():
    outer = _loc("OUT", SQUARE)
    inner = _loc("IN", INNER, parent=outer)
    hits = locations_at_point([outer, inner], "doc-1", 1, 0.5, 0.5)
    assert [h.code for h in hits] == ["IN", "OUT"]
    assert [h.code for h in locations_at_point([outer, inner], "doc-1", 1, 0.1, 0.1)] == ["OUT"]


def test_same_depth_overlap_prefers_the_smaller_outline():
    big = _loc("BIG", SQUARE)
    small = _loc("SMALL", [[0.4, 0.4], [0.6, 0.4], [0.6, 0.6], [0.4, 0.6]])
    assert locations_at_point([big, small], "doc-1", 1, 0.5, 0.5)[0].code == "SMALL"


def test_other_sheet_or_page_never_matches():
    zone = _loc("Z", SQUARE, doc="doc-1", page=2)
    assert locations_at_point([zone], "doc-1", 1, 0.5, 0.5) == []
    assert locations_at_point([zone], "doc-2", 2, 0.5, 0.5) == []
    assert locations_at_point([zone], "doc-1", 2, 0.5, 0.5) == [zone]
    assert locations_at_point([_loc("N", None)], "doc-1", 1, 0.5, 0.5) == []


@pytest_asyncio.fixture
async def env() -> AsyncIterator[tuple[AsyncClient, object, Project, User]]:
    register_locations_permissions()
    async with transactional_session() as session:
        user = User(email=f"pt-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
        session.add(user)
        await session.flush()
        project = Project(name="Tower", owner_id=user.id, currency="EUR", region="DACH")
        session.add(project)
        await session.flush()
        await session.commit()
        app = FastAPI()
        app.include_router(locations_router, prefix="/v1/locations")

        async def _session():
            yield session

        app.dependency_overrides[get_session] = _session
        app.dependency_overrides[get_current_user_id] = lambda: str(user.id)
        app.dependency_overrides[get_current_user_payload] = lambda: {
            "sub": str(user.id),
            "role": "admin",
            "permissions": [],
        }
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c, session, project, user


async def _zones(session, project):
    svc = LocationService(session)
    lvl = await svc.create(LocationCreate(project_id=project.id, kind="level", code="L1", name="L1"))
    outer = await svc.create(
        LocationCreate(
            project_id=project.id,
            parent_id=lvl.id,
            kind="zone",
            code="ZO",
            name="Outer",
            sheet_document_id="doc-1",
            sheet_page=1,
            polygon=SQUARE,
        )
    )
    inner = await svc.create(
        LocationCreate(
            project_id=project.id,
            parent_id=outer.id,
            kind="room",
            code="RI",
            name="Inner",
            sheet_document_id="doc-1",
            sheet_page=1,
            polygon=INNER,
        )
    )
    return outer, inner


@pytest.mark.asyncio
async def test_endpoint_returns_deepest_and_chain(env):
    c, session, project, _ = env
    outer, inner = await _zones(session, project)
    params = {"project_id": str(project.id), "document_id": "doc-1", "page": 1}
    r = await c.get("/v1/locations/at-point", params={**params, "x": 0.5, "y": 0.5})
    assert r.status_code == 200
    body = r.json()
    assert body["location"]["id"] == str(inner.id)
    assert [m["id"] for m in body["matches"]] == [str(inner.id), str(outer.id)]
    r = await c.get("/v1/locations/at-point", params={**params, "x": 0.1, "y": 0.5})
    assert r.json()["location"]["id"] == str(outer.id)
    r = await c.get("/v1/locations/at-point", params={**params, "x": 0.2, "y": 0.5})  # inner edge
    assert r.json()["location"]["id"] == str(inner.id)


@pytest.mark.asyncio
async def test_endpoint_no_match_and_validation(env):
    c, session, project, _ = env
    await _zones(session, project)
    base = {"project_id": str(project.id), "x": 0.5, "y": 0.5}
    r = await c.get("/v1/locations/at-point", params={**base, "document_id": "other"})
    assert r.status_code == 200
    assert r.json() == {"location": None, "matches": []}
    r = await c.get("/v1/locations/at-point", params={**base, "document_id": "doc-1", "x": 2})
    assert r.status_code == 422
    r = await c.get("/v1/locations/at-point", params={**base, "project_id": str(uuid.uuid4()), "document_id": "doc-1"})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_pin_helper_ignores_incomplete_pins(env):
    _, session, project, _ = env
    _, inner = await _zones(session, project)
    assert await location_id_at_point(session, project.id, "doc-1", None, 0.5, 0.5) == inner.id
    assert await location_id_at_point(session, project.id, None, 1, 0.5, 0.5) is None
    assert await location_id_at_point(session, project.id, "doc-1", 1, None, 0.5) is None


@pytest.mark.asyncio
async def test_punch_pin_fills_location_only_when_empty(env):
    from app.modules.punchlist.schemas import PunchItemCreate
    from app.modules.punchlist.service import PunchListService

    _, session, project, user = env
    outer, inner = await _zones(session, project)
    svc = PunchListService(session)
    item = await svc.create_item(
        PunchItemCreate(
            project_id=project.id, title="Crack", document_id="doc-1", page=1, location_x=0.5, location_y=0.5
        ),
        str(user.id),
    )
    assert item.location_id == inner.id
    plain = await svc.create_item(PunchItemCreate(project_id=project.id, title="Plain"), str(user.id))
    assert plain.location_id is None
    pinned = await svc.pin_to_sheet(plain.id, document_id="doc-1", page=1, location_x=0.1, location_y=0.5)
    assert pinned.location_id == outer.id
    moved = await svc.pin_to_sheet(plain.id, document_id="doc-1", page=1, location_x=0.5, location_y=0.5)
    assert moved.location_id == outer.id  # an existing location is never overwritten
