"""Forms API: every endpoint, tenant/project ownership (404 for foreign), versioning, required fields."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.forms.router import router as forms_router
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.tenant_isolation


@pytest_asyncio.fixture
async def session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


async def _user(session) -> uuid.UUID:
    u = User(email=f"f{uuid.uuid4().hex[:8]}@example.com", hashed_password="x")
    session.add(u)
    await session.flush()
    return u.id


async def _project(session, owner: uuid.UUID, country: str | None = None) -> uuid.UUID:
    p = Project(name="P", owner_id=owner, country_code=country)
    session.add(p)
    await session.flush()
    return p.id


def _app(session, caller: uuid.UUID) -> FastAPI:
    app = FastAPI()
    app.include_router(forms_router, prefix="/f")

    async def _s() -> AsyncIterator:
        yield session

    async def _uid() -> str:
        return str(caller)

    async def _payload() -> dict[str, Any]:
        return {"sub": str(caller), "role": "admin", "permissions": []}

    app.dependency_overrides[get_session] = _s
    app.dependency_overrides[get_current_user_id] = _uid
    app.dependency_overrides[get_current_user_payload] = _payload
    return app


@asynccontextmanager
async def _http(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


def _checklist(label_a: str, label_b: str, **extra: Any) -> list[dict[str, Any]]:
    return [
        {"key": "gate", "type": "single_choice", "label": "Gate", "options": ["yes", "no"], "required": True},
        {"key": "a", "type": "pass_fail_na", "label": label_a, "required": True, **extra},
        {
            "key": "b",
            "type": "pass_fail_na",
            "label": label_b,
            "visible_if": {"field": "gate", "op": "eq", "value": "yes"},
        },
    ]


# Two country setups: German metric/EUR wording, US imperial/USD wording.
COUNTRIES = [
    ("DE", "Bewehrungsabnahme", "Betondeckung", "Abstand", "mm"),
    ("US", "Rebar inspection", "Concrete cover", "Spacing", "in"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("country", "name", "label_a", "label_b", "unit"), COUNTRIES)
async def test_template_lifecycle_and_versioning(session, country, name, label_a, label_b, unit) -> None:
    owner = await _user(session)
    project = await _project(session, owner, country)
    async with _http(_app(session, owner)) as c:
        body = {
            "project_id": str(project),
            "name": name,
            "category": "quality",
            "fields": [*_checklist(label_a, label_b), {"type": "number", "label": "Cover", "unit": unit}],
        }
        r = await c.post("/f/templates", json=body)
        assert r.status_code == 201, r.text
        tpl = r.json()
        assert tpl["version"] == 1 and tpl["is_seed"] is False
        assert any(f["unit"] == unit for f in tpl["fields"] if f["type"] == "number")

        # Metadata-only edit keeps the version; editing fields bumps it.
        r = await c.patch(f"/f/templates/{tpl['id']}", json={"description": "d"})
        assert r.json()["version"] == 1
        r = await c.patch(f"/f/templates/{tpl['id']}", json={"fields": body["fields"][:2]})
        assert r.json()["version"] == 2

        r = await c.get("/f/templates", params={"project_id": str(project), "q": name[:5].lower()})
        assert [t["id"] for t in r.json()] == [tpl["id"]]
        assert r.json()[0]["field_count"] == 2

        r = await c.post(f"/f/templates/{tpl['id']}/duplicate")
        assert r.status_code == 201
        copy = r.json()
        assert copy["status"] == "draft" and copy["version"] == 1 and copy["name"].endswith("(copy)")

        r = await c.get("/f/categories", params={"project_id": str(project)})
        counts = {c_["key"]: c_["template_count"] for c_ in r.json()}
        assert counts["quality"] == 2

        assert (await c.delete(f"/f/templates/{copy['id']}")).status_code == 204
        assert (await c.get(f"/f/templates/{copy['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_invalid_template_is_422_with_issues(session) -> None:
    owner = await _user(session)
    async with _http(_app(session, owner)) as c:
        one_option = [{"key": "x", "type": "single_choice", "label": "A", "options": ["only"]}]
        r = await c.post("/f/templates", json={"name": "T", "fields": one_option})
        assert r.status_code == 422
        assert r.json()["detail"]["issues"]
        assert (await c.post("/f/templates", json={"name": "T"})).status_code == 422  # no fields
        assert (await c.post("/f/templates", json={"name": "T", "category": "nope"})).status_code == 422
        assert (await c.post("/f/templates", json={"name": ""})).status_code == 422


@pytest.mark.asyncio
async def test_foreign_project_is_404_on_every_endpoint(session) -> None:
    victim = await _user(session)
    attacker = await _user(session)
    vproject = await _project(session, victim)
    aproject = await _project(session, attacker)
    async with _http(_app(session, victim)) as c:
        tpl = (
            await c.post(
                "/f/templates",
                json={"project_id": str(vproject), "name": "T", "fields": _checklist("A", "B")},
            )
        ).json()
        sub = (await c.post("/f/submissions", json={"project_id": str(vproject), "template_id": tpl["id"]})).json()

    t, s = tpl["id"], sub["id"]
    calls = [
        ("get", "/f/templates", {"params": {"project_id": str(vproject)}}),
        ("get", "/f/categories", {"params": {"project_id": str(vproject)}}),
        ("post", "/f/templates", {"json": {"project_id": str(vproject), "name": "x"}}),
        ("get", f"/f/templates/{t}", {}),
        ("patch", f"/f/templates/{t}", {"json": {"name": "hax"}}),
        ("post", f"/f/templates/{t}/duplicate", {}),
        ("delete", f"/f/templates/{t}", {}),
        ("get", "/f/submissions", {"params": {"project_id": str(vproject)}}),
        ("post", "/f/submissions", {"json": {"project_id": str(vproject), "template_id": t}}),
        ("post", "/f/submissions", {"json": {"project_id": str(aproject), "template_id": t}}),
        ("get", f"/f/submissions/{s}", {}),
        ("patch", f"/f/submissions/{s}", {"json": {"title": "hax"}}),
        ("post", f"/f/submissions/{s}/complete", {}),
        ("get", f"/f/submissions/{s}/export/pdf", {}),
        ("post", f"/f/submissions/{s}/create-inspection", {}),
        ("post", f"/f/submissions/{s}/raise-ncr", {}),
        ("delete", f"/f/submissions/{s}", {}),
    ]
    async with _http(_app(session, attacker)) as c:
        for method, url, kw in calls:
            r = await getattr(c, method)(url, **kw)
            assert r.status_code == 404, (method, url, r.status_code, r.text)

    # The victim's data is untouched.
    async with _http(_app(session, victim)) as c:
        assert (await c.get(f"/f/templates/{t}")).json()["name"] == "T"
        assert (await c.get(f"/f/submissions/{s}")).json()["title"] is None


@pytest.mark.asyncio
async def test_global_template_usable_by_any_project_but_foreign_project_template_is_not(session) -> None:
    a, b = await _user(session), await _user(session)
    pa, pb = await _project(session, a), await _project(session, b)
    async with _http(_app(session, a)) as c:
        glob = (await c.post("/f/templates", json={"name": "G", "fields": _checklist("A", "B")})).json()
        own = (
            await c.post("/f/templates", json={"project_id": str(pa), "name": "O", "fields": _checklist("A", "B")})
        ).json()
    async with _http(_app(session, b)) as c:
        assert (
            await c.post("/f/submissions", json={"project_id": str(pb), "template_id": glob["id"]})
        ).status_code == 201
        assert (
            await c.post("/f/submissions", json={"project_id": str(pb), "template_id": own["id"]})
        ).status_code == 404
        listed = (await c.get("/f/templates", params={"project_id": str(pb)})).json()
        assert [t["id"] for t in listed] == [glob["id"]]


@pytest.mark.asyncio
@pytest.mark.parametrize(("country", "name", "label_a", "label_b", "unit"), COUNTRIES)
async def test_submission_lifecycle_required_snapshot_and_result(
    session, country, name, label_a, label_b, unit
) -> None:
    owner = await _user(session)
    project = await _project(session, owner, country)
    async with _http(_app(session, owner)) as c:
        tpl = (
            await c.post(
                "/f/templates",
                json={
                    "project_id": str(project),
                    "name": name,
                    "category": "quality",
                    "fields": _checklist(label_a, label_b),
                },
            )
        ).json()
        r = await c.post("/f/submissions", json={"project_id": str(project), "template_id": tpl["id"]})
        assert r.status_code == 201
        sub = r.json()
        assert sub["submission_number"] == "FRM-001" and sub["status"] == "draft"
        second = (await c.post("/f/submissions", json={"project_id": str(project), "template_id": tpl["id"]})).json()
        assert second["submission_number"] == "FRM-002"

        # Required fields are enforced on complete.
        r = await c.post(f"/f/submissions/{sub['id']}/complete")
        assert r.status_code == 422
        assert {i["field_key"] for i in r.json()["detail"]["issues"]} == {"gate", "a"}

        # Editing the template does not touch the frozen snapshot.
        await c.patch(f"/f/templates/{tpl['id']}", json={"fields": [{"key": "z", "type": "short_text", "label": "Z"}]})
        assert (await c.get(f"/f/submissions/{sub['id']}")).json()["template_snapshot"][1]["label"] == label_a

        # Answers merge key by key.
        await c.patch(f"/f/submissions/{sub['id']}", json={"answers": {"gate": "yes"}})
        r = await c.patch(f"/f/submissions/{sub['id']}", json={"answers": {"a": "pass"}})
        assert r.json()["answers"] == {"gate": "yes", "a": "pass"}

        # A bad value is a 422 even when nothing is missing.
        r = await c.post(f"/f/submissions/{sub['id']}/complete", json={"answers": {"gate": "maybe"}})
        assert r.status_code == 422

        r = await c.post(f"/f/submissions/{sub['id']}/complete", json={"answers": {"b": "pass"}})
        assert r.status_code == 200, r.text
        done = r.json()
        assert done["status"] == "completed" and done["result"] == "pass" and done["completed_by"] == str(owner)

        assert (await c.post(f"/f/submissions/{sub['id']}/complete")).status_code == 400
        assert (await c.patch(f"/f/submissions/{sub['id']}", json={"title": "x"})).status_code == 400

        lst = (await c.get("/f/submissions", params={"project_id": str(project), "status": "completed"})).json()
        assert [s["id"] for s in lst] == [sub["id"]]
        assert (await c.get("/f/submissions", params={"project_id": str(project), "category": "safety"})).json() == []

        pdf = await c.get(f"/f/submissions/{sub['id']}/export/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

        assert (await c.delete(f"/f/submissions/{second['id']}")).status_code == 204
        assert (await c.get(f"/f/submissions/{second['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_stale_answer_in_a_hidden_field_does_not_fail_the_form(session) -> None:
    owner = await _user(session)
    project = await _project(session, owner)
    async with _http(_app(session, owner)) as c:
        tpl = (
            await c.post("/f/templates", json={"project_id": str(project), "name": "T", "fields": _checklist("A", "B")})
        ).json()
        sub = (await c.post("/f/submissions", json={"project_id": str(project), "template_id": tpl["id"]})).json()
        # b was failed while the gate was "yes", then the gate flipped to "no" and hid b.
        r = await c.post(
            f"/f/submissions/{sub['id']}/complete",
            json={"answers": {"gate": "no", "a": "pass", "b": "fail"}},
        )
        assert r.status_code == 200, r.text
        assert r.json()["result"] == "pass"
        assert (await c.post(f"/f/submissions/{sub['id']}/raise-ncr")).status_code == 400


@pytest.mark.asyncio
async def test_archived_template_cannot_be_filled(session) -> None:
    owner = await _user(session)
    project = await _project(session, owner)
    async with _http(_app(session, owner)) as c:
        tpl = (
            await c.post(
                "/f/templates",
                json={"project_id": str(project), "name": "T", "status": "archived", "fields": _checklist("A", "B")},
            )
        ).json()
        r = await c.post("/f/submissions", json={"project_id": str(project), "template_id": tpl["id"]})
        assert r.status_code == 409


@pytest.mark.asyncio
async def test_raise_ncr_and_inspection_from_failed_form_are_idempotent(session) -> None:
    owner = await _user(session)
    project = await _project(session, owner)
    async with _http(_app(session, owner)) as c:
        tpl = (
            await c.post("/f/templates", json={"project_id": str(project), "name": "T", "fields": _checklist("A", "B")})
        ).json()
        sub = (await c.post("/f/submissions", json={"project_id": str(project), "template_id": tpl["id"]})).json()
        assert (await c.post(f"/f/submissions/{sub['id']}/create-inspection")).status_code == 400  # not completed
        await c.post(
            f"/f/submissions/{sub['id']}/complete", json={"answers": {"gate": "yes", "a": "fail", "b": "pass"}}
        )

        r1 = await c.post(f"/f/submissions/{sub['id']}/create-inspection")
        assert r1.status_code == 201 and r1.json()["created"] is True
        r2 = await c.post(f"/f/submissions/{sub['id']}/create-inspection")
        assert r2.json()["created"] is False and r2.json()["inspection_id"] == r1.json()["inspection_id"]

        n1 = await c.post(f"/f/submissions/{sub['id']}/raise-ncr", json={"severity": "critical"})
        assert n1.status_code == 201 and n1.json()["created"] is True
        n2 = await c.post(f"/f/submissions/{sub['id']}/raise-ncr")
        assert n2.json()["created"] is False and n2.json()["ncr_id"] == n1.json()["ncr_id"]
        assert (await c.post(f"/f/submissions/{sub['id']}/raise-ncr", json={"severity": "bogus"})).status_code == 422


@pytest.mark.asyncio
async def test_explicit_null_cannot_blank_a_required_template_column(session) -> None:
    owner = await _user(session)
    project = await _project(session, owner)
    async with _http(_app(session, owner)) as c:
        tpl = (
            await c.post("/f/templates", json={"project_id": str(project), "name": "T", "fields": _checklist("A", "B")})
        ).json()
        for key in ("name", "category", "status"):
            r = await c.patch(f"/f/templates/{tpl['id']}", json={key: None})
            assert r.status_code == 422, (key, r.status_code)
        assert (await c.patch(f"/f/templates/{tpl['id']}", json={"description": None})).status_code == 200


@pytest.mark.asyncio
async def test_pdf_leaves_out_fields_of_a_branch_that_is_not_taken(session) -> None:
    owner = await _user(session)
    project = await _project(session, owner)
    async with _http(_app(session, owner)) as c:
        tpl = (
            await c.post(
                "/f/templates",
                json={"project_id": str(project), "name": "T", "fields": _checklist("Cover depth", "Hidden spacing")},
            )
        ).json()
        sub = (await c.post("/f/submissions", json={"project_id": str(project), "template_id": tpl["id"]})).json()
        await c.post(
            f"/f/submissions/{sub['id']}/complete",
            json={"answers": {"gate": "no", "a": "pass", "b": "fail"}},
        )
        pdf = (await c.get(f"/f/submissions/{sub['id']}/export/pdf")).content
        assert b"Cover depth" in pdf and b"Hidden spacing" not in pdf
