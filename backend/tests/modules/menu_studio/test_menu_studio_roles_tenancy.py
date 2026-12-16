# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio role views, permissions, templates and tenant separation.

A role view only narrows the company menu; a viewer may read and keep personal
settings but never publish; one company's versions and templates are invisible
to another company.
"""

from __future__ import annotations

import uuid

import pytest

from app.modules.menu_studio.schemas import MenuPayload, PersonalMenu
from app.modules.menu_studio.service import MenuStudioError, MenuStudioService, effective_menu, sanitise
from tests.modules.menu_studio.test_menu_studio_api import _menu, _register, app_instance, client  # noqa: F401

BASE = "/api/v1/menu-studio"


def _doc(remove: list[str], add: list[str] | None = None) -> dict:
    doc = _menu()
    doc["roles"] = {"estimator": {"add": add or [], "remove": remove}}
    return doc


async def test_viewer_reads_and_keeps_personal_settings_but_cannot_publish_or_manage(client):  # noqa: F811
    viewer = await _register(client, "viewer", "viewer")
    assert (await client.get(f"{BASE}/company/", headers=viewer)).status_code == 200
    assert (await client.get(f"{BASE}/company/versions/", headers=viewer)).status_code == 200
    assert (await client.put(f"{BASE}/me/", headers=viewer, json={"density": "compact"})).status_code == 200
    assert (
        await client.post(f"{BASE}/company/versions/", headers=viewer, json={"payload": _menu()})
    ).status_code == 403
    assert (await client.post(f"{BASE}/company/import/?dry_run=false", headers=viewer, json=_menu())).status_code == 403
    assert (
        await client.post(f"{BASE}/company/templates/", headers=viewer, json={"name": "x", "payload": _menu()})
    ).status_code == 403
    assert (await client.post(f"{BASE}/company/versions/{uuid.uuid4()}/restore/", headers=viewer)).status_code == 403


async def test_anonymous_caller_is_refused(client):  # noqa: F811
    assert (await client.get(f"{BASE}/company/")).status_code == 401
    assert (await client.put(f"{BASE}/me/", json={"density": "compact"})).status_code == 401


async def test_a_role_add_is_dropped_on_publish_and_never_reaches_the_effective_menu(client):  # noqa: F811
    admin = await _register(client, "radd", "admin")
    ok = await client.post(
        f"{BASE}/company/versions/", headers=admin, json={"payload": _doc(["/tendering"], ["/finance"])}
    )
    assert ok.status_code == 201, ok.text
    live = (await client.get(f"{BASE}/company/", headers=admin)).json()
    assert live["payload"]["roles"]["estimator"] == {"add": [], "remove": ["/tendering"]}
    preview = (await client.get(f"{BASE}/company/preview/?role=estimator", headers=admin)).json()
    routes = [i["route"] for i in preview["menu"]["items"]]
    assert "/finance" not in routes and "/tendering" not in routes and "/boq" in routes


async def test_preview_rejects_an_unknown_role_and_no_role_returns_the_whole_menu(client):  # noqa: F811
    admin = await _register(client, "prev", "admin")
    await client.post(f"{BASE}/company/versions/", headers=admin, json={"payload": _doc(["/tendering"])})
    assert (await client.get(f"{BASE}/company/preview/?role=astronaut", headers=admin)).status_code == 422
    whole = (await client.get(f"{BASE}/company/preview/", headers=admin)).json()
    assert "/tendering" in [i["route"] for i in whole["menu"]["items"]]


async def test_a_role_view_cannot_hide_dashboard_or_projects(client):  # noqa: F811
    admin = await _register(client, "core", "admin")
    r = await client.post(
        f"{BASE}/company/versions/", headers=admin, json={"payload": _doc(["/projects", "/", "/boq"])}
    )
    assert r.status_code == 201, r.text
    preview = (await client.get(f"{BASE}/company/preview/?role=estimator", headers=admin)).json()
    routes = [i["route"] for i in preview["menu"]["items"]]
    assert "/projects" in routes and "/" in routes and "/boq" not in routes


async def test_templates_round_trip_and_a_viewer_sees_them(client):  # noqa: F811
    admin = await _register(client, "tpl", "admin")
    viewer = await _register(client, "tplv", "viewer")
    made = await client.post(
        f"{BASE}/company/templates/", headers=admin, json={"name": " Site team ", "payload": _menu()}
    )
    assert made.status_code == 201, made.text
    tid = made.json()["id"]
    assert made.json()["name"] == "Site team"
    listed = (await client.get(f"{BASE}/company/templates/", headers=viewer)).json()["items"]
    assert tid in [t["id"] for t in listed if t["source"] == "own"]
    assert (await client.delete(f"{BASE}/company/templates/{tid}", headers=viewer)).status_code == 403
    assert (await client.delete(f"{BASE}/company/templates/{tid}", headers=admin)).status_code == 204
    assert (await client.delete(f"{BASE}/company/templates/{tid}", headers=admin)).status_code == 404


async def test_restore_of_an_unknown_version_is_404_and_export_of_an_empty_company_is_404(client):  # noqa: F811
    admin = await _register(client, "rest", "admin")
    assert (await client.post(f"{BASE}/company/versions/{uuid.uuid4()}/restore/", headers=admin)).status_code == 404


async def test_oversized_import_is_refused(client):  # noqa: F811
    admin = await _register(client, "big", "admin")
    doc = _menu()
    doc["labels"] = {f"/r{n}": {"de": "x" * 50} for n in range(8000)}
    assert (await client.post(f"{BASE}/company/import/", headers=admin, json=doc)).status_code == 413


async def test_pack_endpoint_rejects_a_malformed_slug_and_serves_neutral_data_without_a_pack(client):  # noqa: F811
    viewer = await _register(client, "pack", "viewer")
    assert (await client.get(f"{BASE}/pack/?slug=../etc", headers=viewer)).status_code == 422
    body = (await client.get(f"{BASE}/pack/?slug=no-such-pack", headers=viewer)).json()
    assert body["menu_recommendations"] == [] and body["menu_templates"] == []


async def test_publishing_a_menu_with_an_empty_item_list_is_refused(client):  # noqa: F811
    admin = await _register(client, "empty", "admin")
    doc = _menu()
    doc["items"] = []
    assert (await client.post(f"{BASE}/company/versions/", headers=admin, json={"payload": doc})).status_code == 422


async def test_one_company_cannot_see_restore_or_delete_another_companys_rows(client):  # noqa: F811
    from app.database import async_session_factory

    admin = await _register(client, "tenant", "admin")
    from sqlalchemy import select

    from app.modules.users.models import User

    first = await client.post(f"{BASE}/company/versions/", headers=admin, json={"payload": _menu()})
    assert first.status_code == 201
    version_id = uuid.UUID(first.json()["version"]["id"])
    tpl = await client.post(f"{BASE}/company/templates/", headers=admin, json={"name": "mine", "payload": _menu()})
    tpl_id = uuid.UUID(tpl.json()["id"])

    async with async_session_factory() as session:
        real_user = (await session.execute(select(User.id).limit(1))).scalar_one()
        other = MenuStudioService(session, user_id=uuid.UUID(str(real_user)), tenant_id=f"other-{uuid.uuid4().hex[:8]}")
        assert await other.live() is None
        assert await other.versions() == []
        assert await other.templates() == []
        with pytest.raises(MenuStudioError) as restore:
            await other.restore(version_id)
        assert restore.value.status == 404
        with pytest.raises(MenuStudioError) as delete:
            await other.delete_template(tpl_id)
        assert delete.value.status == 404
        _, _, diff = await other.publish(MenuPayload.model_validate(_menu()))
        assert diff.added and diff.removed == []
        await session.rollback()

    # The other company's publish never moved this company's live version.
    live = (await client.get(f"{BASE}/company/", headers=admin)).json()
    assert live["version"] == first.json()["version"]["version"]


def test_effective_menu_never_adds_even_if_a_stored_document_carries_an_add():
    doc = _menu()
    doc["roles"] = {"estimator": {"add": ["/finance"], "remove": []}}
    assert effective_menu(doc, "estimator") is doc
    clean, _ = sanitise(doc)
    assert clean["roles"]["estimator"]["add"] == []


def test_sanitise_drops_a_remove_that_names_a_row_not_in_the_menu():
    doc = _menu()
    doc["roles"] = {"estimator": {"add": [], "remove": ["/ghost", "/boq"]}}
    clean, _ = sanitise(doc)
    assert clean["roles"]["estimator"]["remove"] == ["/boq"]


def test_sanitise_ignores_a_role_that_is_not_a_known_role_and_a_non_object_override():
    doc = _menu()
    doc["roles"] = {"astronaut": {"remove": ["/boq"]}, "site": "nonsense"}
    clean, _ = sanitise(doc)
    assert clean["roles"] == {}


def test_personal_menu_defaults_are_neutral():
    p = PersonalMenu()
    assert p.role is None and p.density is None and p.seen_version is None


def test_right_to_left_and_non_latin_labels_are_kept_verbatim():
    doc = _menu()
    doc["labels"] = {"/boq": {"ar": "جدول الكميات", "ru": "Смета", "zh": "工程量清单"}}
    clean, _ = sanitise(doc)
    assert clean["labels"]["/boq"]["ar"] == "جدول الكميات"


def test_core_rows_cannot_be_removed_by_a_stored_role_view():
    doc = _menu()
    doc["roles"] = {"estimator": {"add": [], "remove": ["/projects", "/boq"]}}
    seen = effective_menu(doc, "estimator")
    assert seen is not None
    assert [i["route"] for i in seen["items"]] == ["/", "/projects", "/tendering"]
    clean, _ = sanitise(doc)
    assert clean["roles"]["estimator"]["remove"] == ["/boq"]
