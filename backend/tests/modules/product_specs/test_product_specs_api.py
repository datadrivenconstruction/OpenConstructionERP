# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Product-spec HTTP API: roles, proposer rule, project scoping, swap history, element lines."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.tenant_isolation

BASE = "/api/v1/product-specs"


@pytest_asyncio.fixture(scope="module")
async def http_client():
    from app.config import get_settings

    get_settings.cache_clear()
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        from app.database import Base, engine

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


async def _user(client: AsyncClient, role: str) -> dict:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"ps-{role}-{uuid.uuid4().hex[:8]}@product-specs.io"
    password = f"ProdSpec{uuid.uuid4().hex[:6]}9"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": role}
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.email == email).values(is_active=True, role=role))
        await s.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    me = await client.get("/api/v1/users/me/", headers={"Authorization": f"Bearer {login.json()['access_token']}"})
    return {
        "headers": {"Authorization": f"Bearer {login.json()['access_token']}"},
        "id": me.json()["id"],
        "email": email,
    }


async def _project(client: AsyncClient, user: dict, currency: str = "EUR") -> dict:
    """A project of the user, with one BOQ position (420 m2), one BIM element linked to it, and catalogue items."""
    from app.database import async_session_factory
    from app.modules.bim_hub.models import BIMElement, BIMModel, BOQElementLink
    from app.modules.boq.models import BOQ, Position
    from app.modules.projects.models import Project
    from app.modules.supplier_catalogs.models import CatalogItem

    pid = uuid.uuid4()
    async with async_session_factory() as s:
        s.add(Project(id=pid, name=f"PS {uuid.uuid4().hex[:6]}", owner_id=uuid.UUID(user["id"]), currency=currency))
        await s.commit()
    async with async_session_factory() as s:
        boq = BOQ(project_id=pid, name="Main")
        s.add(boq)
        await s.flush()
        pos = Position(boq_id=boq.id, ordinal="01.001", description="Board", unit="m2", quantity="420")
        model = BIMModel(project_id=pid, name="Arch")
        s.add_all([pos, model])
        await s.flush()
        element = BIMElement(model_id=model.id, stable_id="W-1", element_type="Wall")
        s.add(element)
        await s.flush()
        s.add(BOQElementLink(boq_position_id=pos.id, bim_element_id=element.id))
        items = [
            CatalogItem(sku=f"PS-{uuid.uuid4().hex[:6]}", name=f"Board {i}", spec_json={"thickness": t})
            for i, t in enumerate((15, 15, 15, 9))
        ]
        s.add_all(items)
        await s.commit()
        return {
            "id": str(pid),
            "position_id": str(pos.id),
            "element_id": str(element.id),
            "items": [str(i.id) for i in items],
        }


def _spec_body(project: dict, code: str = "GB-01", currency: str = "EUR") -> dict:
    return {
        "project_id": project["id"],
        "code": code,
        "name": "Gypsum board",
        "unit": "m2",
        "required_params": [{"name": "thickness", "constraint": "min", "value": "12.5", "unit": "mm"}],
        "benchmark_unit_rate": "18.40",
        "currency": currency,
        "position_ids": [project["position_id"]],
    }


@pytest_asyncio.fixture(scope="module")
async def world(http_client):
    manager_a = await _user(http_client, "manager")
    manager_b = await _user(http_client, "manager")
    editor = await _user(http_client, "editor")
    viewer = await _user(http_client, "viewer")
    return {
        "a": manager_a,
        "b": manager_b,
        "editor": editor,
        "viewer": viewer,
        "pa": await _project(http_client, manager_a),
        "pb": await _project(http_client, manager_b),
        "pe": await _project(http_client, editor),
        "pv": await _project(http_client, viewer),
    }


