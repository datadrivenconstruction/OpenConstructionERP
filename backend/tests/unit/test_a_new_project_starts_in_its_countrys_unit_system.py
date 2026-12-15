"""A project starts in the unit system its country trades in, and can be changed."""

from __future__ import annotations

import pytest

from app.core.unit_system import default_unit_system
from app.modules.projects.router import unit_system_default


@pytest.mark.parametrize("code", ["US", "us", " LR ", "MM"])
def test_imperial_countries(code: str) -> None:
    assert default_unit_system(code) == "imperial"


@pytest.mark.parametrize("code", ["DE", "GB", "CA", "AU", "", None, "ZZ"])
def test_everyone_else_is_metric(code: str | None) -> None:
    assert default_unit_system(code) == "metric"


@pytest.mark.asyncio
async def test_endpoint_reads_country_then_region() -> None:
    assert await unit_system_default("u", country_code="US", region=None) == {"unit_system": "imperial"}
    assert await unit_system_default("u", country_code=None, region="Myanmar") == {"unit_system": "imperial"}
    assert await unit_system_default("u", country_code=None, region="Germany") == {"unit_system": "metric"}
    assert await unit_system_default("u", country_code=None, region=None) == {"unit_system": "metric"}


def test_create_payload_rejects_an_unknown_unit_system() -> None:
    from pydantic import ValidationError

    from app.modules.projects.schemas import ProjectCreate

    assert ProjectCreate(name="p", unit_system="imperial").unit_system == "imperial"
    assert ProjectCreate(name="p").unit_system is None
    with pytest.raises(ValidationError):
        ProjectCreate(name="p", unit_system="furlongs")


# ── Through project creation, on PostgreSQL (one insert, no follow-up update) ──


@pytest.fixture(autouse=True)
def _clear_codes() -> None:
    from app.modules.projects import service as svc

    svc._PROJECT_CODE_RESERVED.clear()


async def _create(country: str | None, unit_system: str | None, monkeypatch: pytest.MonkeyPatch) -> dict:
    import uuid

    from app.config import Settings
    from app.core.partner_pack import discovery
    from app.modules.projects.schemas import ProjectCreate
    from app.modules.projects.service import ProjectService
    from app.modules.users.models import User
    from tests._pg import transactional_session

    monkeypatch.setattr(discovery, "get_active_pack", lambda: None)
    async with transactional_session() as s:
        user = User(email=f"o-{uuid.uuid4().hex}@test.local", hashed_password="x", full_name="O")
        s.add(user)
        await s.flush()
        payload = {"name": "P", "region": "", "country_code": country, "unit_system": unit_system}
        project = await ProjectService(s, Settings(_env_file=None)).create_project(
            ProjectCreate(**{k: v for k, v in payload.items() if v is not None}), user.id
        )
        await s.flush()
        return dict(project.metadata_)


@pytest.mark.asyncio
async def test_create_stores_the_country_default(monkeypatch: pytest.MonkeyPatch) -> None:
    assert (await _create("US", None, monkeypatch))["unit_system"] == "imperial"
    assert (await _create("DE", None, monkeypatch))["unit_system"] == "metric"


@pytest.mark.asyncio
async def test_create_keeps_the_creators_choice_in_the_same_insert(monkeypatch: pytest.MonkeyPatch) -> None:
    meta = await _create("US", "metric", monkeypatch)
    assert meta["unit_system"] == "metric"
    assert meta["unit_system_source"] == "user"
