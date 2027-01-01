"""Where a record of six modules is, what an anchor points at, and the two writes of a place."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, Reader, World

ROOT = "/api/v1/issue-anchors/"
RECORD = ROOT + "records/{kind}/{record_id}"
VALIDATE = ROOT + "validate"
ID = "15a00000-0000-4000-8000-0000000000{:02}"
SHEET, NEWER, THEIR_SHEET, VERSION, OLD_VERSION, MODEL, THEIR_MODEL = (ID.format(i) for i in range(1, 8))
RFI, BARE, NCR, INTERFACE, PUNCH, INSPECTION, TASK, THEIRS, MOVED, CLOSED = (ID.format(i) for i in range(10, 20))
UNKNOWN = ID.format(99)
KINDS = {
    "rfi": ("oe_rfi_rfi", RFI),
    "ncr": ("oe_ncr_ncr", NCR),
    "interface": ("oe_interface_mgmt_interface", INTERFACE),
    "punch": ("oe_punchlist_item", PUNCH),
    "inspection": ("oe_inspections_inspection", INSPECTION),
    "task": ("oe_tasks_task", TASK),
}
NUMBER = {"rfi": "rfi_number", "ncr": "ncr_number", "interface": "reference", "inspection": "inspection_number"}
TABLES = [
    *(table for table, _ in KINDS.values()),
    "oe_bim_element",
    "oe_bim_model",
    "oe_file_version",
    "oe_documents_document",
]
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ON_SHEET = {"document_id": SHEET, "page": 2, "x": 0.25, "y": 0.5}
IN_MODEL = {"bim_model_id": MODEL, "element_stable_ids": ["wall-1", "gone", "wall-2"]}
PLACE = {"sheet": ON_SHEET, "model": IN_MODEL, "origin": "manual"}
GOOD = {"sheet": ON_SHEET, "model": {"bim_model_id": MODEL, "element_stable_ids": ["wall-1", "wall-2", "wall-1"]}}


async def seed(world: World) -> None:
    for id, project, name, code in (
        (SHEET, "mine", "A-101.pdf", "B"),
        (NEWER, "mine", "A-101.pdf", "C"),
        (THEIR_SHEET, "foreign", "X-1.pdf", None),
    ):
        await world.fill(
            "oe_documents_document", id=id, project_id=world.projects[project], name=name, revision_code=code,
            metadata="{}", tags="[]",
        )  # fmt: skip
    for id, of, number, current in ((OLD_VERSION, SHEET, 1, False), (VERSION, NEWER, 2, True)):
        await world.fill(
            "oe_file_version", id=id, project_id=world.projects["mine"], file_kind="document", file_id=of,
            canonical_name="a-101", version_number=number, is_current=current,
        )  # fmt: skip
    for id, project in ((MODEL, "mine"), (THEIR_MODEL, "foreign")):
        await world.fill("oe_bim_model", id=id, project_id=world.projects[project], name="M", status="ready")
    box = {"min_x": 0, "min_y": 1, "min_z": 2.5, "max_x": 4, "max_y": 5, "max_z": 6}
    for at in (1, 2):
        await world.fill(
            "oe_bim_element", model_id=MODEL, stable_id=f"wall-{at}", element_type="Wall",
            bounding_box=json.dumps(box) if at == 1 else None,
        )  # fmt: skip
    for kind, (table, id) in KINDS.items():
        await record(world, kind, table, id, "mine", PLACE if kind != "punch" else None)
    await world.db.execute(
        "UPDATE oe_punchlist_item SET document_id = $1, page = 3, location_x = 0.5, location_y = 0.75 WHERE id = $2",
        SHEET,
        PUNCH,
    )
    await record(world, "rfi", "oe_rfi_rfi", BARE, "mine", None)
    await record(world, "rfi", "oe_rfi_rfi", THEIRS, "foreign", None)
    # A pin the punch list has taken away, and what is left of the place.
    await record(world, "punch", "oe_punchlist_item", MOVED, "mine", PLACE)
    await record(world, "ncr", "oe_ncr_ncr", CLOSED, "mine", {}, status="Void")


async def record(
    world: World, kind: str, table: str, id: str, project: str, place: dict | None, status: str = "open"
) -> None:
    title = "subject" if kind == "rfi" else "title"
    values: dict[str, Any] = {title: f"{kind} \u00dc", "status": status}
    if kind in NUMBER:
        values[NUMBER[kind]] = f"{kind}-{id[-2:]}"
    if place is not None:
        values["location_anchor"] = json.dumps(place)
    if place and kind != "punch":
        values["anchor_document_id"] = SHEET
    at = START + timedelta(seconds=int(id[-2:]))
    await world.fill(table, id=id, project_id=world.projects[project], created_at=at, updated_at=at, **values)


def of(kind: str, id: str | None = None) -> str:
    return f"{ROOT}records/{kind}/{id or KINDS[kind][1]}"


BASE = {
    RECORD: of("rfi"),
    "PUT " + RECORD: of("rfi", BARE),
    "DELETE " + RECORD: of("rfi"),
}
# The records are in ann's own project, and no team is asked for.
READERS = dict.fromkeys((RECORD, "PUT " + RECORD, "DELETE " + RECORD), Reader(("ann",), refused=404, by="rust"))
BODY = {
    "PUT " + RECORD: GOOD,
    "POST " + VALIDATE: {"project_id": "{project_id}", "anchor": {"sheet": ON_SHEET}},
}
GERMAN = {"Accept-Language": "de"}


def ask(name: str, anchor: Any, expect: int = 200, project: str = "{mine}", **how: Any) -> Case:
    body = {"project_id": project, "anchor": anchor}
    return Case(f"points at: {name}", VALIDATE, method="POST", expect=expect, body=body, leaves={}, **how)


def placed(table: str, times: int = 1) -> dict[str, int]:
    """A record with its place changed, and the event of each request."""
    told = ("INSERT oe_integrations_delivery", "UPDATE oe_integrations_delivery")
    return {f"UPDATE {table}": 1, **dict.fromkeys(told, times)}


def put(name: str, body: Any, expect: int = 200, path: str = "", kind: str = "rfi", **how: Any) -> Case:
    if expect not in (200, 0):
        how.setdefault("leaves", {})
    return Case(f"put: {name}", path or of(kind, BARE if kind == "rfi" else None), method="PUT", expect=expect,
                body=body, **how)  # fmt: skip


def clear(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    if expect not in (204, 0):
        how.setdefault("leaves", {})
    return Case(f"clear: {name}", path, method="DELETE", expect=expect, **how)


EMPTY: list[Case] = []
CASES = [
    *(Case(f"the place of one {kind}", of(kind), check=lambda body: body["anchor"] is not None) for kind in KINDS),
    Case("a record without a place", of("rfi", BARE), check=lambda body: body["anchor"] is None),
    Case("a pin taken away", of("punch", MOVED), check=lambda body: body["sheet_link"] is None),
    Case("an empty place", of("ncr", CLOSED), check=lambda body: body["status_bucket"] == "closed"),
    Case("a foreign record", of("rfi", THEIRS), who="stranger", expect=404),
    Case("a record nobody has", of("rfi", UNKNOWN), expect=404, by="python"),
    Case("a topic", of("bcf", UNKNOWN), expect=404, by="python"),
    Case("a kind that is none", of("letter", UNKNOWN), expect=0, by="python"),
    Case("an id that is none", of("rfi", "x"), expect=0, by="python"),
    ask("a sheet", {"sheet": ON_SHEET}),
    ask("a sheet and elements", PLACE),
    ask("an old version", {"sheet": {**ON_SHEET, "file_version_id": OLD_VERSION}}),
    ask("a version nobody has", {"sheet": {**ON_SHEET, "file_version_id": UNKNOWN}}),
    ask("a sheet of others", {"sheet": {**ON_SHEET, "document_id": THEIR_SHEET}}),
    ask("a sheet nobody has", {"sheet": {**ON_SHEET, "document_id": UNKNOWN}}),
    ask("a model of others", {"model": {"bim_model_id": THEIR_MODEL}}),
    ask("a model without elements", {"model": {"bim_model_id": MODEL}}),
    ask("nothing", {}, 422, by="python"),
    ask("a place off the sheet", {"sheet": {**ON_SHEET, "x": 1.5}}, 422, by="python"),
    ask("a foreign project", {"sheet": ON_SHEET}, 404, project="{foreign}", who="stranger"),
    put("a place", GOOD, leaves=placed("oe_rfi_rfi")),
    put("a sheet only", {"sheet": ON_SHEET, "origin": "manual"}, leaves=placed("oe_rfi_rfi")),
    put("another place", {"sheet": {**ON_SHEET, "x": 1, "page": 1}}, kind="ncr", leaves=placed("oe_ncr_ncr")),
    put("a pin of a punch item", GOOD, kind="punch", leaves=placed("oe_punchlist_item")),
    put("a model only for a punch item", {"model": {"bim_model_id": MODEL}}, kind="punch"),
    put("elements that are gone", PLACE, 422),
    put("elements that are gone, German", PLACE, 422, headers=GERMAN),
    put("a sheet of others", {"sheet": {**ON_SHEET, "document_id": THEIR_SHEET}}, 422),
    put("a version nobody has", {"sheet": {**ON_SHEET, "file_version_id": UNKNOWN}}, 422),
    put("a model nobody has", {"model": {"bim_model_id": UNKNOWN}}, 422),
    put("no place", {}, 422, by="python"),
    put("a foreign record", GOOD, 404, of("rfi", THEIRS), who="stranger"),
    put("a record nobody has", GOOD, 404, of("rfi", UNKNOWN), by="python"),
    put("a topic", GOOD, 404, of("bcf", UNKNOWN), by="python"),
    put("by a viewer", GOOD, 403, who="viewer"),
    put("twice", GOOD, again=200, leaves=placed("oe_rfi_rfi", 2)),
    clear("a place", of("rfi"), leaves=placed("oe_rfi_rfi")),
    clear("the pin of a punch item", of("punch"), leaves=placed("oe_punchlist_item")),
    clear("a place that is not there", of("rfi", BARE), leaves={}),
    clear("an empty place", of("ncr", CLOSED), leaves={"UPDATE oe_ncr_ncr": 1}),
    clear("a foreign one", of("rfi", THEIRS), 404, who="stranger"),
    clear("by a viewer", of("rfi"), 403, who="viewer"),
    clear("twice", of("rfi"), again=204, leaves=placed("oe_rfi_rfi")),
]

FORWARDS_MISSING = True
