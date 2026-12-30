"""Menu Studio: the published company menu, its versions and templates and the personal settings."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from kit import Case, World

TABLES = ["oe_menu_studio_template", "oe_menu_studio_version"]
COMPANY = "/api/v1/menu-studio/company/"
PREVIEW = COMPANY + "preview/"
VERSIONS, ME = COMPANY + "versions/", "/api/v1/menu-studio/me/"
TEMPLATES = COMPANY + "templates/"
TEMPLATE, THEIRS = "7e0a0000-0000-4000-8000-000000000001", "7e0a0000-0000-4000-8000-000000000002"


def item(route: str, order: int, group: str = "work") -> dict[str, Any]:
    return {"route": route, "module": None, "group": group, "order": order}


MENU = {
    "schema": "oe.menu/1",
    "areas": ["büro", "площадка"],
    "items": [item("/", 0), item("/projects", 1), item("/boq", 2), item("/takeoff?tab=measurements", 3)],
    "groups": [{"id": "work", "order": 1, "labels": {"de": "Ausführung", "ja": "施工", "ar": "التنفيذ"}}],
    "labels": {"/boq": {"de": "Leistungsverzeichnis", "ru": "Смета"}},
    "density": "normal",
    "roles": {
        "site": {"add": [], "remove": ["/boq", "/", "/not-in-the-menu"]},
        "finance": {"add": [], "remove": ["/projects"]},
    },
}


async def publish(world: World, version: int, payload: Any, tenant: str = "workspace", **values: Any) -> None:
    await world.add(
        "oe_menu_studio_version",
        tenant_id=tenant,
        version=version,
        payload=json.dumps(payload),
        created_by=world.people["admin"],
        **values,
    )


async def seed(world: World) -> None:
    moment = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
    await publish(world, 2, MENU, created_at=moment)
    fewer = [item("/", 0), item("/old", 1)]
    await publish(world, 1, {**MENU, "density": "compact", "items": fewer}, note="Erste", restored_from=3)
    await publish(world, 9, {**MENU, "density": "descriptions"}, tenant="another-company")
    for id, tenant in ((TEMPLATE, "workspace"), (THEIRS, "another-company")):
        await world.add(
            "oe_menu_studio_template", id=id, tenant_id=tenant, name="Site", payload=json.dumps(MENU), created_by=None
        )


def personal(who: str, settings: Any) -> Callable[[World], Awaitable[None]]:
    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_users_user SET metadata = metadata::jsonb || $2::jsonb WHERE id = $1",
            world.people[who],
            json.dumps({"menu_studio": settings}),
        )

    return change


def published(version: int, payload: Any, created_at: datetime | None = None) -> Callable[[World], Awaitable[None]]:
    async def change(world: World) -> None:
        await publish(world, version, payload, **({"created_at": created_at} if created_at else {}))

    return change


async def whole_again(world: World) -> None:
    """Without the version Python answers for, and with a whole menu as the latest one."""
    await world.db.execute("DELETE FROM oe_menu_studio_version WHERE tenant_id = 'workspace' AND version = 6")
    await publish(world, 7, MENU, created_at=datetime(2026, 3, 4, 5, 6, 7, 120, tzinfo=UTC))


def routes(*names: str):  # noqa: ANN201
    return lambda body: [row["route"] for row in body["effective"]["items"]] == list(names)


ALL = ("/", "/projects", "/boq", "/takeoff?tab=measurements")
NOBODY = {"density": None, "role": None, "seen_version": None}

EMPTY = [
    Case(
        "nothing published",
        COMPANY,
        check=lambda body: body["version"] is None and body["effective"] is None and not body["can_publish"],
    ),
    Case("nothing to preview", PREVIEW, check=lambda body: body == {"version": None, "menu": None}),
    Case("no versions", VERSIONS, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 1}),
]
CASES = [
    Case("preview, every row", PREVIEW, check=lambda body: body == {"version": 2, "menu": MENU}),
    Case(
        "preview for the site",
        PREVIEW + "?role=site",
        who="viewer",
        check=lambda body: (
            [row["route"] for row in body["menu"]["items"]] == ["/", "/projects", "/takeoff?tab=measurements"]
        ),
    ),
    Case("preview for finance", PREVIEW + "?role=finance", check=lambda body: body["menu"] == MENU),
    Case("preview for a role without a view", PREVIEW + "?role=estimator", check=lambda body: body["menu"] == MENU),
    *(
        Case(f"preview, no such role {role!r}", PREVIEW + "?role=" + role, expect=422, by="python")
        for role in ("", "Site", "r" * 41)
    ),
    Case(
        "versions of this company with what each changed",
        VERSIONS,
        check=lambda body: (
            [(row["version"], row["added"], row["removed"]) for row in body["items"]] == [(2, 3, 1), (1, 2, 0)]
        ),
    ),
    Case("versions, viewer", VERSIONS, who="viewer"),
    Case("my own settings, none", ME, check=lambda body: body == NOBODY),
    Case(
        "the newest version of this company",
        COMPANY,
        check=lambda body: body["version"] == 2 and body["payload"] == MENU == body["effective"],
    ),
    Case(
        "a role loses rows, never the way back",
        COMPANY,
        before=personal("ann", {"role": "site"}),
        check=routes("/", "/projects", "/takeoff?tab=measurements"),
    ),
    Case("my own settings", ME, check=lambda body: body == {**NOBODY, "role": "site"}),
    Case("settings of someone else", ME, who="ben", check=lambda body: body == NOBODY),
    Case("someone else keeps them", COMPANY, who="ben", check=routes(*ALL)),
    Case(
        "a role that only names the way back",
        COMPANY,
        who="ben",
        before=personal("ben", {"role": "finance"}),
        check=routes(*ALL),
    ),
    Case(
        "a role without a view",
        COMPANY,
        who="ben",
        before=personal("ben", {"role": "Bauführer"}),
        check=lambda body: body["personal"]["role"] == "Bauführer",
    ),
    Case(
        "all personal settings",
        COMPANY,
        who="ben",
        before=personal("ben", {"density": "compact", "role": "site", "seen_version": 2}),
        check=lambda body: body["personal"] == {"density": "compact", "role": "site", "seen_version": 2},
    ),
    *(
        Case(
            f"personal settings that are refused: {settings}",
            COMPANY,
            who="ben",
            before=personal("ben", settings),
            check=lambda body: body["personal"] == NOBODY,
        )
        for settings in (
            None,
            [],
            "x",
            {},
            {"role": "site", "pins": []},
            {"role": "site", "density": "huge"},
            {"role": "r" * 41},
            {"role": 5},
            {"seen_version": -1},
            {"seen_version": []},
        )
    ),
    *(
        Case(
            f"a seen version written as {value!r}",
            COMPANY,
            who="ben",
            by="python",
            before=personal("ben", {"seen_version": value}),
        )
        for value in ("5", 5.0, True)
    ),
    Case("my own seen version, true", ME, who="ben", by="python"),
    Case("a viewer may read, not publish", COMPANY, who="viewer", check=lambda body: body["can_publish"] is False),
    Case("a manager may not publish", COMPANY, who="manager", check=lambda body: body["can_publish"] is False),
    Case("an administrator may publish", COMPANY, who="admin", check=lambda body: body["can_publish"] is True),
    Case("without the last slash", COMPANY.rstrip("/"), by="python", expect=0),
    Case(
        "an empty menu",
        COMPANY,
        before=published(3, {}),
        check=lambda body: body["payload"] == {} and body["effective"] is None,
    ),
    Case(
        "a menu with a role view but no rows",
        COMPANY,
        before=published(4, {"roles": {"site": {"remove": ["/a"]}}}),
        check=lambda body: body["effective"]["items"] == [],
    ),
    Case("preview of a menu without rows", PREVIEW + "?role=site", check=lambda body: body["menu"]["items"] == []),
    Case("empty parts", COMPANY, before=published(5, {"items": None, "roles": None, "labels": []})),
    Case(
        "versions with empty menus", VERSIONS, check=lambda body: [r["added"] for r in body["items"]] == [0, 0, 0, 3, 2]
    ),
    Case(
        "a fraction in the menu", COMPANY, by="python", before=published(6, {"items": [{"route": "/", "order": 1.5}]})
    ),
    # Last, so that the timing reads a whole menu again.
    Case(
        "a new version with parts of a second",
        COMPANY,
        before=whole_again,
        check=lambda body: body["version"] == 7 and body["published_at"] == "2026-03-04T05:06:07.000120Z",
    ),
]


PACK = "/api/v1/menu-studio/pack/"


async def more_templates(world: World) -> None:
    for name, payload in (("Büro", {"a": [1, 2.5, None]}), ("abc", {})):
        await world.add(
            "oe_menu_studio_template",
            tenant_id="workspace",
            name=name,
            payload=json.dumps(payload),
            created_by=world.people["admin"],
        )


CASES += [
    Case("templates", TEMPLATES, check=lambda body: [t["id"] for t in body["items"]] == [TEMPLATE]),
    Case("templates of a viewer", TEMPLATES, who="viewer", headers={"Accept-Language": "de"}),
    Case("templates, a role without the permission", TEMPLATES, who="nobody", expect=403),
    Case("templates by name", TEMPLATES, before=more_templates, check=lambda body: body["total"] == 3),
    Case("no pack", PACK, check=lambda body: body["slug"] is None and body["menu_labels"] == {}),
    Case("a pack by its name", PACK + "?slug=nothing", expect=0, by="python"),
    Case("no pack, a role without the permission", PACK, who="nobody", expect=403),
]

BASE = {"DELETE " + TEMPLATES + "{template_id}": TEMPLATES + TEMPLATE}


def removal(name: str, id: str, expect: int, who: str = "admin", **how: Any) -> Case:
    return Case(name, TEMPLATES + id, method="DELETE", who=who, expect=expect, **how)


ONCE = {"DELETE oe_menu_studio_template": 1}
CASES += [
    removal("a template removed", TEMPLATE, 204, leaves=ONCE),
    removal("a template removed without the right", TEMPLATE, 403, "manager", leaves={}),
    removal("a template of another company", THEIRS, 404, leaves={}),
    removal("an unknown template", THEIRS[:-1] + "9", 404, leaves={}),
    removal("an unknown template, German", THEIRS[:-1] + "9", 404, headers={"Accept-Language": "de"}, leaves={}),
    removal("a template that is none", "first", 0, by="python"),
    removal("a template removed twice", TEMPLATE, 204, again=404, leaves=ONCE),
    removal("a template removed four times at once", TEMPLATE, 0, together=4, statuses=(204, 404)),
]
