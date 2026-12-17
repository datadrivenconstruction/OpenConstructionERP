"""A project in the US or Canada can be placed in a state or province."""

from __future__ import annotations

import pytest

from app.core.subdivisions import subdivisions_for
from app.modules.projects.router import project_subdivisions
from app.modules.projects.schemas import ProjectCreate


def test_us_lists_fifty_states_and_dc_with_california() -> None:
    rows = subdivisions_for("us")
    assert len(rows) == 51
    assert {"code": "US-CA", "name": "California"} in rows
    assert {"code": "US-DC", "name": "District of Columbia"} in rows


def test_canada_lists_ten_provinces_and_three_territories() -> None:
    rows = subdivisions_for("CA")
    assert len(rows) == 13
    assert {"code": "CA-ON", "name": "Ontario"} in rows
    assert {"code": "CA-YT", "name": "Yukon"} in rows


@pytest.mark.parametrize("code", ["DE", "", None, "ZZ"])
def test_other_countries_list_none(code: str | None) -> None:
    assert subdivisions_for(code) == []


def test_every_code_is_valid_for_the_project_schema() -> None:
    for cc in ("US", "CA"):
        for row in subdivisions_for(cc):
            assert row["code"].startswith(f"{cc}-")
            assert ProjectCreate(name="p", subdivision_code=row["code"]).subdivision_code == row["code"]


@pytest.mark.asyncio
async def test_endpoint_reads_country_then_region() -> None:
    by_code = await project_subdivisions("u", country_code="US", region=None)
    assert by_code["country_code"] == "US"
    assert any(r["code"] == "US-CA" for r in by_code["subdivisions"])
    by_region = await project_subdivisions("u", country_code=None, region="Canada")
    assert by_region["country_code"] == "CA"
    assert len(by_region["subdivisions"]) == 13
    assert (await project_subdivisions("u", country_code=None, region="Germany"))["subdivisions"] == []
