"""Cases for the dispatch board: a column bound to a project is seen and changed by who may open the project."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

API = "/api/v1/dispatch"
ID = "d15a0000-0000-4000-8000-{:012}"
START = datetime(2026, 3, 2, 6, 0, tzinfo=UTC)

TABLES = [
    "oe_dispatch_placement",
    "oe_dispatch_view_pref",
    "oe_dispatch_scheduled_move",
    "oe_dispatch_crew",
    "oe_dispatch_location",
]


async def seed(world: World) -> None:
    columns = [
        ("Yard", None, True), ("Baustelle Süd", "shared", True), ("Mine", "mine", True), ("Foreign", "foreign", True),
        ("Company", "company", True), ("Closed", None, False), ("Archive", "archived", True),
        ("Own", "own", True),
    ]  # fmt: skip
    world.objects |= {"yard": ID.format(0), "closed": ID.format(5), "nowhere": ID.format(99), "crew": ID.format(80)}
    for at, (name, project, active) in enumerate(columns):
        if project:
            world.objects[f"location_id_{project}"] = ID.format(at)
            world.objects[f"move_id_{project}"] = ID.format(100 + at)
        await world.add(
            "oe_dispatch_location", id=ID.format(at), name=name, kind="project" if project else "yard",
            project_id=world.projects[project] if project else None, sort_order=at % 3, is_active=active,
        )  # fmt: skip
        for offset, status in ((at, "pending"), (at + 10, "applied")):
            await world.add(
                "oe_dispatch_scheduled_move", id=ID.format(100 + offset), card_kind="worker", card_ref=ID.format(50 + at),
                to_location_id=ID.format(at), effective_date=date(2026, 3, 2) + timedelta(days=offset % 4),
                status=status, notes="«früh»", applied_at=START if status == "applied" else None,
                created_at=START + timedelta(minutes=offset),
            )  # fmt: skip
    for name, members, active in (("Bravo", "[]", True), ("Alpha Ärzte", f'["{ID.format(50)}", "x"]', True),
                                  ("Gone", "[]", False)):  # fmt: skip
        await world.add(
            "oe_dispatch_crew", id=ID.format(80 if name == "Bravo" else 81 if name == "Gone" else 82), name=name, member_ids=members, is_active=active, min_size=2, trade="Beton",
            foreman_user_id=world.people["ann"], foreman_resource_id=ID.format(60),
        )  # fmt: skip
    await world.add(
        "oe_dispatch_view_pref", user_id=world.people["ann"], card_density="compact",
        settings='{"hidden": ["a"], "n": 1.5}',
    )  # fmt: skip
    await board(world)


async def board(world: World) -> None:
    """Cards of one day on every column, one card twice, and one of them already on the next day."""
    stands = {"shared": 1, "mine": 2, "foreign": 3, "company": 4, "archived": 6, "own": 7}
    cards = [(name, at, 200 + at, 6) for name, at in stands.items()]
    cards += [("yard", 0, 200, 6), ("twin", 0, 201, 6), ("closed", 5, 205, 6), ("next", 1, 201, 7)]
    for minutes, (name, at, card, day) in enumerate(cards):
        world.objects[f"placement_id_{name}"] = ID.format(300 + minutes)
        await world.add(
            "oe_dispatch_placement", id=ID.format(300 + minutes), day=date(2026, 4, day), card_kind="worker",
            card_ref=ID.format(card), location_id=ID.format(at), start_time=f"0{minutes % 9}:00", notes="«alt»",
            operator_ref=ID.format(60), source="manual", created_at=START + timedelta(minutes=minutes),
        )  # fmt: skip


EMPTY = [
    Case("no columns", f"{API}/locations", check=lambda body: body["total"] == 0),
    Case("no crews", f"{API}/crews", check=lambda body: body["total"] == 0),
    Case("no moves", f"{API}/moves", check=lambda body: body["total"] == 0),
    Case("no view setting", f"{API}/preferences", check=lambda body: body["card_density"] == "detailed"),
]

LISTS = [f"{API}/locations", f"{API}/moves", f"{API}/moves?status=applied"]

CASES = [
    # A member, someone who is in no project, the member of a company and an administrator.
    *[Case(f"{path} as {who}", path, who=who) for path in LISTS for who in ("ann", "stranger", "lead", "admin")],
    Case("columns, a stranger", f"{API}/locations", who="stranger", check=lambda body: body["total"] == 1),
    Case("columns, an administrator", f"{API}/locations", who="admin", check=lambda body: body["total"] == 7),
    Case("closed columns too", f"{API}/locations?include_inactive=true", who="admin"),
    Case("columns, a page", f"{API}/locations?offset=1&limit=2", who="admin"),
    Case("columns, too many", f"{API}/locations?limit=501", expect=422, by="python"),
    Case("moves, a page", f"{API}/moves?offset=1&limit=1", who="admin"),
    Case("moves, cancelled", f"{API}/moves?status=cancelled", check=lambda body: body["items"] == []),
    Case("moves, no such state", f"{API}/moves?status=x", expect=422, by="python"),
    Case("crews", f"{API}/crews", check=lambda body: body["total"] == 2),
    Case("crews, a page", f"{API}/crews?offset=1&limit=1"),
    Case("my view setting", f"{API}/preferences", check=lambda body: body["card_density"] == "compact"),
    Case("no view setting of mine", f"{API}/preferences", who="lead"),
]

LOCATIONS = f"{API}/locations"
CREWS = f"{API}/crews"
PLACEMENTS = f"{API}/placements"
MOVES = f"{API}/moves"
PREFERENCES = f"{API}/preferences"
LOCATION = LOCATIONS + "/{location_id}"
PLACEMENT = PLACEMENTS + "/{placement_id}"
CANCEL = MOVES + "/{move_id}/cancel"

RECORDS = {LOCATION: True, PLACEMENT: True, CANCEL: True}

PLACE = {"day": "2026-04-08", "location_id": "{yard}", "cards": [{"card_kind": "worker", "card_ref": "w-1"}]}
BOOKING = {
    "card_kind": "worker",
    "card_ref": ID.format(200),
    "to_location_id": "{yard}",
    "effective_date": "2099-01-05",
}
BODY = {
    "POST " + LOCATIONS: {"name": "Depot", "kind": "yard"},
    "PATCH " + LOCATION: {"name": "Umbenannt"},
    "POST " + CREWS: {"name": "Kolonne"},
    "PATCH " + CREWS + "/{crew_id}": {"trade": "Stahl"},
    "POST " + PLACEMENTS: PLACE,
    "POST " + PLACEMENTS + "/move": {
        "placement_ids": ["{placement_id_yard}"],
        "to_location_id": "{location_id_shared}",
    },
    "PATCH " + PLACEMENT: {"notes": "neu"},
    "POST " + PLACEMENTS + "/remove": {"placement_ids": ["{placement_id_yard}"]},
    "POST " + API + "/copy-day": {"from_day": "2026-04-06", "to_day": "2026-04-09"},
    "POST " + MOVES: BOOKING,
    "PUT " + PREFERENCES: {"card_density": "compact"},
}


def write(method: str, name: str, path: str, body: Any, expect: int, rows: dict[str, int], **how: Any) -> Case:
    """A write that leaves `rows`, and nothing when it is refused."""
    how.setdefault("leaves", rows if expect < 300 else {})
    return Case(name, path, method=method, expect=expect, body=body, **how)


def column(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    how.setdefault("who", "manager")
    return write("POST", f"new column: {name}", LOCATIONS, body, expect, {"INSERT oe_dispatch_location": 1}, **how)


def rename(
    name: str, body: Any, expect: int = 200, path: str = LOCATIONS + "/{location_id_shared}", **how: Any
) -> Case:
    how.setdefault("who", "manager")
    return write("PATCH", f"column: {name}", path, body, expect, {"UPDATE oe_dispatch_location": 1}, **how)


def gang(name: str, body: Any, expect: int = 201, **how: Any) -> Case:
    how.setdefault("who", "manager")
    return write("POST", f"new crew: {name}", CREWS, body, expect, {"INSERT oe_dispatch_crew": 1}, **how)


def regroup(name: str, body: Any, expect: int = 200, path: str = CREWS + "/{crew}", **how: Any) -> Case:
    how.setdefault("who", "manager")
    return write("PATCH", f"crew: {name}", path, body, expect, {"UPDATE oe_dispatch_crew": 1}, **how)


def place(name: str, expect: int = 201, rows: int = 1, **values: Any) -> Case:
    how = {key: values.pop(key) for key in ("who", "again", "together", "by", "statuses", "headers") if key in values}
    left = {"INSERT oe_dispatch_placement": rows} if rows else {}
    return write("POST", f"place: {name}", PLACEMENTS, {**PLACE, **values}, expect, left, **how)


def move(name: str, cards: list[str], to: str, rows: dict[str, int], expect: int = 200, **how: Any) -> Case:
    body = {"placement_ids": cards, "to_location_id": to}
    return write("POST", f"move: {name}", PLACEMENTS + "/move", body, expect, rows, **how)


def edit(
    name: str, body: Any, expect: int = 200, path: str = PLACEMENTS + "/{placement_id_shared}", **how: Any
) -> Case:
    return write("PATCH", f"card: {name}", path, body, expect, {"UPDATE oe_dispatch_placement": 1}, **how)


def remove(name: str, cards: list[str], gone: int, expect: int = 200, **how: Any) -> Case:
    left = {"DELETE oe_dispatch_placement": gone} if gone else {}
    body = {"placement_ids": cards}
    return write("POST", f"remove: {name}", PLACEMENTS + "/remove", body, expect, left, **how)


def copy(name: str, rows: dict[str, int], expect: int = 200, source: str = "2026-04-06", **values: Any) -> Case:
    how = {key: values.pop(key) for key in ("who", "again", "together", "by", "headers") if key in values}
    body = {"from_day": source, "to_day": "2026-04-07", **values}
    return write("POST", f"copy: {name}", API + "/copy-day", body, expect, rows, **how)


def book(name: str, expect: int = 201, **values: Any) -> Case:
    how = {key: values.pop(key) for key in ("who", "again", "together", "by", "headers") if key in values}
    rows = values.pop("leaves", {"INSERT oe_dispatch_scheduled_move": 1})
    return write("POST", f"book: {name}", MOVES, {**BOOKING, **values}, expect, rows, **how)


def cancel(name: str, expect: int = 200, path: str = MOVES + "/{move_id_shared}/cancel", **how: Any) -> Case:
    rows = {"UPDATE oe_dispatch_scheduled_move": 1}
    return write("POST", f"cancel: {name}", path, None, expect, rows, **how)


def settings(name: str, body: Any, rows: dict[str, int], expect: int = 200, **how: Any) -> Case:
    return write("PUT", f"view setting: {name}", PREFERENCES, body, expect, rows, **how)


CHANGED_PREF = {"UPDATE oe_dispatch_view_pref": 1}
NEW_PREF = {"INSERT oe_dispatch_view_pref": 1}

WRITES = [
    column("a yard", {"name": "  Lager Nord ", "kind": " yard ", "sort_order": 7, "colour": "red"}),
    column("a site", {"name": "Site", "project_id": "{shared}"}),
    column("a yard of a project", {"name": "Hof", "kind": "yard", "project_id": "{shared}"}),
    column("a site without a project", {"name": "Site"}, 422),
    column("a foreign project", {"name": "x", "project_id": "{foreign}"}, 404),
    column("a project that is none", {"name": "x", "project_id": "{nowhere}"}, 404),
    column("no name", {"kind": "yard"}, 422, by="python"),
    column("a kind that is none", {"name": "x", "kind": "office"}, 422, by="python"),
    column("twice", {"name": "Zwei", "kind": "shop"}, again=201, leaves={"INSERT oe_dispatch_location": 2}),
    rename("a new name", {"name": " Neu ", "sort_order": 9, "is_active": False}),
    rename("the same name", {"name": "Baustelle Süd"}, leaves={}),
    rename("nulls are skipped", {"name": None, "sort_order": None}, leaves={}),
    rename("of a foreign project", {"name": "x"}, 404, LOCATIONS + "/{location_id_foreign}"),
    rename("unknown", {"name": "x"}, 404, LOCATIONS + "/{nowhere}"),
    rename("four at once", {"sort_order": 4}, together=4),
    gang("plain", {"name": "Schalung"}),
    gang(
        "everything",
        {
            "name": " Ärger ",
            "foreman_resource_id": "{nowhere}",
            "foreman_user_id": "{nowhere}",
            "member_ids": ["{nowhere}", "{crew}"],
            "min_size": 3,
            "trade": " Holz ",
            "labor_crew_id": "{nowhere}",
        },
    ),
    gang("no name", {"name": "  "}, 422, by="python"),
    gang("twice", {"name": "Zwei"}, again=201, leaves={"INSERT oe_dispatch_crew": 2}),
    regroup("a new trade", {"trade": "Stahl", "min_size": 4, "is_active": False, "name": "B"}),
    regroup("new people", {"member_ids": ["{nowhere}"], "foreman_resource_id": None, "foreman_user_id": None}),
    regroup("nothing new", {"name": "Bravo", "member_ids": [], "min_size": 2, "trade": "Beton"}, leaves={}),
    regroup("unknown", {"name": "x"}, 404, CREWS + "/{nowhere}"),
    regroup("four at once", {"trade": "x"}, together=4),
    place("one card"),
    place(
        "several, one there and one twice",
        location_id="{yard}",
        day="2026-04-06",
        rows=2,
        start_time="06:30",
        notes=" früh ",
        operator_ref="op",
        cards=[
            {"card_kind": "worker", "card_ref": ID.format(200)},
            {"card_kind": "crew", "card_ref": " a "},
            {"card_kind": "crew", "card_ref": " a "},
            {"card_kind": "rental", "card_ref": "r"},
        ],
    ),
    place("a column of a project", location_id="{location_id_shared}"),
    place("a foreign column", 404, location_id="{location_id_foreign}"),
    place("a closed column", 404, location_id="{closed}"),
    place("an unknown column", 404, location_id="{nowhere}"),
    place("a time that is none", 422, start_time="24:00", by="python"),
    place("a card of no kind", 422, cards=[{"card_kind": "x", "card_ref": "a"}], by="python"),
    place("twice", again=201),
    move("to a project", ["{placement_id_yard}"], "{location_id_shared}", {"UPDATE oe_dispatch_placement": 1}),
    move("onto the same card", ["{placement_id_twin}"], "{location_id_shared}", {"DELETE oe_dispatch_placement": 1}),
    move("to where it stands", ["{placement_id_yard}"], "{yard}", {}),
    move("an unknown card", ["{nowhere}"], "{yard}", {}),
    move("a foreign card", ["{placement_id_foreign}"], "{yard}", {}, 404),
    move("to a foreign column", ["{placement_id_yard}"], "{location_id_foreign}", {}, 404),
    move("to a closed column", ["{placement_id_yard}"], "{closed}", {}, 404),
    move(
        "four at once", ["{placement_id_yard}"], "{location_id_shared}", {"UPDATE oe_dispatch_placement": 1}, together=4
    ),
    edit("new notes", {"notes": " neu ", "start_time": "09:45", "operator_ref": "o"}),
    edit("the operator leaves", {"operator_ref": None}),
    edit("nulls keep", {"notes": None, "start_time": None}, leaves={}),
    edit("a foreign one", {"notes": "x"}, 404, PLACEMENTS + "/{placement_id_foreign}"),
    edit("unknown", {"notes": "x"}, 404, PLACEMENTS + "/{nowhere}"),
    edit("four at once", {"notes": "x"}, together=4),
    remove("two", ["{placement_id_yard}", "{placement_id_shared}", "{nowhere}"], 2),
    remove("none that is", ["{nowhere}"], 0),
    remove("with a foreign one", ["{placement_id_yard}", "{placement_id_foreign}"], 0, 404),
    remove("twice", ["{placement_id_yard}"], 1, again=200),
    copy("a day", {"INSERT oe_dispatch_placement": 3}),
    copy("a day over", {"INSERT oe_dispatch_placement": 4, "DELETE oe_dispatch_placement": 1}, replace=True),
    copy("an empty day", {}, source="2026-04-01"),
    copy("onto itself", {}, 422, source="2026-04-07"),
    copy("by an administrator", {"INSERT oe_dispatch_placement": 7}, who="admin"),
    copy("a day that is none", {}, 422, source="2026-02-30", by="python"),
    copy("twice", {"INSERT oe_dispatch_placement": 3}, again=200),
    book("to the yard"),
    book("today is the past for yesterday", 422, effective_date="2000-01-01"),
    book("a column of a project", to_location_id="{location_id_shared}", start_time="05:00", notes=" x "),
    book("a foreign column", 404, to_location_id="{location_id_foreign}"),
    book("a closed column", 404, to_location_id="{closed}"),
    book("off a foreign column", 404, card_ref=ID.format(203), effective_date="2026-04-06"),
    book("twice", again=201, leaves={"INSERT oe_dispatch_scheduled_move": 2}),
    cancel("a booking"),
    cancel("an applied one", 409, MOVES + "/" + ID.format(111) + "/cancel"),
    cancel("of a foreign column", 404, MOVES + "/{move_id_foreign}/cancel"),
    cancel("unknown", 404, MOVES + "/{nowhere}/cancel"),
    cancel("twice", again=409),
    cancel("four at once", together=4, statuses=(200, 409)),
    settings("changed", {"card_density": "detailed", "settings": {"hidden": ["b"]}}, CHANGED_PREF),
    settings("the same", {"card_density": "compact", "settings": {"n": 1.5, "hidden": ["a"]}}, {}),
    settings("emptied", {}, CHANGED_PREF),
    settings("the first of someone", {"settings": {"ü": None, "x": [1, 2.5]}}, NEW_PREF, who="lead"),
    settings("no such density", {"card_density": "wide"}, {}, 422, by="python"),
    settings("twice", {"card_density": "detailed"}, CHANGED_PREF, again=200),
]

CASES += WRITES


async def things(world: World) -> None:
    """Workers, machines and a rental for the card lists. Added once, before the first of those cases."""
    if await world.db.fetchval("SELECT count(*) FROM oe_resources_resource WHERE code LIKE 'CARD-%'"):
        return
    for i, status in enumerate(("active", "inactive", "retired")):
        await world.fill(
            "oe_resources_resource", code=f"CARD-{i}", name=f"Maurer {i} Ü", resource_type="person", status=status
        )
    for i, status in enumerate(("available", "under_maintenance", "decommissioned")):
        machine = await world.fill(
            "oe_equipment_equipment", code=f"CARD-{i}", name=f"Kran {i}", type_code="crane", status=status
        )
        await world.fill(
            "oe_equipment_rental", equipment_id=machine, project_id=world.projects["mine"], status="active",
            start_date="2026-01-05", end_date=None if i else "2026-02-01",
        )  # fmt: skip


def cards(name: str, query: str = "", expect: int = 200, by: str = "rust") -> Case:
    return Case(name, f"{API}/cards{query}", before=things, expect=expect, by=by)


CASES += [
    cards("worker cards"),
    cards("worker cards by code", "?kind=worker&q=%20card-2%20"),
    cards("equipment cards", "?kind=equipment"),
    cards("equipment cards, a page", "?kind=equipment&limit=1&offset=1"),
    cards("rental cards", "?kind=rental&q=kran"),
    cards("crew cards", "?kind=crew"),
    cards("no such card", "?kind=crew&q=zzz"),
    cards("an unknown kind of card", "?kind=van", 422, "python"),
    cards("too many cards", "?limit=201", 422, "python"),
]
