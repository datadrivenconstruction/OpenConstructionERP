"""Photos: albums and what is in them, turning down a suggestion and pinning a photo to a sheet."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

ALBUM, ITEM = "oe_photos_album", "oe_photos_album_item"
SUGGESTION, PIN = "oe_photos_ai_suggestion", "oe_plan_pin"
PHOTO, DOCUMENT = "oe_documents_photo", "oe_documents_document"
TABLES = [ITEM, ALBUM, SUGGESTION, PIN]
API = "/api/v1/photos"
APART = "f0700000-0000-4000-8000-000000000001"
AT = datetime(2026, 3, 2, 7, 0, 0, 340000, tzinfo=UTC)
ROOT = "/api/v1/photos/albums/"
ID = "f0700000-0000-4000-8000-0000000000{:02}"
MINE, THEIRS, FIRST, SECOND, UNKNOWN = (ID.format(i) for i in (1, 2, 10, 11, 99))


async def seed(world: World) -> None:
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
    delete("deleted at once", expect=0, together=4, statuses=(204, 404)),
    remove("the cover taken out", [FIRST], check=lambda body: body == {"removed": 1, "photo_count": 1}),
    remove("all taken out", [FIRST, SECOND, UNKNOWN], check=lambda body: body["photo_count"] == 0),
    remove("a photo that is not in it", [UNKNOWN], leaves={}),
    remove("an empty list", [], expect=422, by="python"),
    remove("out of a foreign album", [FIRST], THEIRS, 404),
    remove("out of no album", [FIRST], UNKNOWN, 404, by="python"),
    remove("taken out twice", [SECOND], again=200),
    remove("taken out at once", [SECOND], together=4, statuses=(200,)),
]


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    for name, project in (
        ("photo_id", APART),
        ("second", APART),
        ("third", APART),
        ("far_photo", world.projects["foreign"]),
    ):
        world.objects[name] = await world.fill(PHOTO, project_id=project, filename=f"{name}.jpg", file_path=name)
    for name, project in (("sheet", APART), ("far_sheet", world.projects["foreign"])):
        world.objects[name] = await world.fill(DOCUMENT, project_id=project, name=name, file_path=name)
    world.objects["album_id"] = await world.fill(ALBUM, project_id=APART, name="Empty «Ü»", created_at=AT)
    world.objects["filled"] = await world.fill(
        ALBUM, project_id=APART, name="Filled", cover_photo_id=world.objects["photo_id"], created_at=AT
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
            photo_id=world.objects[photo],
            kind=kind,
            status=status,
            payload='{"tags": ["B\\u00fcro"]}',
            confidence=0.75,
            created_at=AT,
        )


async def leave(world: World) -> None:
    photos = [world.objects[name] for name in ("photo_id", "second", "third", "far_photo")]
    await world.db.execute(f"DELETE FROM {PIN} WHERE project_id = $1", APART)
    await world.db.execute(f"DELETE FROM {PHOTO} WHERE id = ANY($1)", photos)
    await world.db.execute(f"DELETE FROM {DOCUMENT} WHERE id = $1", world.objects["far_sheet"])
    await world.clear_apart(APART, ALBUM, DOCUMENT)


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
