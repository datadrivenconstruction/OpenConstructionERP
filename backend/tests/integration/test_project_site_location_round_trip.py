"""A project site address is saved and read back whether or not it could be geocoded."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests._pg import isolated_engine


@pytest_asyncio.fixture
async def temp_engine_and_factory():
    """Per-test throwaway PostgreSQL database, cloned from the schema-loaded template.

    The app under test opens its own sessions via the ``get_session`` override, so
    the test and the app run on separate connections that must see each other's
    commits - hence a real throwaway database rather than a savepoint-rolled-back
    shared session.
    """
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        yield engine, factory


_current_user_payload: dict[str, str] = {}


@pytest_asyncio.fixture
async def app(temp_engine_and_factory) -> AsyncGenerator[FastAPI, None]:
    _engine, factory = temp_engine_and_factory

    from app.dependencies import (
        get_current_user_id,
        get_current_user_payload,
        get_session,
    )
    from app.modules.projects.router import router as projects_router

    fastapi_app = FastAPI()
    fastapi_app.include_router(projects_router, prefix="/api/v1/projects")

    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def _override_payload() -> dict[str, str]:
        return dict(_current_user_payload)

    async def _override_user_id() -> str:
        return _current_user_payload.get("sub", "")

    fastapi_app.dependency_overrides[get_session] = _override_session
    fastapi_app.dependency_overrides[get_current_user_payload] = _override_payload
    fastapi_app.dependency_overrides[get_current_user_id] = _override_user_id

    yield fastapi_app


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncGenerator[AsyncClient, None]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def _set_acting_user(user_id: uuid.UUID, role: str = "estimator") -> None:
    _current_user_payload.clear()
    _current_user_payload["sub"] = str(user_id)
    _current_user_payload["role"] = role


async def _seed_user(factory: async_sessionmaker[AsyncSession]) -> uuid.UUID:
    from app.modules.users.models import User

    user = User(
        id=uuid.uuid4(),
        email=f"site-{uuid.uuid4().hex[:6]}@geo.io",
        hashed_password="x" * 60,
        full_name="Site Owner",
        role="estimator",
        locale="en",
        is_active=True,
        metadata_={},
    )
    async with factory() as session:
        session.add(user)
        await session.commit()
    return user.id


async def _new_project(client: AsyncClient, address: dict | None) -> dict:
    resp = await client.post(
        "/api/v1/projects/",
        json={"name": f"Biogas {uuid.uuid4().hex[:6]}", "currency": "USD", "region": "US", "address": address},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_a_typed_address_with_no_country_is_saved_and_read_back(client, temp_engine_and_factory) -> None:
    _set_acting_user(await _seed_user(temp_engine_and_factory[1]))
    created = await _new_project(client, {"street": "6545 W 400 N, Center Township, IN 46115"})
    got = (await client.get(f"/api/v1/projects/{created['id']}")).json()
    assert got["address"]["street"] == "6545 W 400 N, Center Township, IN 46115"


@pytest.mark.asyncio
async def test_pasted_coordinates_set_on_edit_are_saved_as_numbers(client, temp_engine_and_factory) -> None:
    _set_acting_user(await _seed_user(temp_engine_and_factory[1]))
    created = await _new_project(client, None)
    resp = await client.patch(
        f"/api/v1/projects/{created['id']}",
        json={"address": {"lat": "39.6213", "lon": "-86.0577", "coord_source": "pin"}},
    )
    assert resp.status_code == 200, resp.text
    addr = (await client.get(f"/api/v1/projects/{created['id']}")).json()["address"]
    assert addr["lat"] == pytest.approx(39.6213)
    assert addr["lng"] == pytest.approx(-86.0577)
    assert "lon" not in addr


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [{"lat": 95, "lng": 10}, {"lat": 40, "lng": "east"}, {"lat": 40}])
async def test_a_point_no_map_can_show_is_refused(client, temp_engine_and_factory, bad: dict) -> None:
    _set_acting_user(await _seed_user(temp_engine_and_factory[1]))
    created = await _new_project(client, {"street": "1 Main St"})
    resp = await client.patch(f"/api/v1/projects/{created['id']}", json={"address": bad})
    assert resp.status_code == 422
