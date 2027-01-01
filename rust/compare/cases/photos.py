"""Photos: albums and what is in them, turning down a suggestion and pinning a photo to a sheet."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

from app.core.storage import module_uploads_dir

ALBUM, ITEM = "oe_photos_album", "oe_photos_album_item"
SUGGESTION, PIN = "oe_photos_ai_suggestion", "oe_plan_pin"
PHOTO, DOCUMENT = "oe_documents_photo", "oe_documents_document"
LINK, COMPARE = "oe_photos_link", "oe_photos_compare"
TABLES = [ITEM, ALBUM, SUGGESTION, PIN, LINK, COMPARE]
API = "/api/v1/photos"
APART = "f0700000-0000-4000-8000-000000000001"
AT = datetime(2026, 3, 2, 7, 0, 0, 340000, tzinfo=UTC)
ROOT = "/api/v1/photos/albums/"
ID = "f0700000-0000-4000-8000-0000000000{:02}"
MINE, THEIRS, FIRST, SECOND, UNKNOWN = (ID.format(i) for i in (1, 2, 10, 11, 99))
PUNCH, PUNCH_TOO = ID.format(30), ID.format(31)
#: The projects of the general cases beside the one of this file: each has two photos and a walk of its own.
ELSEWHERE = ("own", "company", "foreign", "archived")


async def seed(world: World) -> None:
    named(world)
    for photo in (FIRST, SECOND):
        await world.fill(
            "oe_documents_photo", id=photo, project_id=world.projects["mine"], filename="a.jpg",
            file_path="x/a.jpg", category="site", tags="[]", metadata="{}",
        )  # fmt: skip
    for id, project, cover in ((MINE, "mine", FIRST), (THEIRS, "foreign", None)):
        await world.add(
            ALBUM, id=id, project_id=world.projects[project], name="Fassade", sort_order=0, cover_photo_id=cover
        )
    for position, photo in enumerate((FIRST, SECOND)):
        await world.db.execute(
            f"INSERT INTO {ITEM} (album_id, photo_id, position) VALUES ($1, $2, $3)", MINE, photo, position
        )


ALBUM_PATH = ROOT + "{album_id}/"
REMOVE = ALBUM_PATH + "items/remove/"
NEW = {"project_id": "{project_id}", "name": "Dach"}
BASE = {"DELETE " + ALBUM_PATH: f"{ROOT}{MINE}/", "POST " + REMOVE: f"{ROOT}{MINE}/items/remove/"}
BODY = {"POST " + ROOT: NEW, "POST " + REMOVE: {"photo_ids": [SECOND]}}


def create(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {ALBUM}": 1} if expect == 201 else {})
    return Case(name, ROOT, method="POST", body={**NEW, "project_id": "{mine}", **body}, expect=expect, **how)


def delete(name: str, id: str = MINE, expect: int = 204, **how: Any) -> Case:
    if expect != 204:
        how.setdefault("leaves", {})
    return Case(name, f"{ROOT}{id}/", method="DELETE", expect=expect, **how)


def remove(name: str, ids: list[str], id: str = MINE, expect: int = 200, **how: Any) -> Case:
    if expect != 200:
        how.setdefault("leaves", {})
    path = f"{ROOT}{id}/items/remove/"
    return Case(name, path, method="POST", body={"photo_ids": ids}, expect=expect, **how)


EMPTY: list[Case] = []
CASES = [
    create("an album", {"name": "  Dach ", "description": "Ü", "sort_order": -3}),
    create("an album with defaults", {}),
    create("a name that is taken", {"name": "Fassade "}, 409, by="python"),
    create("a name of spaces", {"name": "  "}, 422, by="python"),
    create("an album in a foreign project", {"project_id": "{foreign}"}, 404),
    create("created twice", {}, again=409),
    create("created at once", {}, 0, together=4, statuses=(201, 409), leaves={f"INSERT {ALBUM}": 1}),
    delete("an album deleted"),
    delete("a foreign album deleted", THEIRS, 404),
    delete("an unknown album", UNKNOWN, 404, by="python"),
    delete("deleted twice", again=404),
    delete(
        "deleted at once",
        expect=0,
        together=4,
        statuses=(204, 404),
        leaves={f"DELETE {ALBUM}": 1, f"DELETE {ITEM}": 2},
    ),
    remove("the cover taken out", [FIRST], check=lambda body: body == {"removed": 1, "photo_count": 1}),
    remove("all taken out", [FIRST, SECOND, UNKNOWN], check=lambda body: body["photo_count"] == 0),
    remove("a photo that is not in it", [UNKNOWN], leaves={}),
    remove("an empty list", [], expect=422, by="python"),
    remove("out of a foreign album", [FIRST], THEIRS, 404),
    remove("out of no album", [FIRST], UNKNOWN, 404, by="python"),
    remove("taken out twice", [SECOND], again=200),
    remove("taken out at once", [SECOND], together=4, statuses=(200,)),
]


def held(world: World, name: str) -> dict[str, str]:
    return {"id": world.objects[name]} if name in ("photo_id", "suggestion_id", "compare_id") else {}


def named(world: World) -> None:
    """The ids the cases name: fixed here, the rows themselves come with `arrive`."""
    world.objects["photo_id"] = ID.format(20)
    world.objects["album_id"] = ID.format(21)
    world.objects["filled"] = ID.format(22)
    world.objects["suggestion_id"] = ID.format(23)
    world.objects["compare_id"] = ID.format(24)
    world.objects["walk_id"] = ID.format(40)


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    for name, project in (
        ("photo_id", APART),
        ("second", APART),
        ("third", APART),
        ("far_photo", world.projects["foreign"]),
    ):
        world.objects[name] = await world.fill(
            PHOTO, **held(world, name), project_id=project, filename=f"{name}.jpg", file_path=name, tags='["B\\u00fcro"]', metadata="{}",
            created_at=AT,
        )  # fmt: skip
    await world.db.execute(
        f"UPDATE {PHOTO} SET gps_lat = 52.52000665, gps_lon = 13.404954, taken_at = $2 WHERE id = $1",
        world.objects["photo_id"],
        AT,
    )
    for name in ("second", "third"):
        world.objects[f"{name}_shared"] = world.objects[name]
        for project in ELSEWHERE:
            world.objects[f"{name}_{project}"] = await world.fill(
                PHOTO, project_id=world.projects[project], filename=f"{name}.jpg", file_path=name, tags="[]",
                metadata="{}", created_at=AT,
            )  # fmt: skip
    for name, project in (("sheet", APART), ("far_sheet", world.projects["foreign"])):
        world.objects[name] = await world.fill(DOCUMENT, project_id=project, name=name, file_path=name)
    world.objects["album_id"] = await world.fill(
        ALBUM, id=world.objects["album_id"], project_id=APART, name="Empty «Ü»", created_at=AT
    )
    world.objects["filled"] = await world.fill(
        ALBUM,
        id=world.objects["filled"],
        project_id=APART,
        name="Filled",
        cover_photo_id=world.objects["photo_id"],
        created_at=AT,
    )
    await world.db.execute(
        f"INSERT INTO {ITEM} (album_id, photo_id, position) VALUES ($1, $2, 0)",
        world.objects["filled"],
        world.objects["photo_id"],
    )
    for name, kind, status, photo in (
        ("suggestion_id", "tags", "pending", "photo_id"),
        ("decided", "caption", "accepted", "photo_id"),
        ("other_kind", "embedding", "pending", "photo_id"),
        ("far_suggestion", "tags", "pending", "far_photo"),
    ):
        world.objects[name] = await world.fill(
            SUGGESTION,
            **held(world, name),
            photo_id=world.objects[photo],
            kind=kind,
            status=status,
            payload='{"tags": ["B\\u00fcro"]}',
            confidence=0.75,
            created_at=AT,
        )

    for item in (PUNCH, PUNCH_TOO):
        await world.fill("oe_punchlist_item", id=item, project_id=APART, title="p")
    world.objects["link"] = await world.fill(
        LINK, photo_id=world.objects["photo_id"], target_kind="punch_item", target_id=PUNCH, created_at=AT
    )
    await world.fill(
        PIN, project_id=APART, document_id=world.objects["sheet"], page=1, x=0.5, y=0.0,
        photo_ref=f"photo:{world.objects['photo_id']}",
    )  # fmt: skip
    for name, project, photo in (("compare_id", APART, "second"), ("far_compare", "foreign", "far_photo")):
        world.objects[name] = await world.fill(
            COMPARE,
            **held(world, name),
            project_id=world.projects.get(project, project),
            before_photo_id=world.objects[photo],
            after_photo_id=world.objects["third" if project == APART else photo],
            title="Vorher «Ü»",
            created_at=AT,
        )
    await walked(world)
    # The cases every route gets ask for these files as well.
    await pictures(world)


async def leave(world: World) -> None:
    photos = [world.objects[name] for name in ("photo_id", "second", "third", "far_photo")]
    photos += [world.objects[f"{name}_{project}"] for name in ("second", "third") for project in ELSEWHERE]
    await world.db.execute(f"DELETE FROM {PIN} WHERE project_id = $1", APART)
    await world.db.execute(f"DELETE FROM {PHOTO} WHERE id = ANY($1)", photos)
    await world.db.execute(f"DELETE FROM {DOCUMENT} WHERE id = $1", world.objects["far_sheet"])
    await world.db.execute(f"DELETE FROM {WALK} WHERE route_key = $1", ROUTE)
    await world.clear_apart(APART, ALBUM, DOCUMENT, "oe_punchlist_item", "oe_photos_site_walk")


def post(name: str, path: str, body: Any = None, expect: int = 200, **how: Any) -> Case:
    return Case(name, path, method="POST", body=body, expect=expect, **how)


REJECT = API + "/ai/{suggestion_id}/reject/"
ITEMS = API + "/albums/{album_id}/items/"
FILLED = API + "/albums/{filled}/items/"
PINS = API + "/{photo_id}/pins/"
THREE = {"photo_ids": ["{photo_id}", "{second}", "{second}", "{third}"]}
SPOT = {"document_id": "{sheet}", "page": 2, "x": 0.25, "y": 1, "note": " Riss «Ü» "}

BODY |= {"POST " + ITEMS: {"photo_ids": ["{photo_id}"]}, "POST " + PINS: SPOT}
ADDED = {f"INSERT {ITEM}": 3, f"UPDATE {ALBUM}": 1}
CASES += [
    post("turn a suggestion down", REJECT, leaves={f"UPDATE {SUGGESTION}": 1}),
    post("turn a decided one down", API + "/ai/{decided}/reject/", expect=409, leaves={}, by="python"),
    post(
        "turn a suggestion of another kind down", API + "/ai/{other_kind}/reject/", expect=404, leaves={}, by="python"
    ),
    post("turn no suggestion down", f"{API}/ai/{UNKNOWN}/reject/", expect=404, leaves={}, by="python"),
    post("turn a foreign one down", API + "/ai/{far_suggestion}/reject/", expect=404, who="stranger", leaves={}),
    post("turn down, a viewer", REJECT, expect=403, who="viewer", leaves={}),
    post(
        "turn down, German", API + "/ai/{decided}/reject/", expect=409, headers={"Accept-Language": "de"}, by="python"
    ),
    post("fill an empty album", ITEMS, THREE, leaves=ADDED),
    post("fill a filled album", FILLED, THREE, leaves={f"INSERT {ITEM}": 2}),
    post("put in what is there", FILLED, {"photo_ids": ["{photo_id}"]}, leaves={}),
    post("put in a foreign photo", ITEMS, {"photo_ids": ["{far_photo}"]}, 404, leaves={}, by="python"),
    post("put in no photo", ITEMS, {"photo_ids": []}, 422, by="python"),
    post("fill no album", f"{API}/albums/{UNKNOWN}/items/", THREE, 404, leaves={}, by="python"),
    post("fill, a viewer", ITEMS, THREE, 403, who="viewer", leaves={}),
    post("fill, an outsider", ITEMS, THREE, 404, who="stranger", leaves={}),
    post("pin a photo", PINS, SPOT, 201, leaves={f"INSERT {PIN}": 1}),
    post("pin without page and note", PINS, {"document_id": "{sheet}", "x": 0, "y": 0.5}, 201),
    post("pin to a foreign sheet", PINS, {**SPOT, "document_id": "{far_sheet}"}, 404, leaves={}, by="python"),
    post("pin to no sheet", PINS, {**SPOT, "document_id": "x"}, 404, by="python", leaves={}),
    post("pin beside the sheet", PINS, {**SPOT, "x": 1.5}, 422, by="python"),
    post("pin no photo", f"{API}/{UNKNOWN}/pins/", SPOT, 404, leaves={}, by="python"),
    post("pin, a viewer", PINS, SPOT, 403, who="viewer", leaves={}),
]

ALBUMS = API + "/albums/?project_id=" + APART
BY_TARGET = API + "/by-target/?project_id=" + APART + "&kind=punch_item&id=" + PUNCH
COMPARES = API + "/compare/?project_id=" + APART
ONE = API + "/{photo_id}/"
LINKS = API + "/{photo_id}/links/"
SUGGESTED = API + "/{photo_id}/ai/"
PINNED = API + "/{photo_id}/pins/"
ALBUM_ONE = API + "/albums/{album_id}/"
UNLINK = API + "/{photo_id}/links/?target_kind=punch_item&target_id=" + PUNCH
PAIR = {"project_id": APART, "before_photo_id": "{second}", "after_photo_id": "{third}", "title": " Alt «Ü» "}

BASE |= {"GET " + ONE: ONE, "DELETE " + LINKS: UNLINK}
QUERY = {"GET " + API + "/by-target/": "&kind=punch_item&id=" + PUNCH}
BODY |= {"PATCH " + ALBUM_ONE: {"name": "Neu"}, "POST " + API + "/compare/": {**PAIR, "project_id": "{project_id}"}}
CASES += [
    Case("albums", ALBUMS),
    Case("albums, one a page", ALBUMS + "&limit=1&offset=1"),
    Case("albums, a foreign project", API + "/albums/?project_id={foreign}", expect=404, who="stranger"),
    Case("albums, too many", ALBUMS + "&limit=501", expect=422, by="python"),
    Case("photos of a target", BY_TARGET),
    Case("photos of no target", BY_TARGET.replace(PUNCH, PUNCH_TOO)),
    Case("photos of a target of no kind", BY_TARGET.replace("punch_item", ""), by="python"),
    Case("a photo", ONE),
    Case("a foreign photo", API + "/{far_photo}/", expect=404, who="stranger"),
    Case("no photo", f"{API}/{UNKNOWN}/", expect=404, by="python"),
    Case("comparisons", COMPARES),
    Case("a comparison", API + "/compare/{compare_id}/"),
    Case("a foreign comparison", API + "/compare/{far_compare}/", expect=404, who="stranger"),
    Case("no comparison", f"{API}/compare/{UNKNOWN}/", expect=404, by="python"),
    Case("suggestions of a photo", SUGGESTED),
    Case("suggestions, the second page", SUGGESTED + "?limit=1&offset=1"),
    Case("pins of a photo", PINNED),
    Case("rename an album", ALBUM_ONE, method="PATCH", body={"name": " Neu «Ü» "}, leaves={f"UPDATE {ALBUM}": 1}),
    Case("an album of the same name", ALBUM_ONE, method="PATCH", body={"name": "Filled"}, expect=409, by="python"),
    Case("an album kept as it is", ALBUM_ONE, method="PATCH", body={}, leaves={}),
    Case("a cover", ALBUM_ONE, method="PATCH", body={"cover_photo_id": "{photo_id}"}, leaves={f"UPDATE {ALBUM}": 1}),
    Case(
        "a foreign cover",
        ALBUM_ONE,
        method="PATCH",
        body={"cover_photo_id": "{far_photo}"},
        expect=404,
        leaves={},
        by="python",
    ),  # fmt: skip
    Case("too long a name", ALBUM_ONE, method="PATCH", body={"name": "x" * 201}, expect=422, leaves={}, by="python"),
    post("compare two", API + "/compare/", PAIR, 201, leaves={f"INSERT {COMPARE}": 1}),
    post("compare one with itself", API + "/compare/", {**PAIR, "after_photo_id": "{second}"}, 422, by="python"),
    post("compare a foreign photo", API + "/compare/", {**PAIR, "after_photo_id": "{far_photo}"}, 404, by="python"),
    Case("unlink", UNLINK, method="DELETE", expect=204, leaves={f"DELETE {LINK}": 1}),
    Case("unlink twice", UNLINK, method="DELETE", expect=204, again=404),
    Case("unlink nothing", UNLINK.replace(PUNCH, PUNCH_TOO), method="DELETE", expect=404, leaves={}, by="python"),
    Case("unlink, a viewer", UNLINK, method="DELETE", expect=403, who="viewer", leaves={}),
]

GALLERY = API + "/?project_id=" + APART
TIMELINE = API + "/timeline/?project_id=" + APART
MAP = API + "/map/?project_id=" + APART

CASES += [
    Case("the gallery", GALLERY),
    Case("the gallery, one a page", GALLERY + "&limit=1"),
    Case("the gallery, by name", GALLERY + "&q=SECOND"),
    Case("the gallery, by tag", GALLERY + "&tag=zz"),
    Case("the gallery, by target", GALLERY + "&target_kind=punch_item&target_id=" + PUNCH),
    Case("the gallery, by album", GALLERY + "&album=" + ID.format(22)),
    Case("the gallery, without a position", GALLERY + "&has_gps=false&include_archived=true"),
    Case("the gallery, between moments", GALLERY + "&from=2026-03-01T00:00:00Z&to=2026-03-03T00:00:00Z"),
    Case(
        "the gallery, past a cursor",
        GALLERY
        + "&cursor=eyJ0IjoiMjAyNi0wMy0wMlQwNzowMDowMC4zNDAwMDArMDA6MDAiLCJpIjoiZjA3MDAwMDAtMDAwMC00MDAwLTgwMDAtMDAwMDAwMDAwMDk5In0",
    ),
    Case("the gallery, a broken cursor", GALLERY + "&cursor=!!", by="python"),
    Case("the gallery, another source", GALLERY + "&source=nowhere", expect=422, by="python"),
    Case("the gallery, a foreign project", API + "/?project_id={foreign}", expect=404, who="stranger"),
    Case("the timeline", TIMELINE),
    Case("the timeline, past the end", TIMELINE + "&offset=9"),
    Case("the map", MAP),
    Case("the map of one source", MAP + "&source=punchlist"),
]

ALBUMS_OF = API + "/{photo_id}/albums/"
EDITED = {
    "caption": "Riss «Ü»",
    "category": "defect",
    "tags": [" B\u00fcro ", "b", "b", ""],
    "taken_at": "2026-03-03T08:00:00Z",
    "gps_lat": 48.5,
    "gps_lon": 9,
    "zone": "Nord",
    "is_panorama": True,
}
SEEN = {f"UPDATE {PHOTO}": 1}
#: One event, on its way to the webhook of the comparison.
HEARD = {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}

BODY |= {
    "PATCH " + ONE: {"caption": "Neu"},
    "PUT " + ALBUMS_OF: {"album_ids": ["{album_id}"]},
    "POST " + LINKS: {"target_kind": "punch_item", "target_id": PUNCH_TOO},
}


def patch(name: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    if expect != 200:
        how.setdefault("leaves", {})
    return Case(name, ONE, method="PATCH", body=body, expect=expect, **how)


def put_albums(name: str, ids: list[str], expect: int = 200, **how: Any) -> Case:
    return Case(name, ALBUMS_OF, method="PUT", body={"album_ids": ids}, expect=expect, **how)


CASES += [
    patch("change a photo", EDITED),
    patch("change nothing", {}),
    patch("clear a caption", {"caption": None}),
    patch("a panorama taken back", {"is_panorama": False}),
    patch("half a position", {"gps_lat": 48.5}, 422, by="python"),
    patch("an unknown category", {"category": "x"}, 422, by="python"),
    patch("a moment with a fraction", {"taken_at": "2026-03-03T08:00:00.5Z"}, by="python"),
    Case(
        "change a foreign photo",
        API + "/{far_photo}/",
        method="PATCH",
        body={"zone": "a"},
        expect=404,
        who="stranger",
        leaves={},
    ),  # fmt: skip
    put_albums("into another album", ["{album_id}"]),
    put_albums("out of all albums", []),
    put_albums("kept in its album", ["{filled}"]),
    put_albums("into no album", [UNKNOWN], 404, leaves={}, by="python"),
    put_albums("into two albums", ["{album_id}", "{filled}"], by="python"),
    post("a link that is there", LINKS, {"target_kind": "punch_item", "target_id": PUNCH}, 201, leaves={}),
    post("a new link", LINKS, {"target_kind": "punch_item", "target_id": PUNCH_TOO}, 201, leaves={f"INSERT {LINK}": 1, **HEARD}),
    post("link to nothing", LINKS, {"target_kind": "punch_item", "target_id": "t9"}, 404, leaves={}, by="python"),
    post("link of an unknown kind", LINKS, {"target_kind": "x", "target_id": "t1"}, 422, leaves={}, by="python"),
]

WALK, POINT = "oe_photos_site_walk", "oe_photos_site_walk_point"
TABLES += [POINT, WALK]
ROUTE, FIRST_POINT, SECOND_POINT, FAR_WALK = "abcdef0123456789", ID.format(42), ID.format(43), ID.format(44)
WALKS = API + "/walks/"
WALKED = WALKS + "?project_id=" + APART
ONE_WALK = WALKS + "{walk_id}/"
POINTS = ONE_WALK + "points/"
NEW_WALK = {"project_id": APART, "title": " Runde «Ü» ", "walk_date": "2026-03-09", "document_id": "{sheet}"}
NEW_POINT = {"x": 0.5, "y": 0.25, "heading_deg": -90, "note": "Ecke"}

#: The key of a route that is new, which each server draws for itself.
DRAWN = r"\b[0-9a-f]{32}\b"

BASE |= {"GET " + ONE_WALK: ONE_WALK}
BODY |= {
    # A known route, so that the general cases draw no key of their own.
    "POST " + WALKS: {"project_id": "{project_id}", "title": "Runde", "walk_date": "2026-03-09", "route_key": ROUTE},
    "PATCH " + ONE_WALK: {"title": "Neu"},
    "POST " + ONE_WALK + "repeat/": {"walk_date": "2026-04-01"},
    "POST " + POINTS: NEW_POINT,
    "POST " + POINTS + "reorder/": {"point_ids": [SECOND_POINT, FIRST_POINT]},
    "PATCH " + POINTS + SECOND_POINT + "/": {"note": "Neu"},
}


async def walked(world: World) -> None:
    """Two walks of one route with two points, and a walk of another project."""
    for name, project, day in (
        ("walk_id", APART, datetime(2026, 3, 2, tzinfo=UTC).date()),
        ("again", APART, datetime(2026, 3, 9, tzinfo=UTC).date()),
        ("far_walk", world.projects["foreign"], datetime(2026, 3, 2, tzinfo=UTC).date()),
    ):
        world.objects[name] = await world.fill(
            WALK,
            **({"id": world.objects["walk_id"]} if name == "walk_id" else {}),
            project_id=project,
            title=name,
            route_key=ROUTE,
            walk_date=day,
            status="planned",
            page=1,
            created_at=AT,
        )
    for project in ELSEWHERE:
        day = datetime(2026, 3, 2, tzinfo=UTC).date()
        await world.fill(
            WALK, project_id=world.projects[project], title="route", route_key=ROUTE, walk_date=day, status="planned",
            page=1, created_at=AT,
        )  # fmt: skip
    for id, seq, x, photo in ((FIRST_POINT, 1, 0.25, "photo_id"), (SECOND_POINT, 2, 0.75, None)):
        await world.fill(
            POINT,
            id=id,
            walk_id=world.objects["walk_id"],
            project_id=APART,
            seq=seq,
            station=f"P{seq}",
            x=x,
            y=0.5,
            photo_id=world.objects[photo] if photo else None,
            issues="[]",
            created_at=AT,
        )


def walk(name: str, path: str, method: str = "POST", body: Any = None, expect: int = 200, **how: Any) -> Case:
    if expect >= 400:
        how.setdefault("leaves", {})
    return Case(name, path, method=method, body=body, expect=expect, **how)


CASES += [
    Case("walks", WALKED),
    Case("walks of a route in a week", WALKED + "&route_key=" + ROUTE + "&from=2026-03-09&to=2026-03-09"),
    Case("walks, a day Python reads", WALKED + "&from=2026-3-9", expect=422, by="python"),
    Case("walk figures", WALKS + "kpis/?project_id=" + APART + "&weeks=52"),
    Case("a walk", ONE_WALK),
    Case("a foreign walk", WALKS + "{far_walk}/", expect=404, who="stranger"),
    Case("no walk", f"{WALKS}{UNKNOWN}/", expect=404, by="python"),
    Case("a station over time", POINTS + FIRST_POINT + "/history/"),
    walk("a new walk", WALKS, body=NEW_WALK, expect=201, leaves={f"INSERT {WALK}": 1, **HEARD}, random=DRAWN),
    walk("a walk of a known route", WALKS, body={**NEW_WALK, "route_key": ROUTE}, expect=201),
    walk("a walk of no route", WALKS, body={**NEW_WALK, "route_key": "00000000"}, expect=404, by="python"),
    walk(
        "a walk on a foreign sheet", WALKS, body={**NEW_WALK, "document_id": "{far_sheet}"}, expect=404, by="python"
    ),  # fmt: skip
    walk("rename a walk", ONE_WALK, "PATCH", {"title": "Neu", "zone": "Nord"}, leaves={f"UPDATE {WALK}": 1}),
    walk("close a walk by change", ONE_WALK, "PATCH", {"status": "completed"}),
    walk("too long a title", ONE_WALK, "PATCH", {"title": "x" * 201}, 422, by="python"),
    walk("close a walk", ONE_WALK + "complete/", leaves={f"UPDATE {WALK}": 1, **HEARD}),
    walk(
        "repeat a walk",
        ONE_WALK + "repeat/",
        body={"walk_date": "2026-04-01"},
        expect=201,
        leaves={f"INSERT {WALK}": 1, f"INSERT {POINT}": 2, **HEARD},
    ),  # fmt: skip
    walk("delete a walk", ONE_WALK, "DELETE", expect=204, who="manager"),
    walk("delete a walk, an editor", ONE_WALK, "DELETE", expect=403),
    walk("a new point", POINTS, body=NEW_POINT, expect=201, leaves={f"INSERT {POINT}": 1}),
    walk("a point with a capture", POINTS, body={**NEW_POINT, "station": "A-1", "photo_id": "{second}"}, expect=201),
    walk("a station that is taken", POINTS, body={**NEW_POINT, "station": "P1"}, expect=409, by="python"),
    walk("a new order", POINTS + "reorder/", body={"point_ids": [SECOND_POINT, FIRST_POINT]}),
    walk("half an order", POINTS + "reorder/", body={"point_ids": [SECOND_POINT]}, expect=422, by="python"),
    walk("delete a point", POINTS + SECOND_POINT + "/", "DELETE", expect=204),
    walk(
        "a point changed in every field",
        POINTS + SECOND_POINT + "/",
        "PATCH",
        body={
            "x": 0.25,
            "y": 0.75,
            "station": "B.2",
            "heading_deg": -90,
            "captured_at": "2026-04-02T09:30:00Z",
            "note": "Ü",
            "zone": "Nord",
            "wbs_ref": "01.02",
            "bim_storey": "",
        },
        leaves={f"UPDATE {POINT}": 1},
    ),
    walk("a point cleared", POINTS + SECOND_POINT + "/", "PATCH", body={"photo_id": None, "note": None}, leaves=None),
    walk("a point, nothing changes", POINTS + SECOND_POINT + "/", "PATCH", body={"x": None, "station": None}, leaves={}),
    walk("a point given a photo", POINTS + SECOND_POINT + "/", "PATCH", body={"photo_id": "{second}"}, by="python"),
    walk("a point takes a station", POINTS + SECOND_POINT + "/", "PATCH", body={"station": "P1"}, expect=409, by="python"),
    walk("change no point", f"{POINTS}{UNKNOWN}/", "PATCH", body={"note": "x"}, expect=404, by="python"),
    walk("change a point, a viewer", POINTS + SECOND_POINT + "/", "PATCH", body={"note": "x"}, expect=403, who="viewer"),
    walk("delete no point", f"{POINTS}{UNKNOWN}/", "DELETE", expect=404, by="python"),
    walk("a new point, a viewer", POINTS, body=NEW_POINT, expect=403, who="viewer"),
]


async def pictures(world: World) -> None:
    """One photo with its small copies, one without, one whose files are gone or belong to another project."""
    folder = module_uploads_dir("photos", APART)
    other = module_uploads_dir("photos", world.projects["foreign"])
    for place, name in (
        (folder, "a.jpg"),
        (folder, "thumb.jpg"),
        (folder, "wide.jpg"),
        (folder, "b.png"),
        (other, "c.jpg"),
    ):
        place.mkdir(parents=True, exist_ok=True)
        (place / name).write_bytes(name.encode() * 20000)
    for name, *paths in (
        ("photo_id", str(folder / "a.jpg"), str(folder / "thumb.jpg"), str(folder / "wide.jpg")),
        ("second", f"photos/{APART}/b.png", None, ""),
        ("third", str(other / "c.jpg"), str(folder / "gone.jpg"), f"photos/{APART}/wide.jpg"),
    ):
        await world.db.execute(
            f"UPDATE {PHOTO} SET file_path = $2, thumbnail_path = $3, preview_path = $4 WHERE id = $1",
            world.objects[name],
            *paths,
        )


def picture(name: str, photo: str = "photo_id", kind: str = "file", expect: int = 200, **how: Any) -> Case:
    path = f"{API}/{{{photo}}}/{kind}/" if photo != UNKNOWN else f"{API}/{UNKNOWN}/{kind}/"
    return Case(f"picture: {name}", path, expect=expect, before=pictures, **how)


CASES += [
    picture("the original"),
    picture("the first bytes", headers={"Range": "bytes=0-9"}, expect=206),
    picture("a range after the end", headers={"Range": "bytes=999999999-"}, expect=416, by="python"),
    picture("the original by a relative path", "second"),
    picture("the original in the folder of another project", "third", expect=404, by="python"),
    picture("the thumbnail", kind="thumb"),
    picture("the first bytes of the thumbnail", kind="thumb", headers={"Range": "bytes=0-9"}, expect=206),
    picture("no thumbnail", "second", "thumb"),
    picture("a thumbnail that is gone", "third", "thumb", expect=404, by="python"),
    picture("the preview", kind="preview"),
    picture("no preview", "second", "preview"),
    picture("a preview by a relative path", "third", "preview", expect=0, by="python"),
    *(
        case
        for kind in ("file", "thumb", "preview")
        for case in (
            picture(f"{kind}, a foreign project", "far_photo", kind, 404, who="stranger"),
            picture(f"{kind}, a role that is none", "photo_id", kind, 403, who="nobody"),
            picture(f"{kind}, no sign-in", "photo_id", kind, 401, who=None),
            picture(f"{kind}, unknown", UNKNOWN, kind, 404, by="python"),
        )
    ),
]
