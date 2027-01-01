"""Plan room: the issued drawings of a project, and the pins on plan pages."""

from __future__ import annotations

from typing import Any

from kit import Case, Reader, World

PIN, DOCUMENT = "oe_plan_pin", "oe_documents_document"
TABLES = [PIN]
ROOT = "/api/v1/plan-room/"
ID = "914a0000-0000-4000-8000-0000000000{:02}"
SHEET, OLD, THEIR_SHEET, MINE, THEIRS, UNKNOWN = (ID.format(i) for i in (1, 2, 3, 10, 11, 99))


async def seed(world: World) -> None:
    for id, project, current in ((SHEET, "mine", True), (OLD, "mine", False), (THEIR_SHEET, "foreign", True)):
        await world.fill(
            DOCUMENT, id=id, project_id=world.projects[project], name="a.pdf", is_current_revision=current,
            tags="[]", metadata="{}",
        )  # fmt: skip
    for id, project, document in ((MINE, "mine", SHEET), (THEIRS, "foreign", THEIR_SHEET)):
        await world.fill(
            PIN, id=id, project_id=world.projects[project], document_id=document, page=1, x=0.5, y=0.5,
            metadata="{}",
        )  # fmt: skip


PLACE = ROOT + "{document_id}/pages/{page}/pins"
ONE = ROOT + "pins/{pin_id}"
BASE = {"POST " + PLACE: f"{ROOT}{SHEET}/pages/2/pins", "DELETE " + ONE: f"{ROOT}pins/{MINE}"}
# The sheet is in a project only ann may open. A viewer is refused before it is read.
READERS = dict.fromkeys(("POST " + PLACE, "DELETE " + ONE), Reader(("ann", "viewer"), refused=404, by="rust"))
BODY = {"POST " + PLACE: {"page": 2, "x": 0.25, "y": 1}}


def place(name: str, body: dict[str, Any], document: str = SHEET, expect: int = 201, **how: Any) -> Case:
    if expect != 201:
        how.setdefault("leaves", {})
    body = {"page": 2, "x": 0.25, "y": 1, **body}
    return Case(name, f"{ROOT}{document}/pages/2/pins", method="POST", body=body, expect=expect, **how)


def delete(name: str, id: str = MINE, expect: int = 204, **how: Any) -> Case:
    if expect not in (204, 0):
        how.setdefault("leaves", {})
    return Case(name, f"{ROOT}pins/{id}", method="DELETE", expect=expect, **how)


ADDED, GONE = {f"INSERT {PIN}": 1}, {f"DELETE {PIN}": 1}
FULL = {"x": 0, "note": " Riss Ü ", "photo_ref": "p", "file_version_id": "v", "metadata": {"a": [1.5, None]}}
EMPTY: list[Case] = []
CASES = [
    place("a pin with every field", FULL, leaves=ADDED),
    place("a bare pin", {}, leaves=ADDED),
    place("outside the page", {"x": 1.5}, expect=422, by="python"),
    place("another page than the path", {"page": 3}, expect=400, by="python"),
    place("on an old revision", {}, OLD, 409, by="python"),
    place("on a foreign document", {}, THEIR_SHEET, 404),
    place("on no document", {}, UNKNOWN, 404, by="python"),
    place("placed twice", {}, again=201),
    place("placed at once", {}, together=4, leaves={f"INSERT {PIN}": 4}),
    delete("a pin deleted", leaves=GONE),
    delete("a foreign pin deleted", THEIRS, 404),
    delete("an unknown pin deleted", UNKNOWN, 404, by="python"),
    delete("deleted twice", again=404),
    delete("deleted at once", expect=0, together=4, statuses=(204, 404), leaves=GONE),
]


# -- list_drawings ------------------------------------------------------------------------------

APART = "6b1d0000-0000-4000-8000-000000000001"
DRAWINGS = "/api/v1/plan-room/projects/{shared}/drawings/"


async def arrive(world: World) -> None:
    await world.project_apart(APART)

    async def file(name: str, **values: Any) -> str:
        return await world.fill(DOCUMENT, project_id=APART, **{"name": name, "is_current_revision": True, **values})

    first = await file("Grundriss A.pdf", is_current_revision=False, revision_code="P01", cde_state="archived")
    await file("Grundriss B.pdf", is_current_revision=False, revision_code="P02", parent_document_id=first)
    await file(
        "Grundriss C.pdf", revision_code="C01", parent_document_id=first, cde_state="published",
        drawing_number="A-101", discipline="Architektur",
    )  # fmt: skip
    lost = await file("Lageplan 1", mime_type=" Application/PDF ", is_current_revision=False)
    await file("Lageplan 2.PDF ", is_current_revision=None, cde_state="shared")
    await file("Entwurf.pdf", cde_state="wip")
    await file("Archiv.pdf", cde_state="archived")
    await file("Foto.pdf", mime_type="image/png")
    await file("Schnitt", mime_type="application/x-pdf", parent_document_id=lost, cde_state="wip")
    await file("Tabelle.xlsx")


async def leave(world: World) -> None:
    await world.clear_apart(APART, DOCUMENT)


def names(*wanted: str, hidden: int) -> object:
    return lambda body: (
        sorted(row["filename"] for row in body["items"]) == sorted(wanted) and body["superseded_hidden"] == hidden
    )


CASES += [
    Case("issued drawings", DRAWINGS, check=names("Grundriss C.pdf", "Lageplan 2.PDF ", hidden=3)),
    Case(
        "with earlier revisions",
        DRAWINGS + "?include_superseded=true",
        check=lambda body: (
            len(body["items"]) == 5 and sum(bool(row["current_document_id"]) for row in body["items"]) == 3
        ),
    ),
    Case(
        "without earlier revisions",
        DRAWINGS + "?include_superseded=false",
        check=names("Grundriss C.pdf", "Lageplan 2.PDF ", hidden=3),
    ),
    Case("a flag in another spelling", DRAWINGS + "?include_superseded=yes", by="python"),
    Case("a flag that is none", DRAWINGS + "?include_superseded=x", expect=422, by="python"),
    Case("no drawings", DRAWINGS.replace("shared", "own"), who="lead"),
    Case("drawings of a foreign project", DRAWINGS.replace("shared", "foreign"), who="stranger", expect=404),
]
