"""Issue #592 - lines of a BIM-linked section ("ouvrage") take their quantities from its elements (HTTP).

The worked example of the issue: section 02 "Columns" is linked to three
columns; three lines under it inherit them with their own formula:

* concrete ``volume_m3``                       -> 0.45 + 0.45 + 0.60 = 1.5
* rebar    ``volume_m3 * ratio_ha`` (120 imposed) -> 180
* formwork ``perimeter_m * height`` -> C1 has no height: left out and named,
  until ``height = 3`` is imposed -> (1.8 + 1.8 + 2.0) * 3 = 16.8

Also covered: an element linked to the section later reaches every line on
refresh; 400 below no BIM-linked section; 409 on a line with its own
elements unless ``replace_own``; the section itself never gets a quantity
(bug 3); links survive duplicate, branch and snapshot restore (bug 4).

Runs on the per-session PostgreSQL DB of ``backend/tests/conftest.py``; the
new columns land through ``create_all``.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import create_app


@pytest_asyncio.fixture(scope="module")
async def client() -> AsyncClient:
    app = create_app()

    @asynccontextmanager
    async def lifespan_ctx():
        async with app.router.lifespan_context(app):
            yield

    async with lifespan_ctx():
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac


@pytest_asyncio.fixture(scope="module")
async def auth(client: AsyncClient) -> dict[str, str]:
    unique = uuid.uuid4().hex[:8]
    email = f"qli-{unique}@test.io"
    password = f"QLI{unique}9!"
    reg = await client.post(
        "/api/v1/users/auth/register",
        json={"email": email, "password": password, "full_name": "Inherit Link Tester"},
    )
    assert reg.status_code == 201, reg.text

    from sqlalchemy import update as sa_update

    from app.database import async_session_factory
    from app.modules.users.models import User

    async with async_session_factory() as session:
        await session.execute(sa_update(User).where(User.email == email.lower()).values(role="admin", is_active=True))
        await session.commit()

    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


COLUMNS = [
    {"stable_id": "C1", "element_type": "column", "quantities": {"volume_m3": 0.45, "perimeter_m": 1.8}},
    {
        "stable_id": "C2",
        "element_type": "column",
        "quantities": {"volume_m3": 0.45, "perimeter_m": 1.8},
        "properties": {"height": 3},
    },
    {
        "stable_id": "C3",
        "element_type": "column",
        "quantities": {"volume_m3": 0.6, "perimeter_m": 2.0},
        "properties": {"height": 3.5},
    },
    {
        "stable_id": "C4",
        "element_type": "column",
        "quantities": {"volume_m3": 0.5, "perimeter_m": 2.0},
        "properties": {"height": 3},
    },
]


async def _setup(client: AsyncClient, auth: dict[str, str]) -> dict:
    r = await client.post(
        "/api/v1/projects/", json={"name": f"QLI {uuid.uuid4().hex[:6]}", "currency": "EUR"}, headers=auth
    )
    assert r.status_code == 201, r.text
    project_id = r.json()["id"]
    r = await client.post("/api/v1/boq/boqs/", json={"project_id": project_id, "name": "B"}, headers=auth)
    assert r.status_code == 201, r.text
    boq_id = r.json()["id"]

    async def pos(**body) -> dict:
        payload = {"boq_id": boq_id, "quantity": 0.0, "unit_rate": 0.0}
        payload.update(body)
        res = await client.post(f"/api/v1/boq/boqs/{boq_id}/positions/", json=payload, headers=auth)
        assert res.status_code == 201, res.text
        return res.json()

    section = await pos(ordinal="02", description="Columns", unit="section")
    sub = await pos(ordinal="02.01", description="Ground floor", unit="section", parent_id=section["id"])
    concrete = await pos(ordinal="02.01.001", description="Concrete", unit="m3", unit_rate=100.0, parent_id=sub["id"])
    rebar = await pos(ordinal="02.01.002", description="Rebar", unit="kg", unit_rate=2.0, parent_id=sub["id"])
    formwork = await pos(ordinal="02.01.003", description="Formwork", unit="m2", unit_rate=30.0, parent_id=sub["id"])
    loose = await pos(ordinal="03.001", description="Loose line", unit="m3", unit_rate=10.0)

    m = await client.post(
        "/api/v1/bim_hub/",
        json={"project_id": project_id, "name": "M", "version": "1", "status": "ready"},
        headers=auth,
    )
    assert m.status_code == 201, m.text
    model_id = m.json()["id"]
    e = await client.post(f"/api/v1/bim_hub/models/{model_id}/elements/", json={"elements": COLUMNS}, headers=auth)
    assert e.status_code == 201, e.text

    from sqlalchemy import select

    from app.database import async_session_factory
    from app.modules.bim_hub.models import BIMElement

    async with async_session_factory() as session:
        rows = (
            await session.execute(
                select(BIMElement.stable_id, BIMElement.id).where(BIMElement.model_id == uuid.UUID(model_id))
            )
        ).all()
    element_ids = {sid: str(eid) for sid, eid in rows}
    return {
        "project_id": project_id,
        "boq_id": boq_id,
        "model_id": model_id,
        "section": section,
        "concrete": concrete,
        "rebar": rebar,
        "formwork": formwork,
        "loose": loose,
        "element_ids": element_ids,
    }


async def _link_section(client, auth, ctx, stable_ids: list[str]) -> None:
    r = await client.post(
        "/api/v1/bim_hub/links/bulk/",
        json={
            "boq_position_id": ctx["section"]["id"],
            "bim_element_ids": [ctx["element_ids"][s] for s in stable_ids],
        },
        headers=auth,
    )
    assert r.status_code == 201, r.text


async def _inherit(client, auth, position_id: str, formula: str, **extra):
    body = {"element_source": "inherit", "projection_mode": "formula", "formula": formula}
    body.update(extra)
    return await client.post(f"/api/v1/boq/positions/{position_id}/quantity-links/", json=body, headers=auth)


async def _refresh(client, auth, boq_id: str) -> dict[str, dict]:
    r = await client.post(f"/api/v1/boq/boqs/{boq_id}/quantity-links/refresh/", headers=auth)
    assert r.status_code == 200, r.text
    return {row["position_id"]: row for row in r.json()["rows"]}


async def _positions(client, auth, boq_id: str) -> dict[str, dict]:
    r = await client.get(f"/api/v1/boq/boqs/{boq_id}", headers=auth)
    assert r.status_code == 200, r.text
    return {p["id"]: p for p in r.json()["positions"]}


@pytest.mark.asyncio
async def test_ouvrage_lines_inherit_section_elements(client: AsyncClient, auth: dict[str, str]) -> None:
    ctx = await _setup(client, auth)
    await _link_section(client, auth, ctx, ["C1", "C2", "C3"])

    # Bug 3: linking elements to a section never turns it into a priced line.
    section = (await _positions(client, auth, ctx["boq_id"]))[ctx["section"]["id"]]
    assert float(section["quantity"]) == 0.0
    assert section["unit"] == "section"

    r = await _inherit(client, auth, ctx["concrete"]["id"], "volume_m3")
    assert r.status_code == 201, r.text
    concrete_link = r.json()
    assert concrete_link["element_source"] == "inherit"
    assert concrete_link["health"]["ancestor_position_id"] == ctx["section"]["id"]
    assert concrete_link["health"]["kept"] == 3

    r = await _inherit(client, auth, ctx["rebar"]["id"], "volume_m3 * ratio_ha", variable_overrides={"ratio_ha": "120"})
    assert r.status_code == 201, r.text
    rebar_link = r.json()
    r = await _inherit(client, auth, ctx["formwork"]["id"], "perimeter_m * height")
    assert r.status_code == 201, r.text
    formwork_link = r.json()
    # Missing height is recorded at once, not discovered at apply.
    assert formwork_link["health"]["missing_variables"] == ["height"]
    assert formwork_link["health"]["left_out"] == 1

    rows = await _refresh(client, auth, ctx["boq_id"])
    assert float(rows[ctx["concrete"]["id"]]["new_quantity"]) == 1.5
    assert float(rows[ctx["rebar"]["id"]]["new_quantity"]) == 180.0
    formwork_row = rows[ctx["formwork"]["id"]]
    assert float(formwork_row["new_quantity"]) == 12.4  # C2 5.4 + C3 7.0, C1 left out
    assert formwork_row["missing_variables"] == ["height"]
    assert formwork_row["missing_element_ids"] == ["C1"]
    assert formwork_row["element_source"] == "inherit"
    assert formwork_row["inherited_from_position_id"] == ctx["section"]["id"]

    # The BOQ-wide list carries the health for the grid warnings.
    listed = await client.get(f"/api/v1/boq/boqs/{ctx['boq_id']}/quantity-links/", headers=auth)
    assert listed.status_code == 200, listed.text
    by_id = {link["id"]: link for link in listed.json()}
    assert by_id[formwork_link["id"]]["health"]["missing_variables"] == ["height"]

    # Imposing height fixes the formwork line.
    r = await client.patch(
        f"/api/v1/boq/positions/{ctx['formwork']['id']}/quantity-links/{formwork_link['id']}",
        json={"variable_overrides": {"height": "3"}},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    assert r.json()["variable_overrides"] == {"height": "3"}
    assert r.json()["health"]["missing_variables"] == []
    rows = await _refresh(client, auth, ctx["boq_id"])
    assert float(rows[ctx["formwork"]["id"]]["new_quantity"]) == 16.8

    # Nothing written until apply; apply writes and records the source.
    positions = await _positions(client, auth, ctx["boq_id"])
    assert float(positions[ctx["concrete"]["id"]]["quantity"]) == 0.0
    r = await client.post(
        f"/api/v1/boq/boqs/{ctx['boq_id']}/quantity-links/apply/",
        json={"link_ids": [concrete_link["id"], rebar_link["id"], formwork_link["id"]]},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    assert r.json()["applied"] == 3
    positions = await _positions(client, auth, ctx["boq_id"])
    assert float(positions[ctx["concrete"]["id"]]["quantity"]) == 1.5
    assert float(positions[ctx["formwork"]["id"]]["total"]) == 504.0
    prov = positions[ctx["rebar"]["id"]]["metadata"]["model_quantity_pull"]
    assert prov["element_source"] == "inherit"
    assert prov["inherited_from_position_id"] == ctx["section"]["id"]
    assert prov["variable_overrides"] == {"ratio_ha": "120"}

    # A column linked to the section later reaches every line on refresh.
    await _link_section(client, auth, ctx, ["C4"])
    rows = await _refresh(client, auth, ctx["boq_id"])
    assert float(rows[ctx["concrete"]["id"]]["new_quantity"]) == 2.0
    assert rows[ctx["concrete"]["id"]]["status"] == "stale"
    assert float(rows[ctx["rebar"]["id"]]["new_quantity"]) == 240.0

    # Bug 4: duplicate, snapshot restore and branch carry the links.
    dup = await client.post(f"/api/v1/boq/boqs/{ctx['boq_id']}/duplicate/", headers=auth)
    assert dup.status_code in (200, 201), dup.text
    dup_id = dup.json()["id"]
    dup_rows = await _refresh(client, auth, dup_id)
    assert len(dup_rows) == 3
    dup_positions = await _positions(client, auth, dup_id)
    assert all(pid in dup_positions for pid in dup_rows)
    assert sorted(float(r["new_quantity"]) for r in dup_rows.values()) == [2.0, 22.8, 240.0]

    snap = await client.post(f"/api/v1/boq/boqs/{ctx['boq_id']}/snapshots/", json={"name": "s"}, headers=auth)
    assert snap.status_code in (200, 201), snap.text
    restored = await client.post(f"/api/v1/boq/boqs/{ctx['boq_id']}/restore/{snap.json()['id']}", headers=auth)
    assert restored.status_code == 200, restored.text
    restored_rows = await _refresh(client, auth, ctx["boq_id"])
    assert sorted(float(r["new_quantity"]) for r in restored_rows.values()) == [2.0, 22.8, 240.0]

    branch = await client.post(f"/api/v1/boq/boqs/{ctx['boq_id']}/branches/", json={"name": "Variant"}, headers=auth)
    assert branch.status_code == 201, branch.text
    branch_rows = await _refresh(client, auth, branch.json()["id"])
    assert len(branch_rows) == 3


@pytest.mark.asyncio
async def test_inherit_needs_a_bim_linked_ancestor(client: AsyncClient, auth: dict[str, str]) -> None:
    ctx = await _setup(client, auth)
    r = await _inherit(client, auth, ctx["concrete"]["id"], "volume_m3")
    assert r.status_code == 400, r.text
    r = await _inherit(client, auth, ctx["loose"]["id"], "volume_m3")
    assert r.status_code == 400, r.text
    await _link_section(client, auth, ctx, ["C1"])
    r = await _inherit(client, auth, ctx["section"]["id"], "volume_m3")
    assert r.status_code == 400, r.text  # the section itself carries no quantity


@pytest.mark.asyncio
async def test_own_elements_conflict_unless_replaced(client: AsyncClient, auth: dict[str, str]) -> None:
    ctx = await _setup(client, auth)
    await _link_section(client, auth, ctx, ["C1", "C2", "C3"])
    # The concrete line was linked to a column of its own before the section was.
    r = await client.post(
        "/api/v1/bim_hub/links/bulk/",
        json={"boq_position_id": ctx["concrete"]["id"], "bim_element_ids": [ctx["element_ids"]["C4"]]},
        headers=auth,
    )
    assert r.status_code == 201, r.text
    own = await client.post(
        f"/api/v1/boq/positions/{ctx['concrete']['id']}/quantity-links/",
        json={"model_id": ctx["model_id"], "element_stable_ids": ["C4"], "quantity_field": "volume_m3"},
        headers=auth,
    )
    assert own.status_code == 201, own.text

    r = await _inherit(client, auth, ctx["concrete"]["id"], "volume_m3")
    assert r.status_code == 409, r.text

    r = await _inherit(client, auth, ctx["concrete"]["id"], "volume_m3", replace_own=True)
    assert r.status_code == 201, r.text
    links = await client.get(f"/api/v1/boq/positions/{ctx['concrete']['id']}/quantity-links/", headers=auth)
    assert [link["element_source"] for link in links.json()] == ["inherit"]
    concrete = (await _positions(client, auth, ctx["boq_id"]))[ctx["concrete"]["id"]]
    assert concrete["cad_element_ids"] == []
    rows = await _refresh(client, auth, ctx["boq_id"])
    assert float(rows[ctx["concrete"]["id"]]["new_quantity"]) == 1.5


@pytest.mark.asyncio
async def test_validation_flags_missing_variables_and_lost_ancestor(client: AsyncClient, auth: dict[str, str]) -> None:
    ctx = await _setup(client, auth)
    await _link_section(client, auth, ctx, ["C1", "C2"])
    r = await _inherit(client, auth, ctx["formwork"]["id"], "perimeter_m * height")
    assert r.status_code == 201, r.text

    from app.core.validation.engine import ValidationContext
    from app.database import async_session_factory
    from app.modules.boq.service import BOQService
    from app.modules.boq.validators import InheritLinkAncestorWithoutElements, InheritLinkMissingVariables

    async with async_session_factory() as session:
        block = await BOQService(session).quantity_link_rule_block(uuid.UUID(ctx["boq_id"]))
    data = {"positions": [{"id": ctx["formwork"]["id"], "ordinal": "02.01.003"}], "quantity_links": block}
    found = await InheritLinkMissingVariables().validate(ValidationContext(data=data, metadata={"locale": "en"}))
    assert len(found) == 1
    assert "height" in found[0].message
    assert "02.01.003" in found[0].message

    # Remove the section's elements: the line has nothing to read any more.
    links = await client.get(f"/api/v1/bim_hub/links/?boq_position_id={ctx['section']['id']}", headers=auth)
    assert links.status_code == 200, links.text
    for item in links.json()["items"]:
        d = await client.delete(f"/api/v1/bim_hub/links/{item['id']}", headers=auth)
        assert d.status_code == 204, d.text
    async with async_session_factory() as session:
        block = await BOQService(session).quantity_link_rule_block(uuid.UUID(ctx["boq_id"]))
    data["quantity_links"] = block
    lost = await InheritLinkAncestorWithoutElements().validate(ValidationContext(data=data, metadata={"locale": "en"}))
    assert len(lost) == 1
    rows = await _refresh(client, auth, ctx["boq_id"])
    assert rows[ctx["formwork"]["id"]]["status"] == "broken"
