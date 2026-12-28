# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The scope list of a takeoff, on PostgreSQL.

Worked example, labour-only pipework: 8 items, 1 excluded, 5 of the other 7 measured: 71 %, 2 pending.
Laying 320 m of pipe at 0.45 h/m is 144 h, at 38.00 it is 5,472.00 and ours. The pipe itself, the same 320 m at
22.50, is 7,200.00 and supplied by others: its quantity shows, and a priced BOQ line for it is a warning.
"""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.validation.engine import ValidationContext, rule_registry
from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.boq.models import BOQ, Position
from app.modules.delivery_model.models import ContractPackage
from app.modules.estimate_basis.models import EstimateBasis
from app.modules.projects.models import Project
from app.modules.takeoff import scope_math, validators  # noqa: F401 - registers the rules
from app.modules.takeoff.models import TakeoffMeasurement
from app.modules.takeoff.scope_router import router
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio

URL = "/takeoff/scope/"


@pytest.fixture(scope="module", autouse=True)
def _permissions_registered() -> None:
    from app.modules.boq.permissions import register_boq_permissions
    from app.modules.estimate_basis.permissions import register_estimate_basis_permissions
    from app.modules.takeoff.permissions import register_takeoff_permissions

    register_boq_permissions()
    register_estimate_basis_permissions()
    register_takeoff_permissions()


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def _user(session: AsyncSession, role: str = "editor") -> User:
    user = User(email=f"sc-{uuid.uuid4().hex[:10]}@example.com", hashed_password="x", role=role, is_active=True)
    session.add(user)
    await session.flush()
    return user


async def _project(session: AsyncSession, owner: User) -> uuid.UUID:
    project = Project(name=f"Pipework {uuid.uuid4().hex[:6]}", owner_id=owner.id, currency="EUR")
    session.add(project)
    await session.flush()
    return project.id


def _client(session: AsyncSession, user: User, role: str = "editor") -> AsyncClient:
    app = FastAPI()
    app.include_router(router, prefix="/takeoff")

    async def _session() -> AsyncIterator[Any]:
        yield session

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = lambda: str(user.id)
    app.dependency_overrides[get_current_user_payload] = lambda: {
        "sub": str(user.id),
        "role": role,
        "permissions": [],
    }
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _measure(pid: uuid.UUID, group: str, value: str, unit: str = "m", **kw: Any) -> TakeoffMeasurement:
    return TakeoffMeasurement(
        project_id=pid,
        type=kw.pop("type", "distance"),
        group_name=group,
        measurement_value=Decimal(value),
        measurement_unit=unit,
        points=[],
        **kw,
    )


async def _pipework(session: AsyncSession, c: AsyncClient, pid: uuid.UUID) -> dict[str, Any]:
    boq = BOQ(project_id=pid, name="Pipework")
    session.add(boq)
    await session.flush()
    labour = Position(
        boq_id=boq.id, ordinal="01.010", description="Lay pipe", unit="m", quantity="320", unit_rate="17.10",
        total=str(Decimal(320) * Decimal("0.45") * Decimal("38.00")),
    )  # fmt: skip
    pipe = Position(
        boq_id=boq.id, ordinal="01.020", description="Steel pipe", unit="m", quantity="320", unit_rate="22.50",
        total=str(Decimal(320) * Decimal("22.50")),
    )  # fmt: skip
    session.add_all([labour, pipe])
    await session.flush()
    assert (Decimal(labour.total), Decimal(pipe.total)) == (Decimal("5472.00"), Decimal("7200.00"))
    session.add_all(
        [
            _measure(pid, "Pipe DN50", "200", linked_boq_position_id=str(labour.id)),
            _measure(pid, "Pipe DN50", "120", linked_boq_position_id=str(labour.id)),
            _measure(pid, "Insulation", "80.5", "m²", type="area", review_status="proposed", source="ai_takeoff"),
            _measure(pid, "Valves", "0", "pcs", type="count", count_value=12),
            _measure(pid, "Supports", "0", "pcs", type="count", count_value=160),
        ]
    )
    await session.flush()
    rows = [
        {"title": "Lay pipe", "unit": "m", "measurement_group": "Pipe DN50"},
        {
            "title": "Steel pipe",
            "unit": "m",
            "measurement_group": "pipe dn50 ",
            "responsibility": "others",
            "boq_position_id": str(pipe.id),
        },
        {"title": "Insulation", "unit": "m2", "measurement_group": "Insulation", "responsibility": "subcontract"},
        {"title": "Valves", "unit": "ea", "measurement_group": "Valves"},
        {"title": "Supports", "unit": "pcs", "measurement_group": "Supports"},
        {"title": "Pressure test", "unit": "ls"},
        {"title": "Flushing", "unit": "ls"},
        {
            "title": "Trenching",
            "zone": "Yard",
            "unit": "m3",
            "responsibility": "excluded",
            "reason": "Civil works contract",
        },
    ]
    for row in rows:
        r = await c.post(URL, json={"project_id": str(pid), "trade": "Pipework", **row})
        assert r.status_code == 201, r.text
    return {"labour": labour, "pipe": pipe, "view": r.json()}


def _by_title(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {i["title"]: i for i in view["items"]}


async def test_the_worked_example(session: AsyncSession) -> None:
    user = await _user(session)
    pid = await _project(session, user)
    async with _client(session, user) as c:
        view = (await _pipework(session, c, pid))["view"]
    p = view["progress"]
    assert (p["total"], p["in_scope"], p["done"], p["percent"], p["pending"], p["excluded"]) == (8, 7, 5, 71, 2, 1)
    items = _by_title(view)
    assert Decimal(items["Lay pipe"]["quantity"]) == Decimal("320")
    assert items["Lay pipe"]["status"] == "reviewed"
    assert (items["Steel pipe"]["status"], Decimal(items["Steel pipe"]["quantity"])) == ("reviewed", Decimal("320"))
    assert (items["Insulation"]["status"], Decimal(items["Insulation"]["quantity"])) == ("measured", Decimal("80.5"))
    assert Decimal(items["Valves"]["quantity"]) == 12
    found = sorted((f["code"], items_title(view, f)) for f in view["findings"])
    assert found == [("pending", "Flushing"), ("pending", "Pressure test"), ("priced_but_by_others", "Steel pipe")]
    # The labour line is priced and ours: no warning, although the pipe shares its measurements.
    assert [x["ordinal"] for x in items["Lay pipe"]["boq_lines"]] == ["01.010"]


def items_title(view: dict[str, Any], finding: dict[str, Any]) -> str:
    return next(i["title"] for i in view["items"] if i["id"] == finding["item_id"])


async def test_an_item_of_others_does_not_inherit_the_line_of_our_labour(session: AsyncSession) -> None:
    user = await _user(session)
    pid = await _project(session, user)
    async with _client(session, user) as c:
        world = await _pipework(session, c, pid)
        pipe = _by_title(world["view"])["Steel pipe"]
        view = (await c.patch(f"{URL}{pipe['id']}/", json={"boq_position_id": None})).json()
        assert _by_title(view)["Steel pipe"]["boq_lines"] == []
        # Once nobody of ours uses the group, the line its measurements feed is the line of the pipe.
        labour = _by_title(view)["Lay pipe"]
        assert (await c.delete(f"{URL}{labour['id']}/")).status_code == 204
        view = (await c.get(URL, params={"project_id": str(pid)})).json()
        assert "priced_but_by_others" in {f["code"] for f in view["findings"]}


async def test_state_follows_the_measurements_and_falls_back_to_pending(session: AsyncSession) -> None:
    user = await _user(session)
    pid = await _project(session, user)
    session.add(proposed := _measure(pid, "Duct", "10", review_status="proposed"))
    session.add(opening := _measure(pid, "Duct", "2.5", is_deduction=True))
    session.add(_measure(pid, "Duct", "99", review_status="rejected"))
    session.add(TakeoffMeasurement(project_id=pid, type="cloud", group_name="Duct", points=[]))
    await session.flush()

    async with _client(session, user) as c:

        async def row() -> dict[str, Any]:
            return (await c.get(URL, params={"project_id": str(pid)})).json()["items"][0]

        r = await c.post(URL, json={"project_id": str(pid), "title": "Duct", "unit": "m", "measurement_group": "Duct"})
        assert r.status_code == 201, r.text
        first = await row()
        assert (first["status"], Decimal(first["quantity"]), first["measurement_count"]) == (
            "measured",
            Decimal("7.5"),
            2,
        )
        proposed.review_status = "confirmed"
        await session.flush()
        assert (await row())["status"] == "reviewed"
        await session.delete(proposed)
        await session.flush()
        # The opening alone is no quantity.
        last = await row()
        assert (last["status"], last["quantity"]) == ("pending", None)
        await session.delete(opening)


async def test_a_deleted_boq_line_does_not_block_an_edit(session: AsyncSession) -> None:
    user = await _user(session)
    pid = await _project(session, user)
    async with _client(session, user) as c:
        world = await _pipework(session, c, pid)
        found = await c.get(f"{URL}boq-lines/", params={"project_id": str(pid), "q": "steel"})
        assert [x["ordinal"] for x in found.json()["items"]] == ["01.020"]
        url = f"{URL}{_by_title(world['view'])['Steel pipe']['id']}/"
        gone = str(world["pipe"].id)
        await session.delete(world["pipe"])
        await session.flush()
        r = await c.patch(url, json={"zone": "Level 1", "boq_position_id": gone})
        assert r.status_code == 200, r.text
        row = _by_title(r.json())["Steel pipe"]
        assert (row["zone"], row["boq_lines"]) == ("Level 1", [])


async def test_an_exclusion_needs_a_reason(session: AsyncSession) -> None:
    user = await _user(session)
    pid = await _project(session, user)
    async with _client(session, user) as c:
        body = {"project_id": str(pid), "title": "Trench", "unit": "m3"}
        r = await c.post(URL, json={**body, "responsibility": "excluded", "reason": "  "})
        assert (r.status_code, r.json()["detail"]["code"]) == (422, "excluded_needs_reason")
        item = (await c.post(URL, json=body)).json()["items"][0]
        r = await c.patch(f"{URL}{item['id']}/", json={"responsibility": "excluded"})
        assert r.status_code == 422
        view = (await c.get(URL, params={"project_id": str(pid)})).json()
        assert view["items"][0]["status"] == "pending"
        r = await c.patch(f"{URL}{item['id']}/", json={"responsibility": "excluded", "reason": "By owner"})
        assert r.json()["items"][0]["status"] == "excluded"
        assert r.json()["progress"]["percent"] == 0
        r = await c.patch(f"{URL}{item['id']}/", json={"responsibility": "unresolved"})
        assert [f["code"] for f in r.json()["findings"]] == ["unresolved"]


async def test_another_unit_is_an_error_and_prints_no_quantity(session: AsyncSession) -> None:
    user = await _user(session)
    pid = await _project(session, user)
    session.add_all([_measure(pid, "Wall", "10", "m2", type="area"), _measure(pid, "Wall", "4", "m")])
    await session.flush()
    async with _client(session, user) as c:
        body = {"project_id": str(pid), "title": "Wall", "unit": "m²", "measurement_group": "Wall"}
        view = (await c.post(URL, json=body)).json()
    assert view["items"][0]["quantity"] is None
    (finding,) = view["findings"]
    assert (finding["rule"], finding["severity"]) == ("takeoff.scope.unit_mismatch", "error")
    assert finding["params"] == {"title": "Wall", "unit": "m²", "measured": "m"}


async def test_exclusions_are_copied_once_and_never_into_a_final_basis(session: AsyncSession) -> None:
    user = await _user(session)
    pid = await _project(session, user)
    copy = f"{URL}copy-exclusions/"
    async with _client(session, user) as c:
        await _pipework(session, c, pid)
        r = await c.post(copy, params={"project_id": str(pid)})
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "no_estimate_basis")
        doc = EstimateBasis(project_id=pid, title="Basis", exclusions=[])
        session.add(doc)
        await session.flush()
        assert (await c.post(copy, params={"project_id": str(pid)})).json() == {"copied": 1}
        assert [x["text"] for x in doc.exclusions] == ["Trenching (Yard): Civil works contract"]
        doc.exclusions = [{**doc.exclusions[0], "text": "Edited by hand"}]
        await session.flush()
        assert (await c.post(copy, params={"project_id": str(pid)})).json() == {"copied": 0}
        assert [x["text"] for x in doc.exclusions] == ["Edited by hand"]
        doc.status = "final"
        await session.flush()
        assert (await c.post(copy, params={"project_id": str(pid)})).status_code == 409


async def test_nothing_crosses_a_project_and_a_viewer_only_reads(session: AsyncSession) -> None:
    owner, stranger = await _user(session), await _user(session)
    pid, foreign = await _project(session, owner), await _project(session, stranger)
    boq = BOQ(project_id=foreign, name="Foreign")
    package = ContractPackage(project_id=foreign, code="P1", kind="works")
    session.add_all([boq, package])
    await session.flush()
    line = Position(boq_id=boq.id, ordinal="9", description="Secret line", unit="m")
    session.add(line)
    await session.flush()
    body = {"project_id": str(pid), "title": "Pipe", "unit": "m"}
    async with _client(session, owner) as c:
        for extra, code in (
            ({"boq_position_id": str(line.id)}, "boq_line_not_found"),
            ({"package_id": str(package.id)}, "package_not_found"),
        ):
            r = await c.post(URL, json={**body, **extra})
            assert (r.status_code, r.json()["detail"]["code"]) == (404, code)
        item = (await c.post(URL, json=body)).json()["items"][0]
        found = await c.get(f"{URL}boq-lines/", params={"project_id": str(pid), "q": "Secret"})
        assert found.json() == {"items": [], "truncated": False}
    async with _client(session, stranger) as c:
        assert (await c.get(URL, params={"project_id": str(pid)})).status_code in (403, 404)
        assert (await c.patch(f"{URL}{item['id']}/", json={"title": "x"})).status_code in (403, 404)
        assert (await c.delete(f"{URL}{item['id']}/")).status_code in (403, 404)
    async with _client(session, owner, "viewer") as c:
        assert (await c.get(URL, params={"project_id": str(pid)})).status_code == 200
        assert (await c.post(URL, json=body)).status_code == 403
        assert (await c.post(f"{URL}copy-exclusions/", params={"project_id": str(pid)})).status_code == 403


async def test_the_rules_report_what_the_list_shows() -> None:
    line = {"position_id": "p", "ordinal": "01.020", "description": "Pipe", "priced": True}
    base = {"unit": "m", "foreign_units": [], "boq_lines": []}
    items = [
        {**base, "id": "1", "title": "Flushing", "status": "pending", "responsibility": "own"},
        {
            **base, "id": "2", "title": "Pipe", "status": "measured", "responsibility": "others",
            "boq_lines": [line, {**line, "priced": False}], "foreign_units": ["m2"],
        },
    ]  # fmt: skip
    context = ValidationContext(data={"scope_items": items})
    rules = rule_registry.get_rules_for_sets([validators.SCOPE_RULE_SET])
    results = [r for rule in rules for r in await rule.validate(context)]
    assert sorted((r.rule_id, r.severity.value, r.element_ref) for r in results) == [
        ("takeoff.scope.pending", "warning", "1"),
        ("takeoff.scope.priced_but_by_others", "warning", "2"),
        ("takeoff.scope.unit_mismatch", "error", "2"),
    ]


async def test_the_percentage_is_not_rounded_up_to_done() -> None:
    assert scope_math.progress(["measured"] * 199 + ["pending"])["percent"] == 99
    assert scope_math.progress(["excluded"])["percent"] == 0


async def test_the_migration_builds_the_table_of_the_model_and_runs_twice() -> None:
    from app.database import Base, engine

    path = Path(__file__).resolve().parents[3] / "alembic" / "versions" / "v213_943_scope.py"
    spec = importlib.util.spec_from_file_location("_v213_943", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    table = "oe_takeoff_scope_item"

    def shape(conn: sa.Connection) -> tuple[Any, Any]:
        inspector = sa.inspect(conn)
        columns = {c["name"]: (str(c["type"]), c["nullable"]) for c in inspector.get_columns(table)}
        # create_all also adds this performance index, which no model or migration declares.
        extra = ("project_id", "created_at")
        found = ((i["name"], tuple(i["column_names"])) for i in inspector.get_indexes(table))
        return columns, sorted(i for i in found if i[1] != extra)

    def run(conn: sa.Connection) -> None:
        Base.metadata.create_all(conn)
        expected = shape(conn)
        with Operations.context(MigrationContext.configure(conn)):
            mod.downgrade()
            assert table not in sa.inspect(conn).get_table_names()
            mod.upgrade()
            mod.upgrade()
        assert shape(conn) == expected

    async with engine.connect() as conn:
        trans = await conn.begin()
        try:
            await conn.run_sync(run)
        finally:
            await trans.rollback()
