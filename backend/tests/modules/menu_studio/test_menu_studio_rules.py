# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio rules and pure helpers, each proved on input it must refuse and input it must accept."""

from __future__ import annotations

from typing import Any

import pytest

from app.modules.menu_studio.service import diff_menus, effective_menu, sanitise
from app.modules.menu_studio.validators import check_menu


def _menu(**over: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "schema": "oe.menu/1",
        "areas": ["estimating"],
        "items": [
            {"route": "/", "module": "dashboards", "group": "overview", "order": 0},
            {"route": "/projects", "module": "projects", "group": "overview", "order": 1},
            {"route": "/boq", "module": "boq", "group": "estimating", "order": 0},
            {"route": "/tendering", "module": "tendering", "group": "estimating", "order": 1},
        ],
        "groups": [{"id": "overview", "order": 0, "labels": {}}, {"id": "estimating", "order": 1, "labels": {}}],
        "labels": {},
        "density": "normal",
        "roles": {},
    }
    doc.update(over)
    return doc


async def _ids(doc: dict[str, Any]) -> set[str]:
    return {r.rule_id for r in await check_menu(doc)}


@pytest.mark.asyncio
async def test_a_clean_menu_passes_every_rule() -> None:
    assert await _ids(_menu()) == set()


@pytest.mark.asyncio
async def test_an_unknown_schema_is_refused() -> None:
    assert "menu_studio.schema_known" in await _ids(_menu(schema="oe.menu/9"))


@pytest.mark.asyncio
async def test_a_menu_without_projects_is_refused() -> None:
    items = [i for i in _menu()["items"] if i["route"] != "/projects"]
    assert "menu_studio.core_present" in await _ids(_menu(items=items))


@pytest.mark.asyncio
async def test_a_route_listed_twice_is_refused() -> None:
    items = [*_menu()["items"], {"route": "/boq", "module": "boq", "group": "overview", "order": 5}]
    assert "menu_studio.routes_unique" in await _ids(_menu(items=items))


@pytest.mark.asyncio
async def test_a_label_over_forty_characters_is_refused_and_forty_passes() -> None:
    assert "menu_studio.label_length" in await _ids(_menu(labels={"/boq": {"de": "L" * 41}}))
    assert "menu_studio.label_length" not in await _ids(_menu(labels={"/boq": {"de": "L" * 40}}))


@pytest.mark.asyncio
async def test_an_unknown_role_is_refused_and_a_known_one_passes() -> None:
    assert "menu_studio.roles_known" in await _ids(_menu(roles={"astronaut": {"add": [], "remove": []}}))
    assert "menu_studio.roles_known" not in await _ids(_menu(roles={"estimator": {"add": [], "remove": ["/boq"]}}))


@pytest.mark.asyncio
async def test_an_unknown_module_is_a_warning_and_is_skipped() -> None:
    items = [*_menu()["items"], {"route": "/warp", "module": "warp_drive", "group": "overview", "order": 9}]
    doc = _menu(items=items)
    assert "menu_studio.modules_known" in await _ids(doc)
    clean, skipped = sanitise(doc)
    assert skipped == ["/warp"]
    assert "/warp" not in {i["route"] for i in clean["items"]}


@pytest.mark.asyncio
async def test_a_role_cannot_add_rows() -> None:
    doc = _menu(roles={"site": {"add": ["/finance"], "remove": ["/boq"]}})
    assert "menu_studio.roles_only_narrow" in await _ids(doc)
    clean, _ = sanitise(doc)
    assert clean["roles"]["site"] == {"add": [], "remove": ["/boq"]}


@pytest.mark.asyncio
async def test_more_than_twenty_five_rows_warns() -> None:
    items = _menu()["items"] + [
        {"route": f"/x{n}", "module": None, "group": "overview", "order": 10 + n} for n in range(22)
    ]
    assert "menu_studio.menu_size" in await _ids(_menu(items=items))


def test_effective_menu_only_narrows() -> None:
    doc = _menu(roles={"estimator": {"add": [], "remove": ["/tendering"]}})
    seen = effective_menu(doc, "estimator")
    assert seen is not None
    assert [i["route"] for i in seen["items"]] == ["/", "/projects", "/boq"]
    assert effective_menu(doc, None) is doc
    assert effective_menu(None, "estimator") is None


def test_diff_names_added_removed_renamed_and_moved_rows() -> None:
    before = _menu()
    items = [
        {"route": "/", "module": "dashboards", "group": "overview", "order": 0},
        {"route": "/projects", "module": "projects", "group": "overview", "order": 1},
        {"route": "/tendering", "module": "tendering", "group": "estimating", "order": 0},
        {"route": "/boq", "module": "boq", "group": "estimating", "order": 1},
        {"route": "/rfi", "module": "rfi", "group": "estimating", "order": 2},
    ]
    after = _menu(items=items, labels={"/boq": {"de": "LV"}})
    d = diff_menus(before, after)
    assert d.added == ["/rfi"]
    assert d.removed == []
    assert d.renamed == ["/boq"]
    assert set(d.reordered) == {"/boq", "/tendering"}
    assert diff_menus(None, after).added == [i["route"] for i in items]