async def _make_spec(
    client: AsyncClient, user: dict, project: dict, code: str = "GB-01", currency: str = "EUR"
) -> dict:
    resp = await client.post(f"{BASE}/specs/", json=_spec_body(project, code, currency), headers=user["headers"])
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _propose(client: AsyncClient, user: dict, spec: dict, item_id: str, rate: str) -> dict:
    resp = await client.post(
        f"{BASE}/specs/{spec['id']}/candidates",
        json={"catalog_item_id": item_id, "unit_rate": rate},
        headers=user["headers"],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["candidates"][-1]


# -- Roles -------------------------------------------------------------------


async def test_viewer_reads_but_cannot_write(http_client, world):
    owner = world["a"]
    spec = await _make_spec(http_client, owner, world["pa"], "VIEW-01")
    viewer = world["viewer"]
    # Viewer on own project: read ok, write refused by role.
    read = await http_client.get(f"{BASE}/specs/?project_id={world['pv']['id']}", headers=viewer["headers"])
    assert read.status_code == 200
    create = await http_client.post(f"{BASE}/specs/", json=_spec_body(world["pv"], "V-1"), headers=viewer["headers"])
    assert create.status_code == 403
    # And a viewer never reaches another project's spec.
    other = await http_client.get(f"{BASE}/specs/{spec['id']}", headers=viewer["headers"])
    assert other.status_code in (403, 404)


async def test_editor_proposes_but_cannot_approve(http_client, world):
    ed = world["editor"]
    spec = await _make_spec(http_client, ed, world["pe"], "ED-01")
    cand = await _propose(http_client, ed, spec, world["pe"]["items"][0], "19.10")
    resp = await http_client.post(
        f"{BASE}/specs/{spec['id']}/approve", json={"candidate_id": cand["id"]}, headers=ed["headers"]
    )
    assert resp.status_code == 403
    proc = await http_client.post(f"{BASE}/specs/{spec['id']}/procure", headers=ed["headers"])
    assert proc.status_code == 403


async def test_proposer_cannot_approve_own_candidate_but_another_manager_can(http_client, world):
    a = world["a"]
    spec = await _make_spec(http_client, a, world["pa"], "SELF-01")
    cand = await _propose(http_client, a, spec, world["pa"]["items"][0], "19.10")
    own = await http_client.post(
        f"{BASE}/specs/{spec['id']}/approve", json={"candidate_id": cand["id"]}, headers=a["headers"]
    )
    assert own.status_code == 409
    assert own.json()["detail"]["code"] == "self_approval"

    # The same candidate proposed by someone else (catalogue import has no proposer) is approvable.
    from app.database import async_session_factory
    from app.modules.product_specs.models import ProductSpecCandidate

    async with async_session_factory() as s:
        row = await s.get(ProductSpecCandidate, uuid.UUID(cand["id"]))
        row.added_by = str(uuid.uuid4())
        await s.commit()
    ok = await http_client.post(
        f"{BASE}/specs/{spec['id']}/approve", json={"candidate_id": cand["id"]}, headers=a["headers"]
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "approved"


# -- Project scoping ---------------------------------------------------------


async def test_another_project_cannot_read_or_write(http_client, world):
    a, b = world["a"], world["b"]
    spec = await _make_spec(http_client, a, world["pa"], "SCOPE-01")
    cand = await _propose(http_client, a, spec, world["pa"]["items"][0], "19.10")
    sid = spec["id"]
    probes = [
        ("GET", f"{BASE}/specs/?project_id={world['pa']['id']}", None),
        ("GET", f"{BASE}/specs/{sid}", None),
        ("PATCH", f"{BASE}/specs/{sid}", {"name": "hijack"}),
        ("DELETE", f"{BASE}/specs/{sid}", None),
        ("POST", f"{BASE}/specs/{sid}/candidates", {"catalog_item_id": world["pa"]["items"][1]}),
        ("POST", f"{BASE}/specs/{sid}/candidates/{cand['id']}/reject", {"reason": "no"}),
        ("POST", f"{BASE}/specs/{sid}/approve", {"candidate_id": cand["id"]}),
        ("POST", f"{BASE}/specs/{sid}/procure", None),
        ("GET", f"{BASE}/specs/{sid}/events", None),
        ("GET", f"{BASE}/exposure?project_id={world['pa']['id']}", None),
        ("POST", f"{BASE}/validate?project_id={world['pa']['id']}", None),
        ("GET", f"{BASE}/elements/{world['pa']['element_id']}/derived-items", None),
        ("GET", f"{BASE}/positions/{world['pa']['position_id']}/elements", None),
        ("POST", f"{BASE}/specs/", _spec_body(world["pa"], "INTRUDER")),
        ("POST", f"{BASE}/specs/{sid}/positions", {"position_ids": [world["pb"]["position_id"]]}),
    ]
    for method, url, body in probes:
        resp = await http_client.request(method, url, json=body, headers=b["headers"])
        assert resp.status_code in (403, 404), (method, url, resp.status_code, resp.text)
    # Nothing changed.
    again = await http_client.get(f"{BASE}/specs/{sid}", headers=a["headers"])
    assert again.json()["name"] == "Gypsum board" and len(again.json()["candidates"]) == 1


async def test_spec_cannot_link_a_position_of_another_project(http_client, world):
    a = world["a"]
    spec = await _make_spec(http_client, a, world["pa"], "LINK-01")
    resp = await http_client.post(
        f"{BASE}/specs/{spec['id']}/positions",
        json={"position_ids": [world["pb"]["position_id"]]},
        headers=a["headers"],
    )
    assert resp.status_code == 400
    bad = dict(_spec_body(world["pa"], "LINK-02"), position_ids=[world["pb"]["position_id"]])
    created = await http_client.post(f"{BASE}/specs/", json=bad, headers=a["headers"])
    assert created.status_code == 400


async def test_exposure_and_list_never_mix_projects(http_client, world):
    a, b = world["a"], world["b"]
    await _make_spec(http_client, b, world["pb"], "ISO-B1")
    listed = await http_client.get(f"{BASE}/specs/?project_id={world['pa']['id']}", headers=a["headers"])
    assert all(s["project_id"] == world["pa"]["id"] for s in listed.json()["items"])
    assert "ISO-B1" not in {s["code"] for s in listed.json()["items"]}


async def test_component_elements_requires_project_access(http_client, world):
    resp = await http_client.get(
        f"{BASE}/components/{uuid.uuid4()}/elements?project_id={world['pa']['id']}", headers=world["b"]["headers"]
    )
    assert resp.status_code in (403, 404)


# -- Swap history ------------------------------------------------------------


async def test_swap_history_is_append_only_and_exposed_as_strings(http_client, world):
    a = world["a"]
    spec = await _make_spec(http_client, a, world["pa"], "SWAP-01")
    sid = spec["id"]
    c1 = await _propose(http_client, a, spec, world["pa"]["items"][0], "19.10")
    c2 = await _propose(http_client, a, spec, world["pa"]["items"][1], "20.35")
    c3 = await _propose(http_client, a, spec, world["pa"]["items"][2], "19.05")
    from app.database import async_session_factory
    from app.modules.product_specs.models import ProductSpecCandidate

    async with async_session_factory() as s:
        for c in (c1, c2, c3):
            row = await s.get(ProductSpecCandidate, uuid.UUID(c["id"]))
            row.added_by = None
        await s.commit()

    first = await http_client.post(f"{BASE}/specs/{sid}/approve", json={"candidate_id": c1["id"]}, headers=a["headers"])
    assert first.status_code == 200
    no_reason = await http_client.post(
        f"{BASE}/specs/{sid}/approve", json={"candidate_id": c2["id"]}, headers=a["headers"]
    )
    assert no_reason.status_code == 409 and no_reason.json()["detail"]["code"] == "change_reason_required"

    snapshots = []
    for cand, reason in ((c2, "Lead time"), (c3, "Price")):
        r = await http_client.post(
            f"{BASE}/specs/{sid}/approve",
            json={"candidate_id": cand["id"], "change_reason": reason},
            headers=a["headers"],
        )
        assert r.status_code == 200, r.text
        events = (await http_client.get(f"{BASE}/specs/{sid}/events", headers=a["headers"])).json()["items"]
        snapshots.append(events)
    # Earlier events are byte-identical after every later swap.
    older = {e["id"]: e for e in snapshots[0]}
    newer = {e["id"]: e for e in snapshots[1]}
    assert set(older) < set(newer)
    assert all(newer[i] == older[i] for i in older)
    assert sorted(e["action"] for e in snapshots[1]) == ["approved", "supplier_changed", "supplier_changed"]
    swaps = [e for e in snapshots[1] if e["action"] == "supplier_changed"]
    # 420 m2 x (20.35 - 19.10) = 525.00 ; 420 x (19.05 - 20.35) = -546.00
    assert sorted(Decimal(e["payload"]["variance"]) for e in swaps) == [Decimal("-546"), Decimal("525")]
    exp = (await http_client.get(f"{BASE}/exposure?project_id={world['pa']['id']}", headers=a["headers"])).json()
    swap_total = next(b for b in exp["by_currency"] if b["currency"] == "EUR")["swap_variance"]
    assert isinstance(swap_total, str)


async def test_procured_spec_cannot_be_deleted_and_supplier_swap_still_logs(http_client, world):
    a = world["a"]
    spec = await _make_spec(http_client, a, world["pa"], "PROC-01")
    c1 = await _propose(http_client, a, spec, world["pa"]["items"][0], "19.10")
    from app.database import async_session_factory
    from app.modules.product_specs.models import ProductSpecCandidate

    async with async_session_factory() as s:
        (await s.get(ProductSpecCandidate, uuid.UUID(c1["id"]))).added_by = None
        await s.commit()
    assert (
        await http_client.post(
            f"{BASE}/specs/{spec['id']}/approve", json={"candidate_id": c1["id"]}, headers=a["headers"]
        )
    ).status_code == 200
    assert (await http_client.post(f"{BASE}/specs/{spec['id']}/procure", headers=a["headers"])).status_code == 200
    assert (await http_client.delete(f"{BASE}/specs/{spec['id']}", headers=a["headers"])).status_code == 409
    events = (await http_client.get(f"{BASE}/specs/{spec['id']}/events", headers=a["headers"])).json()["items"]
    assert {e["action"] for e in events} == {"approved", "procured"}


# -- Element <-> derived lines -----------------------------------------------


async def test_element_derived_items_and_reverse_lookup_over_http(http_client, world):
    from app.database import async_session_factory
    from app.modules.assemblies.models import Assembly, Component
    from app.modules.boq.models import Position

    a, pa = world["a"], world["pa"]
    async with async_session_factory() as s:
        asm = Assembly(code=f"A-{uuid.uuid4().hex[:6]}", name="Drywall", unit="m2", is_template=False)
        s.add(asm)
        await s.flush()
        comp = Component(assembly_id=asm.id, description="Screws", unit="pcs", quantity="2.6")
        s.add(comp)
        pos = await s.get(Position, uuid.UUID(pa["position_id"]))
        pos.metadata_ = {"assembly_id": str(asm.id)}
        await s.commit()
        comp_id = str(comp.id)
    await _make_spec(http_client, a, pa, "DER-01")

    resp = await http_client.get(f"{BASE}/elements/{pa['element_id']}/derived-items", headers=a["headers"])
    assert resp.status_code == 200, resp.text
    [row] = resp.json()["positions"]
    assert row["position_id"] == pa["position_id"] and "DER-01" in row["spec_codes"]
    assert [(c["description"], c["quantity"]) for c in row["components"]] == [("Screws", "2.6")]

    rev = await http_client.get(f"{BASE}/positions/{pa['position_id']}/elements", headers=a["headers"])
    assert rev.json()["element_ids"] == [pa["element_id"]]
    rev_c = await http_client.get(f"{BASE}/components/{comp_id}/elements?project_id={pa['id']}", headers=a["headers"])
    assert rev_c.json()["stable_ids"] == ["W-1"]
    missing = await http_client.get(f"{BASE}/elements/{uuid.uuid4()}/derived-items", headers=a["headers"])
    assert missing.status_code == 404
    empty = await http_client.get(
        f"{BASE}/components/{uuid.uuid4()}/elements?project_id={pa['id']}", headers=a["headers"]
    )
    assert empty.status_code == 404
