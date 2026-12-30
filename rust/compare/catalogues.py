"""Governance catalogues somebody wrote, for the case files of the modules that list them."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from kit import Case, World

Before = Callable[[World], Awaitable[None]]

#: In the order they can be emptied.
TABLES = ["oe_governance_catalogue_version", "oe_governance_catalogue"]
START = datetime(2026, 2, 3, 4, 5, 6, 789000, tzinfo=UTC)

#: Two versions of one catalogue. Every kind reads some of these lists.
OLD: dict[str, Any] = {
    "version": 1,
    "phases": [
        {"code": "build", "order": 2, "labels": {"en": "Build", "de": "Bauen «Ü»"}},
        {"code": "plan", "order": 1, "name_key": "governance.phase.plan"},
    ],
    "folders": [{"area": "time", "code": "01"}, {"area": "cost", "code": "01"}],
    "readiness_criteria": [{"area": "time", "gate": "G1", "code": "a"}],
    "tiers": [{"code": "low", "limit": 1000}, {"code": "high", "limit": 5}],
    "roles": [{"code": "client"}, {"code": "Architekt"}],
}
NEW: dict[str, Any] = {
    "version": 2,
    "phases": [
        {"code": "late"},
        {"code": "build", "order": 2, "labels": {"de": "Bauen «Ü»", "en": "Build"}},
        {"code": "plan", "order": 0},
    ],
    "folders": [{"area": "time", "code": "01"}, {"area": "time", "code": "02"}],
    "readiness_criteria": [],
    "tiers": [{"code": "low", "limit": 1000.0}, {"code": "high", "limit": 6}],
    "roles": [{"code": "client", "note": None}, {"code": "Zeichner"}],
}


async def add(world: World, key: str, who: str, kind: str, code: str, **values: Any) -> None:
    """One catalogue of a person with its published `versions`."""
    versions = values.pop("versions", ())
    draft = values.pop("draft", {"review_status": "verified", "phases": []})
    row = {"name": f"Own {code}", "based_on": "", "state": "published" if versions else "draft", **values}
    tenant = world.people[who]
    await world.add(TABLES[1], id=key, tenant_id=tenant, kind=kind, code=code, draft_body=json.dumps(draft), **row)
    for number, body in enumerate(versions, start=1):
        await world.add(
            TABLES[0],
            catalogue_id=key,
            version=number,
            body=json.dumps(body, ensure_ascii=False),
            content_hash="0" * 64,
            published_at=START,
        )


async def seed(world: World, kind: str, ids: str) -> None:
    """What ann and ben wrote. `ids` is a pattern with one mark, of the module that calls."""
    await add(world, ids.format(1), "ann", kind, "b_house", based_on=f"tenant:{ids.format(9)}@3", versions=(OLD, NEW))
    await add(world, ids.format(2), "ann", kind, "a_empty", name="Übung", draft={"phases": OLD["phases"]})
    await add(world, ids.format(3), "ann", kind, "c_retired", state="retired", versions=(OLD,))
    await add(world, ids.format(4), "ben", kind, "b_house", versions=(OLD, NEW))
    await add(world, ids.format(5), "ann", "another_kind", ids.format(5), versions=(OLD, NEW))


def listed(path: str, shipped: int, own: int = 3) -> list[Case]:
    """The cases of a list."""

    def check(body: dict[str, Any]) -> bool:
        return [item["source"] for item in body["items"]] == ["shipped"] * shipped + ["tenant"] * own

    def bare(body: dict[str, Any]) -> bool:
        return body["total"] == body["limit"] == shipped

    return [
        Case("catalogues with own ones", path, check=check),
        Case("catalogues, German", path, headers={"Accept-Language": "de"}, check=check),
        Case("catalogues of somebody without own ones", path, who="viewer", check=bare),
        Case("catalogues for a role without the permission", path, who="nobody", expect=403),
        Case("catalogues, a query that means nothing", path + "?limit=1&offset=5", check=check),
    ]


def changed(path: str, ids: str, *lists: str) -> list[Case]:
    """The cases of the differences between two versions. `path` has a mark for the id."""
    first = path.format(ids.format(1))

    def check(body: dict[str, Any]) -> bool:
        return list(body["groups"]) == list(lists)

    german = {"Accept-Language": "de"}
    return [
        Case("changes", first + "?from=1&to=2", check=check),
        Case("changes backwards", first + "?from=2&to=1", check=check),
        Case("changes of one version", first + "?from=2&to=2", check=check),
        Case("changes of a retired one", path.format(ids.format(3)) + "?from=1&to=1", check=check),
        Case("changes to a version that is not there", first + "?from=1&to=3", expect=404),
        Case("changes to a version that is not there, German", first + "?from=1&to=3", expect=404, headers=german),
        Case("changes of somebody else's catalogue", path.format(ids.format(4)) + "?from=1&to=2", expect=404),
        Case("changes for an admin who did not write it", first + "?from=1&to=2", who="admin", expect=404),
        Case("changes of an unknown catalogue", path.format(ids.format(9)) + "?from=1&to=2", expect=404),
        Case("changes from nothing", first + "?to=2", expect=422, by="python"),
        Case("changes from version 0", first + "?from=0&to=2", expect=422, by="python"),
        Case("changes of a catalogue that is none", path.format("nothing") + "?from=1&to=2", expect=0, by="python"),
    ]


def another_kind(path: str, ids: str) -> Case:
    """A catalogue the caller wrote, asked for by a route of another kind."""
    return Case("changes of another kind", path.format(ids.format(5)) + "?from=1&to=2", expect=404)


def pin(table: str, source: str = "shipped", code: str = "neutral", version: int = 1) -> Before:
    """Another catalogue for the project "mine"."""

    async def change(world: World) -> None:
        await world.db.execute(
            f"UPDATE {table} SET catalogue_source=$2, catalogue_id=$3, catalogue_version=$4 WHERE project_id=$1",
            world.projects["mine"],
            source,
            code,
            version,
        )

    return change


def of_country(code: str | None, subdivision: str | None = None) -> Before:
    """Another country for the project "mine". Put back after the cases of the module."""

    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_projects_project SET country_code = $2, subdivision_code = $3 WHERE id = $1",
            world.projects["mine"],
            code,
            subdivision,
        )

    return change


def by_country(path: str) -> list[Case]:
    """Follow the cases of `pinned`, for a kind whose catalogue the country names until one is pinned."""
    mine = path.format("{mine}")
    return [
        Case(f"nothing pinned, {name}", mine, before=of_country(code), check=lambda body, own=own: body["id"] == own)
        for name, code, own in (
            ("Germany", "DE", "de"),
            ("Germany in small letters", "de", "de"),
            ("a country without a catalogue", "ZZ", "neutral"),
            ("no country", None, "neutral"),
        )
    ]


def pinned(table: str, path: str, without: int) -> list[Case]:
    """The cases of the catalogue the project "mine" has pinned in `table`.

    `path` has a mark for the project. `without` is the status before there is a row.
    """
    mine, german = path.format("{mine}"), {"Accept-Language": "de"}

    async def gone(world: World) -> None:
        await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", world.projects["mine"])

    return [
        Case("pinned catalogue", mine, check=lambda body: body["id"] == "neutral"),
        Case("pinned catalogue of a version that is gone", mine, expect=404, before=pin(table, version=9)),
        Case("pinned catalogue of a version that is gone, German", mine, expect=404, headers=german),
        Case("pinned catalogue nobody knows", mine, expect=404, before=pin(table, code="nothing")),
        Case("pinned catalogue of a pack", mine, expect=404, by="python", before=pin(table, source="pack")),
        Case("nothing pinned", mine, expect=without, before=gone),
        Case("nothing pinned, German", mine, expect=without, headers=german),
    ]
