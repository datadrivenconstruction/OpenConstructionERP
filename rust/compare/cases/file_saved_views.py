"""Cases for the saved filters of the file screen."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from kit import (
    Case,
    Reader,
    World,
    as_sent,
)

API = "/api/v1/file-saved-views/"
SHARED = f"{API}?project_id={{shared}}"

TABLES = ["oe_file_saved_view"]


async def seed(world: World) -> None:
    rows = [("Pläne", "ann", "shared", False, True, 1), ("Global", "ann", None, False, False, 0),
            ("Team", "lead", "shared", True, False, 0), ("Privat", "lead", "shared", False, False, 0),
            ("Zweite", "ann", "company", False, False, 0), ("Dritte", "ann", "company", False, False, 0),
            ("Fremd", "ben", "foreign", True, False, 0)]  # fmt: skip
    for at, (name, owner, project, shared, pinned, order) in enumerate(rows):
        world.objects[f"saved_view_{at}"] = await world.add(
            "oe_file_saved_view", user_id=world.people[owner],
            project_id=world.projects[project] if project else None, name=name, icon="star" if at == 0 else None,
            filter_json='{"kind": "pdf", "tags": ["a"]}' if at == 0 else "{}", sort_order=order, is_pinned=pinned,
            is_shared=shared, last_used_at=datetime(2026, 3, 1, tzinfo=UTC) if at == 2 else None, use_count=at,
            created_at=datetime(2026, 2, 1, tzinfo=UTC) + timedelta(hours=at),
        )  # fmt: skip


EMPTY = [Case("no views", API, check=lambda body: body["total"] == 0)]

CASES = [
    Case("of no project", API, check=lambda body: body["total"] == 1),
    Case("of a project", SHARED, check=lambda body: body["total"] == 3 and body["items"][0]["is_pinned"]),
    Case("of another user", SHARED, who="ben", check=lambda body: body["total"] == 1),
    Case("someone else's project", f"{API}?project_id={{foreign}}", expect=404),
    Case("without a sign-in", SHARED, who=None, expect=401),
]

# Writes. Only the author changes a view.

PLANS, WORLDWIDE, TEAM, PRIVATE, SECOND, _, FOREIGN = (f"{API}{{saved_view_{at}}}/" for at in range(7))
VIEW = API + "{view_id}/"
TABLE = "oe_file_saved_view"
GERMAN = {"Accept-Language": "de"}
BODY = {f"POST {API}": {"name": "Neu", "project_id": "{shared}"}, f"PATCH {VIEW}": {"sort_order": 5}}
ON_ONE = (("PATCH", ""), ("DELETE", ""), ("POST", "use/"), ("POST", "duplicate/"))
BASE = {f"{method} {VIEW}{tail}": PLANS + tail for method, tail in ON_ONE}
READERS = dict.fromkeys(BASE, Reader(("ann",), refused=404, admin=False, by="rust"))
NEW = BODY[f"POST {API}"]
FILTER = {
    "zoom": {"b": 1.5, "a": None},
    "q": "Grundriß",
    "tag_ids": ["b", "a"],
    "kind": "pdf",
    "date_range": {"from": "2026-01-01"},
    "custom_keys": {"x": [1, True]},
}


def write(method: str, name: str, path: str, body: Any = None, expect: int = 0, **how: Any) -> Case:
    """A write that leaves one change, or a refusal that leaves nothing."""
    copy = path == API or path.endswith("/duplicate/")
    kind, good = {"PATCH": ("UPDATE", 200), "DELETE": ("DELETE", 204)}.get(
        method, ("INSERT", 201) if copy else ("UPDATE", 200)
    )
    leaves = {f"{kind} {TABLE}": how.pop("times", 1)} if expect in (0, good) else {}
    title = f"{method} {'a copy' if copy and path != API else 'a view'}, {name}"
    return Case(title, path, method=method, body=body, expect=expect or good, **{"leaves": leaves, **how})


def bad(method: str, path: str, good: dict[str, Any], **wrong: Any) -> list[Case]:
    """One request per value that Python does not take."""
    return [
        write(method, f"bad {name}", path, {**good, name: value}, 422, by="python") for name, value in wrong.items()
    ]


def called(name: str) -> Any:
    return lambda body: body["name"] == name and body["is_own"] and not body["is_shared"]


CASES += [
    write("POST", "defaults", API, NEW, check=lambda body: body["filter_json"]["tag_ids"] == []),
    write(
        "POST",
        "every field",
        API,
        {
            **NEW,
            "name": " Süd ",
            "icon": "star",
            "filter_json": FILTER,
            "is_pinned": True,
            "is_shared": True,
            "sort_order": -3,
        },
        check=lambda body: body["name"] == " Süd " and list(body["filter_json"])[-1] == "zoom",
    ),
    write("POST", "of no project", API, {"name": "Neu", "project_id": None, "icon": None}),
    write("POST", "of no project, twice", API, {"name": "Neu"}, again=201, times=2),
    write("POST", "twice", API, NEW, again=409),
    write("POST", "at once", API, NEW, together=3, statuses=(201, 409)),
    write("POST", "a name that is taken", API, {**NEW, "name": "Pläne"}, 409, by="python"),
    write("POST", "a name that is taken, German", API, {**NEW, "name": "Pläne"}, 409, by="python", headers=GERMAN),
    write("POST", "foreign project", API, {**NEW, "project_id": "{foreign}"}, 404, who="stranger"),
    write("POST", "unknown project", API, {**NEW, "project_id": "{unknown}"}, 404),
    write("POST", "by a viewer", API, NEW, 403, who="viewer"),
    *bad(
        "POST",
        API,
        NEW,
        name="",
        project_id="x",
        icon="x" * 33,
        filter_json=None,
        is_pinned=None,
        is_shared="maybe",
        sort_order=1.5,
    ),
    *(
        write("POST", f"bad filter, {name}", API, {**NEW, "filter_json": {name: value}}, 422, by="python")
        for name, value in (("kind", "x" * 65), ("tag_ids", None), ("tag_ids", [1]), ("custom_keys", []))
    ),
    write("PATCH", "one field", PLANS, {"sort_order": 5}),
    write(
        "PATCH",
        "every field",
        PLANS,
        {"name": "Süd", "icon": None, "filter_json": FILTER, "is_pinned": False, "is_shared": True, "sort_order": 9},
        check=lambda body: body["icon"] is None and body["filter_json"]["kind"] == "pdf",
    ),
    write("PATCH", "nothing sent", PLANS, {}, leaves={}),
    write("PATCH", "the same values", PLANS, {"name": "Pläne", "is_pinned": True, "sort_order": 1}, leaves={}),
    write("PATCH", "twice", PLANS, {"filter_json": FILTER}, again=200),
    write("PATCH", "at once", PLANS, {"is_pinned": False}, together=3),
    write("PATCH", "a name that is taken", SECOND, {"name": "Dritte"}, 409, by="python"),
    write("PATCH", "shared by somebody else", TEAM, {"name": "x"}, 404),
    write("PATCH", "of somebody else", PRIVATE, {"name": "x"}, 404, who="admin"),
    write("PATCH", "unknown", API + "{nothing}/", {"name": "x"}, 404),
    write("PATCH", "unknown, German", API + "{nothing}/", {"name": "x"}, 404, headers=GERMAN),
    write("PATCH", "by a viewer", PLANS, {"name": "x"}, 403, who="viewer"),
    *bad("PATCH", PLANS, {}, name="", icon=1, filter_json=[], is_shared="maybe", sort_order="x"),
    write("DELETE", "twice", PLANS, again=404),
    write("DELETE", "at once", PLANS, together=3, statuses=(204, 404)),
    write("DELETE", "shared by somebody else", TEAM, None, 404),
    write("DELETE", "unknown, German", API + "{nothing}/", None, 404, headers=GERMAN),
    write("DELETE", "by a viewer", PLANS, None, 403, who="viewer"),
    # Python loses a count when several are at it at once, so that is not compared.
    write("POST", "applied twice", PLANS + "use/", again=200, times=2),
    write("POST", "a shared one is applied", TEAM + "use/", check=lambda body: body["use_count"] == 3),
    write("POST", "a shared one is applied by a viewer", TEAM + "use/", who="viewer"),
    write("POST", "a shared one is applied by a stranger", TEAM + "use/", None, 404, who="stranger"),
    write("POST", "a private one is applied", PRIVATE + "use/", None, 404),
    write("POST", "one of a foreign project is applied", FOREIGN + "use/", None, 404, who="stranger"),
    write("POST", "an unknown one is applied, German", API + "{nothing}/use/", None, 404, headers=GERMAN),
    write("POST", "twice", PLANS + "duplicate/", again=201, times=2, check=called("Pläne (copy)")),
    write("POST", "of no project", WORLDWIDE + "duplicate/", check=called("Global (copy)")),
    write("POST", "of a shared one", TEAM + "duplicate/", check=called("Team (copy)")),
    write("POST", "of a private one", PRIVATE + "duplicate/", None, 404),
    write("POST", "by a stranger", TEAM + "duplicate/", None, 404, who="stranger"),
    write("POST", "by a viewer", TEAM + "duplicate/", None, 403, who="viewer"),
    write("POST", "of an unknown one, German", API + "{nothing}/duplicate/", None, 404, headers=GERMAN),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "POST a view, defaults", "filter"),
]
