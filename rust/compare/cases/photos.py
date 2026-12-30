"""Photo albums: the writes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

ALBUM, ITEM = "oe_photos_album", "oe_photos_album_item"
TABLES = [ITEM, ALBUM]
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
