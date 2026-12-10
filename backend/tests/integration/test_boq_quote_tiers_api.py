# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Quote-tier export through the HTTP API: three variants of one bill, split by cost category."""

from __future__ import annotations

import io

import pytest
from httpx import AsyncClient
from openpyxl import load_workbook

from tests.integration.test_boq_branches_api import _register, client  # noqa: F401


def _resources(tile: str) -> list[dict]:
    return [
        {"type": "material", "name": "Tile", "quantity": 1, "unit_rate": tile, "total": tile},
        {
            "type": "material",
            "name": "Adhesive",
            "quantity": 1,
            "unit_rate": "5",
            "total": "5",
            "metadata": {"material_role": "auxiliary"},
        },
        {"type": "labor", "name": "Tiler", "quantity": 1, "unit_rate": "15", "total": "15"},
    ]


@pytest.mark.asyncio
async def test_three_variants_export_with_the_cost_split(client: AsyncClient) -> None:  # noqa: F811
    auth, _ = await _register(client, role="editor")
    project = await client.post(
        "/api/v1/projects/", json={"name": "Flat", "description": "", "currency": "USD"}, headers=auth
    )
    assert project.status_code == 201, project.text
    boq = await client.post(
        "/api/v1/boq/boqs/", json={"project_id": project.json()["id"], "name": "Main", "description": ""}, headers=auth
    )
    main_id = boq.json()["id"]
    pos = await client.post(
        f"/api/v1/boq/boqs/{main_id}/positions/",
        json={
            "boq_id": main_id,
            "ordinal": "1",
            "description": "Tiling",
            "unit": "m2",
            "quantity": 10,
            "unit_rate": 40,
            "metadata": {"resources": _resources("20")},
        },
        headers=auth,
    )
    assert pos.status_code == 201, pos.text

    ids = {}
    for key, tile in (("low", "20"), ("mid", "40"), ("high", "60")):
        branch = await client.post(f"/api/v1/boq/boqs/{main_id}/branches/", json={"name": key}, headers=auth)
        assert branch.status_code == 201, branch.text
        ids[key] = branch.json()["id"]
        lines = await client.get(f"/api/v1/boq/boqs/{ids[key]}", headers=auth)
        line = lines.json()["positions"][0]
        patched = await client.patch(
            f"/api/v1/boq/positions/{line['id']}",
            json={"unit_rate": float(tile) + 20, "metadata": {**line["metadata"], "resources": _resources(tile)}},
            headers=auth,
        )
        assert patched.status_code == 200, patched.text

    url = f"/api/v1/boq/boqs/{main_id}/quote-tiers/export"
    query = f"low={ids['low']}&mid={ids['mid']}&high={ids['high']}"
    summary = await client.get(f"{url}?{query}&format=xlsx&view=summary", headers=auth)
    assert summary.status_code == 200, summary.text
    sheet = load_workbook(io.BytesIO(summary.content)).active
    rows = [[c for c in r] for r in sheet.iter_rows(values_only=True)]
    flat = [str(c) for r in rows for c in r if c is not None]
    assert any("Auxiliary" in c for c in flat) and any("Labour" in c for c in flat)
    main_row = next(r for r in rows if r[0] and "Main" in str(r[0]))
    assert [float(v) for v in main_row[1:4]] == [200.0, 400.0, 600.0]

    for fmt, magic in (("pdf", b"%PDF"), ("xlsx", b"PK")):
        out = await client.get(f"{url}?{query}&format={fmt}&view=positions", headers=auth)
        assert out.status_code == 200 and out.content[:4].startswith(magic)

    one = await client.get(f"{url}?low={ids['low']}", headers=auth)
    assert one.status_code == 422

    stranger, _ = await _register(client, role="editor")
    denied = await client.get(f"{url}?{query}", headers=stranger)
    assert denied.status_code in (403, 404)
