"""PATCH /projects/{id} with an explicit null on a required field leaves it unchanged.

A form that sends back an empty status or name used to reach the database as
NULL on a NOT NULL column and answer 500.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.dependencies import get_current_user_payload, get_session
from app.modules.projects import router as projects_router
from app.modules.projects.schemas import ProjectCreate
from app.modules.projects.service import ProjectService
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


@pytest.mark.asyncio
async def test_null_status_and_name_keep_the_stored_values(session):
    owner = User(email=f"n-{uuid.uuid4().hex}@test.local", hashed_password="x", full_name="U", role="editor")
    session.add(owner)
    await session.flush()
    project = await ProjectService(session, Settings(_env_file=None)).create_project(
        ProjectCreate(name="Depot", currency="EUR"), owner.id
    )

    app = FastAPI()
    app.include_router(projects_router.router, prefix="/projects")

    async def current_session():
        yield session

    app.dependency_overrides[get_session] = current_session
    app.dependency_overrides[get_current_user_payload] = lambda: {
        "sub": str(owner.id),
        "role": "editor",
        "permissions": ["*"],
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.patch(
            f"/projects/{project.id}",
            json={"status": None, "name": None, "currency": None, "description": "Phase 2"},
        )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["status"], body["name"], body["currency"]) == ("active", "Depot", "EUR")
    assert body["description"] == "Phase 2"


@pytest.mark.parametrize("value", ["", "  ", "deleted", "in_review", "ACTIVE!"])
def test_an_unknown_or_empty_status_is_refused(value):
    from pydantic import ValidationError

    from app.modules.projects.schemas import ProjectUpdate

    with pytest.raises(ValidationError):
        ProjectUpdate(status=value)


@pytest.mark.parametrize("value", ["active", "on_hold", "finished", "cancelled", "archived", " finished "])
def test_a_known_status_is_accepted(value):
    from app.modules.projects.schemas import ProjectUpdate

    assert ProjectUpdate(status=value).status == value.strip()
