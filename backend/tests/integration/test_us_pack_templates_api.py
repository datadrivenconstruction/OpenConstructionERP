# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""US pool, ADU and landscape templates reach the Assembly Library, and the auxiliary flag survives apply."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from tests.integration.test_boq_branches_api import _register, client  # noqa: F401


@pytest.mark.asyncio
async def test_us_templates_are_seeded_and_apply_keeps_the_auxiliary_flag(client: AsyncClient) -> None:  # noqa: F811
    auth, _ = await _register(client, role="editor")
    listing = await client.get("/api/v1/assemblies/templates/?tag=adu&limit=50", headers=auth)
    assert listing.status_code == 200, listing.text
    names = {t["name"]: t for t in listing.json()["items"]}
    template = names["US detached ADU, wood frame on slab, per sf"]
    assert {c.get("material_role") for c in template["components"]} >= {"auxiliary", None}

    pools = await client.get("/api/v1/assemblies/templates/?category=pool&limit=50", headers=auth)
    assert len(pools.json()["items"]) >= 4
    landscape = await client.get("/api/v1/assemblies/templates/?category=landscape&limit=50", headers=auth)
    assert len(landscape.json()["items"]) >= 7

    project = await client.post(
        "/api/v1/projects/", json={"name": "ADU pilot", "description": "", "currency": "USD"}, headers=auth
    )
    assert project.status_code == 201, project.text
    applied = await client.post(
        f"/api/v1/assemblies/templates/{template['id']}/apply",
        json={"project_id": project.json()["id"], "quantity": 600},
        headers=auth,
    )
    assert applied.status_code == 200, applied.text
    flagged = [c for c in applied.json()["components"] if c.get("material_role") == "auxiliary"]
    assert flagged and all(c["role"] == "material" for c in flagged)
