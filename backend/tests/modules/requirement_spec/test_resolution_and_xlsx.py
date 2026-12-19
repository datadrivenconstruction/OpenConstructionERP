# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Requirement specification HTTP surface for element resolution and the Excel import, on PostgreSQL.

Permissions and project scope first (a viewer reads the queue but cannot settle it, a stranger sees nothing),
then the behaviour a coordinator relies on: confirming one of several suggestions drops the others, a
requirement set aside leaves the queue until reopened, and the import preview writes nothing.
"""

from __future__ import annotations

import io
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import app.core.audit_log  # noqa: F401 - registers ActivityLog with Base
from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.projects.models import Project
from app.modules.requirement_spec.models import Target
from app.modules.requirement_spec.router import router
from app.modules.requirements.models import Requirement
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio
PREFIX = "/api/v1/requirement-spec"
ROWS = [
    {"Part": "Wall", "Property": "fire_rating", "Operator": "min", "Value": "90", "Unit": "min"},
    {"Part": "Door", "Property": "width", "Operator": "min", "Value": "0.9", "Unit": "m"},
    {"Part": "", "Property": "u_value", "Operator": "max", "Value": "0.24", "Unit": ""},
    {"Part": "Slab", "Property": "thickness", "Operator": "about", "Value": "200", "Unit": "mm"},
]
COLUMNS = {
    "entity": "Part",
    "attribute": "Property",
    "constraint_type": "Operator",
    "constraint_value": "Value",
    "unit": "Unit",
}


@pytest.fixture(scope="module", autouse=True)
def _permissions_registered() -> None:
    from app.modules.requirement_spec.permissions import register_requirement_spec_permissions

    register_requirement_spec_permissions()


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def _user(session: AsyncSession, role: str = "editor") -> User:
    user = User(email=f"rs-{uuid.uuid4().hex[:10]}@example.com", hashed_password="x", role=role, is_active=True)
    session.add(user)
    await session.flush()
    return user


async def _project(session: AsyncSession, owner: User) -> uuid.UUID:
    project = Project(name=f"Spec {uuid.uuid4().hex[:6]}", owner_id=owner.id, currency="EUR")
    session.add(project)
    await session.flush()
    return project.id


def _client(session: AsyncSession, user: User, role: str) -> AsyncClient:
    app = FastAPI()
    app.include_router(router, prefix=PREFIX)

    async def _session() -> AsyncIterator[Any]:
        yield session

    async def _uid() -> str:
        return str(user.id)

    async def _payload() -> dict[str, Any]:
        return {"sub": str(user.id), "role": role, "permissions": []}

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = _uid
    app.dependency_overrides[get_current_user_payload] = _payload
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _seed(c: AsyncClient, pid: uuid.UUID) -> dict[str, Any]:
    """A profile, two requirements read from a source, an article, and two AI suggestions for the first."""
    base = f"{PREFIX}/projects/{pid}"
    r = await c.post(f"{base}/profiles", json={"code": "SPEC", "mapping": {"columns": COLUMNS}})
    assert r.status_code == 201, r.text
    r = await c.post(
        f"{base}/sources/ingest",
        json={"profile_code": "SPEC", "source_ref": "spec.xlsx", "source_hash": "a" * 64, "rows": ROWS[:2]},
    )
    assert r.status_code == 200 and r.json()["created"] == 2, r.text
    queue = (await c.get(f"{base}/resolution")).json()
    by_attr = {i["requirement"]["attribute"]: i["requirement"]["id"] for i in queue["items"]}
    article = (await c.post(f"{base}/articles", json={"code": "W-01", "title": "External wall"})).json()
    suggestions = []
    for ref, conf in (("IfcWall", 0.82), ("IfcCurtainWall", 0.41)):
        r = await c.post(
            f"{base}/articles/{article['id']}/targets",
            json={
                "requirement_id": by_attr["fire_rating"],
                "selector_kind": "ifc_class",
                "selector_ref": ref,
                "link_source": "ai",
                "confidence": conf,
            },
        )
        assert r.status_code == 201, r.text
        suggestions.append(r.json()["id"])
    return {"base": base, "fire": by_attr["fire_rating"], "width": by_attr["width"], "targets": suggestions}


async def test_queue_shows_ambiguous_and_missing_with_confidence_and_confirming_one_drops_the_rest(session):
    owner = await _user(session)
    pid = await _project(session, owner)
    async with _client(session, owner, "editor") as c:
        s = await _seed(c, pid)
        queue = (await c.get(f"{s['base']}/resolution")).json()
        states = {i["requirement"]["id"]: i for i in queue["items"]}
        assert states[s["fire"]]["state"] == "ambiguous"
        assert [x["confidence"] for x in states[s["fire"]]["candidates"]] == [0.82, 0.41]
        assert states[s["fire"]]["candidates"][0]["article_code"] == "W-01"
        assert states[s["width"]]["state"] == "missing" and states[s["width"]]["candidates"] == []
        assert {k: queue["counts"][k] for k in ("ambiguous", "missing", "resolved")} == {
            "ambiguous": 1,
            "missing": 1,
            "resolved": 0,
        }

        r = await c.post(
            f"{s['base']}/requirements/{s['fire']}/resolution",
            json={"action": "confirm", "target_ids": [s["targets"][0]]},
        )
        assert r.status_code == 200 and r.json()["state"] == "resolved", r.text
        left = (await session.execute(select(Target).where(Target.requirement_id == uuid.UUID(s["fire"])))).scalars()
        assert [(t.selector_ref, t.confirmed_by is not None) for t in left] == [("IfcWall", True)]
        queue = (await c.get(f"{s['base']}/resolution")).json()
        assert [i["requirement"]["id"] for i in queue["items"]] == [s["width"]]
        assert queue["counts"]["resolved"] == 1

        # A resolved requirement cannot be set aside; confirming nothing or a foreign target is refused.
        r = await c.post(f"{s['base']}/requirements/{s['fire']}/resolution", json={"action": "not_applicable"})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "requirement_already_resolved"
        r = await c.post(f"{s['base']}/requirements/{s['width']}/resolution", json={"action": "confirm"})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "resolution_needs_targets"
        r = await c.post(
            f"{s['base']}/requirements/{s['width']}/resolution",
            json={"action": "confirm", "target_ids": [s["targets"][0]]},
        )
        assert r.status_code == 404 and r.json()["detail"]["code"] == "target_not_found"
        r = await c.post(f"{s['base']}/requirements/{s['width']}/resolution", json={"action": "delete"})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "resolution_action_unknown"


async def test_not_applicable_keeps_the_reason_drops_suggestions_and_reopen_brings_it_back(session):
    owner = await _user(session)
    pid = await _project(session, owner)
    async with _client(session, owner, "editor") as c:
        s = await _seed(c, pid)
        r = await c.post(
            f"{s['base']}/requirements/{s['fire']}/resolution",
            json={"action": "not_applicable", "note": "Interior partition only"},
        )
        assert r.status_code == 200 and r.json()["state"] == "not_applicable", r.text
        count = await session.scalar(
            select(func.count()).select_from(Target).where(Target.requirement_id == uuid.UUID(s["fire"]))
        )
        assert count == 0
        item = next(
            i for i in (await c.get(f"{s['base']}/resolution")).json()["items"] if i["requirement"]["id"] == s["fire"]
        )
        assert (item["state"], item["note"]) == ("not_applicable", "Interior partition only")
        r = await c.post(f"{s['base']}/requirements/{s['fire']}/resolution", json={"action": "reopen"})
        assert r.json()["state"] == "missing"
        req = await session.get(Requirement, uuid.UUID(s["fire"]))
        assert "reqspec_resolution" not in (req.metadata_ or {})


async def test_viewer_reads_the_queue_but_cannot_settle_it_and_a_stranger_sees_nothing(session):
    owner = await _user(session)
    pid = await _project(session, owner)
    async with _client(session, owner, "editor") as c:
        s = await _seed(c, pid)
    async with _client(session, owner, "viewer") as c:
        assert (await c.get(f"{s['base']}/resolution")).status_code == 200
        r = await c.post(f"{s['base']}/requirements/{s['width']}/resolution", json={"action": "reopen"})
        assert r.status_code == 403
        files = {"file": ("s.xlsx", b"PK\x03\x04", "application/octet-stream")}
        assert (await c.post(f"{s['base']}/sources/parse-xlsx", files=files)).status_code == 403
    stranger = await _user(session)
    async with _client(session, stranger, "editor") as c:
        assert (await c.get(f"{s['base']}/resolution")).status_code in (403, 404)
        r = await c.post(f"{s['base']}/requirements/{s['width']}/resolution", json={"action": "not_applicable"})
        assert r.status_code in (403, 404)
        # The stranger's own project does not reach the other project's requirement either.
        other = await _project(session, stranger)
        r = await c.post(
            f"{PREFIX}/projects/{other}/requirements/{s['width']}/resolution", json={"action": "not_applicable"}
        )
        assert r.status_code == 404 and r.json()["detail"]["code"] == "requirement_not_found"
    req = await session.get(Requirement, uuid.UUID(s["width"]))
    assert "reqspec_resolution" not in (req.metadata_ or {})


def _xlsx(rows: list[list[object]]) -> bytes:
    book = Workbook()
    for row in rows:
        book.active.append(row)
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


async def test_xlsx_parse_then_dry_run_lists_bad_rows_and_writes_nothing_then_commit_imports(session):
    owner = await _user(session)
    pid = await _project(session, owner)
    base = f"{PREFIX}/projects/{pid}"
    content = _xlsx(
        [
            ["Spec 12, issued for tender"],
            ["Part", "Property", "Operator", "Value", "Unit"],
            *[[r["Part"], r["Property"], r["Operator"], r["Value"], r["Unit"]] for r in ROWS],
        ]
    )
    async with _client(session, owner, "editor") as c:
        r = await c.post(f"{base}/profiles", json={"code": "XL", "mapping": {"columns": COLUMNS}})
        assert r.status_code == 201
        r = await c.post(
            f"{base}/sources/parse-xlsx",
            files={"file": ("spec.xlsx", content, "application/octet-stream")},
            data={"profile_code": "XL"},
        )
        assert r.status_code == 200, r.text
        sheet = r.json()
        assert (sheet["header_row"], sheet["row_numbers"]) == (2, [3, 4, 5, 6])
        body = {
            "profile_code": "XL",
            "source_ref": "spec.xlsx",
            "source_hash": sheet["source_hash"],
            "rows": sheet["rows"],
            "columns": COLUMNS,
        }
        before = await session.scalar(select(func.count()).select_from(Requirement))
        dry = (await c.post(f"{base}/sources/ingest", json={**body, "dry_run": True})).json()
        assert (dry["created"], dry["skipped"], dry["dry_run"], dry["state"]) == (2, 2, True, None)
        assert dry["rejected"] == [
            {"row": 3, "problems": ["entity_missing"]},
            {"row": 4, "problems": ["operator_unknown"]},
        ]
        assert await session.scalar(select(func.count()).select_from(Requirement)) == before
        assert (await c.get(f"{base}/sources")).json()["items"] == []

        done = (await c.post(f"{base}/sources/ingest", json=body)).json()
        assert (done["created"], done["skipped"], done["dry_run"]) == (2, 2, False)
        assert done["state"]["status"] == "extracted"
        assert await session.scalar(select(func.count()).select_from(Requirement)) == before + 2
        again = (await c.post(f"{base}/sources/ingest", json={**body, "dry_run": True})).json()
        assert again["unchanged"] is True

        bad = await c.post(f"{base}/sources/ingest", json={**body, "columns": {"element": "Part"}, "dry_run": True})
        assert bad.status_code == 422 and bad.json()["detail"]["code"] == "mapping_invalid"
        r = await c.post(f"{base}/sources/parse-xlsx", files={"file": ("spec.csv", b"entity,attribute\n", "text/csv")})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "xlsx_unreadable"
