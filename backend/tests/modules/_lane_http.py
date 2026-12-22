"""Minimal in-process HTTP harness for module routers on the shared PostgreSQL test cluster."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.projects.models import Project
from app.modules.users.models import User


def make_app(router, prefix: str, session, caller: uuid.UUID, role: str = "admin") -> FastAPI:
    app = FastAPI()
    app.include_router(router, prefix=prefix)

    async def _session():
        yield session

    async def _uid() -> str:
        return str(caller)

    async def _payload() -> dict:
        return {"sub": str(caller), "role": role, "permissions": []}

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = _uid
    app.dependency_overrides[get_current_user_payload] = _payload
    return app


@asynccontextmanager
async def http(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def make_user(session, role: str = "editor") -> User:
    user = User(email=f"lane-{uuid.uuid4().hex[:10]}@example.com", hashed_password="x", role=role)
    session.add(user)
    await session.flush()
    return user


# Two country packs: a German EUR project and a US USD one; a third with a 0-decimal currency.
PACKS = (
    {"country_code": "DE", "currency": "EUR", "locale": "de", "region": "DACH"},
    {"country_code": "US", "currency": "USD", "locale": "en", "region": "US"},
    {"country_code": "JP", "currency": "JPY", "locale": "ja", "region": "APAC"},
)


async def make_project(session, owner: User, pack: dict) -> Project:
    project = Project(name=f"P-{pack['country_code']}-{uuid.uuid4().hex[:5]}", owner_id=owner.id, **pack)
    session.add(project)
    await session.flush()
    await session.commit()
    return project
