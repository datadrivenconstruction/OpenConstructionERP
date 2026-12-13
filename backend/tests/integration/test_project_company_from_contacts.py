"""A project's company can be a company of the contact list.

Run:
    cd backend
    python -m pytest tests/integration/test_project_company_from_contacts.py -v
"""

import asyncio
import uuid

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from app.database import async_session_factory
from app.main import create_app
from app.modules.users.models import User

pytestmark = __import__("pytest").mark.asyncio


@pytest_asyncio.fixture(scope="module")
async def client():
    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


async def _login(client: AsyncClient, email: str, password: str) -> dict[str, str]:
    for attempt in range(3):
        data = (await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})).json()
        if data.get("access_token"):
            return {"Authorization": f"Bearer {data['access_token']}"}
        await asyncio.sleep(5 * (attempt + 1))
    raise AssertionError(f"login failed: {data}")


async def _user(client: AsyncClient, admin: bool) -> dict[str, str]:
    unique = uuid.uuid4().hex[:8]
    email, password = f"pcc-{unique}@test.io", f"Company{unique}9"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": "Company"}
    )
    assert reg.status_code == 201, reg.text
    if admin:
        from ._auth_helpers import promote_to_admin

        await promote_to_admin(email)
    else:
        async with async_session_factory() as session:
            await session.execute(update(User).where(User.email == email).values(is_active=True))
            await session.commit()
    return await _login(client, email, password)


@pytest_asyncio.fixture(scope="module")
async def admin(client: AsyncClient) -> dict[str, str]:
    return await _user(client, admin=True)


@pytest_asyncio.fixture(scope="module")
async def other(client: AsyncClient) -> dict[str, str]:
    return await _user(client, admin=False)


@pytest_asyncio.fixture(scope="module")
async def world(client: AsyncClient, admin: dict[str, str]) -> dict[str, str]:
    tag = uuid.uuid4().hex[:6].upper()
    project = await client.post("/api/v1/projects/", json={"name": f"PCC {tag}", "currency": "EUR"}, headers=admin)
    assert project.status_code == 201, project.text
    company = await client.post(
        "/api/v1/contacts/",
        json={"contact_type": "client", "company_name": f"Client {tag} GmbH", "party_kind": "legal_entity"},
        headers=admin,
    )
    assert company.status_code == 201, company.text
    person = await client.post(
        "/api/v1/contacts/",
        json={"contact_type": "client", "first_name": "Max", "last_name": tag, "party_kind": "natural_person"},
        headers=admin,
    )
    assert person.status_code == 201, person.text
    entity = await client.post(
        "/api/v1/legal-entities/entities/",
        json={"code": f"C{tag}", "name": "Own Co", "country_code": "DE", "functional_currency": "EUR"},
        headers=admin,
    )
    assert entity.status_code == 201, entity.text
    return {
        "project": project.json()["id"],
        "company": company.json()["id"],
        "company_name": company.json()["company_name"],
        "person": person.json()["id"],
        "entity": entity.json()["id"],
    }


def _url(world: dict[str, str]) -> str:
    return f"/api/v1/legal-entities/projects/{world['project']}/entity"


async def test_contact_company_is_saved_and_read_back(
    client: AsyncClient, admin: dict[str, str], world: dict[str, str]
) -> None:
    put = await client.put(_url(world), json={"company_contact_id": world["company"]}, headers=admin)
    assert put.status_code == 200, put.text
    assert put.json()["company_contact"] == {"id": world["company"], "name": world["company_name"]}
    got = (await client.get(_url(world), headers=admin)).json()
    assert got["company_contact"]["id"] == world["company"]
    project = (await client.get(f"/api/v1/projects/{world['project']}", headers=admin)).json()
    assert project["company_contact_id"] == world["company"]
    assert project["legal_entity_id"] is None


async def test_naming_an_own_company_replaces_the_contact(
    client: AsyncClient, admin: dict[str, str], world: dict[str, str]
) -> None:
    put = await client.put(_url(world), json={"legal_entity_id": world["entity"]}, headers=admin)
    assert put.status_code == 200, put.text
    assert put.json()["company_contact"] is None
    project = (await client.get(f"/api/v1/projects/{world['project']}", headers=admin)).json()
    assert project["company_contact_id"] is None
    assert project["legal_entity_id"] == world["entity"]


async def test_an_own_company_and_a_contact_together_are_refused(
    client: AsyncClient, admin: dict[str, str], world: dict[str, str]
) -> None:
    resp = await client.put(
        _url(world), json={"legal_entity_id": world["entity"], "company_contact_id": world["company"]}, headers=admin
    )
    assert resp.status_code == 422, resp.text


async def test_a_person_or_unknown_contact_is_refused(
    client: AsyncClient, admin: dict[str, str], world: dict[str, str]
) -> None:
    person = await client.put(_url(world), json={"company_contact_id": world["person"]}, headers=admin)
    assert person.status_code == 422, person.text
    missing = await client.put(_url(world), json={"company_contact_id": str(uuid.uuid4())}, headers=admin)
    assert missing.status_code == 404, missing.text


async def test_project_access_is_checked(client: AsyncClient, other: dict[str, str], world: dict[str, str]) -> None:
    resp = await client.put(_url(world), json={"company_contact_id": world["company"]}, headers=other)
    assert resp.status_code in (403, 404), resp.text
    assert (await client.get(_url(world), headers=other)).status_code in (403, 404)


async def test_someone_elses_contact_cannot_be_named(
    client: AsyncClient, other: dict[str, str], world: dict[str, str]
) -> None:
    mine = await client.post("/api/v1/projects/", json={"name": "PCC other", "currency": "EUR"}, headers=other)
    assert mine.status_code == 201, mine.text
    resp = await client.put(
        f"/api/v1/legal-entities/projects/{mine.json()['id']}/entity",
        json={"company_contact_id": world["company"]},
        headers=other,
    )
    assert resp.status_code == 403, resp.text


async def test_company_search_returns_companies_only(
    client: AsyncClient, admin: dict[str, str], world: dict[str, str]
) -> None:
    last = (await client.get(f"/api/v1/contacts/{world['person']}", headers=admin)).json()["last_name"]
    both = await client.get("/api/v1/contacts/search/", params={"q": last}, headers=admin)
    assert world["person"] in {c["id"] for c in both.json()["items"]}
    only = await client.get("/api/v1/contacts/search/", params={"q": last, "companies_only": "true"}, headers=admin)
    assert only.status_code == 200, only.text
    assert world["person"] not in {c["id"] for c in only.json()["items"]}
    tag = world["company_name"].split()[1]
    found = await client.get("/api/v1/contacts/search/", params={"q": tag, "companies_only": "true"}, headers=admin)
    assert world["company"] in {c["id"] for c in found.json()["items"]}
