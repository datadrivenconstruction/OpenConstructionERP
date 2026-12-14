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
