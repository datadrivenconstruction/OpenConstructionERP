"""Openings: the list with its filters, the counts, the approved register and the presets."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, Reader, World

ROOT = "/api/v1/openings/"
MINE, BY_ID = "?project_id={shared}", ROOT + "{opening_full}"

TABLES = ["oe_openings_request", "oe_openings_settings"]
STATUSES = (
    "draft",
    "submitted",
    "under_review",
    "approved",
    "approved_with_changes",
    "rejected",
    "built",
    "verified",
    "withdrawn",
    "resolved",
)
SIZES = (Decimal("100.0"), Decimal("0.0"), Decimal("12.5"), Decimal("6000.0"), Decimal("0.1"))


async def seed(world: World) -> None:
    start = datetime(2026, 3, 1, 8, 0, 0, tzinfo=UTC)
    # Levels and hosts repeat, so the register is ordered by all three of its keys.
    levels = ("Level 2", "Level 1", None, "", "Ebene Ü")
    hosts = (("Wall B", None), (None, "stable-a"), ("", ""), ("Wall A", "stable-z"), (None, None))
    for seq in range(1, 41):
        status = STATUSES[seq % len(STATUSES)]
        name, stable = hosts[seq % 5]
        sent = start + timedelta(hours=seq)
        full = seq % 2 == 0
        values: dict[str, object] = {
            "project_id": world.projects["shared"],
            "seq": seq,
            "number": f"OPN-{seq:04d}",
            "title": f"Durchbruch {seq} 100% Ü" if seq % 7 == 0 else f"Opening {seq}",
            "description": "",
            "status": status,
            "level": levels[seq % len(levels)] if seq < 30 else "Level 1",
            "host_element_name": name,
            "host_stable_id": stable,
            "source_kind": "clash" if seq % 3 == 0 else "manual",
            "source_id": f"src-{seq % 4}" if seq % 3 == 0 else None,
            "width_mm": SIZES[seq % 5] if full else None,
            "height_mm": SIZES[(seq + 1) % 5] if full else None,
            "diameter_mm": None if full else SIZES[(seq + 2) % 5],
            "elevation_m": Decimal("-3.250") if full else Decimal("10.000"),
            "host_thickness_mm": SIZES[(seq + 3) % 5],
            "x": 1.5 if full else None,
            "y": 0.0 if full else None,
            "sheet_x": 0.25,
            "page": seq if full else None,
            "due_date": date(2020, 1, 1) if seq % 2 else date(2099, 1, 1),
            "submitted_at": sent if status != "draft" else None,
            "decided_at": sent + timedelta(days=seq % 6, seconds=seq * 977, microseconds=13) if full else None,
            "built_at": sent if status == "built" else None,
            "revision": seq % 3,
            "history": json.dumps(
                [{"at": "2026-03-01T00:00:00Z", "to": status, "note": "Ünï", "n": seq}] if full else []
            ),
            "sleeve_required": full,
            "firestop_required": not full,
            "created_at": sent,
            "updated_at": sent,
        }
        world.objects["opening_full" if seq == 4 else f"opening_{seq}"] = await world.add(
            "oe_openings_request", **values
        )
    world.objects["opening_foreign"] = await world.add(
        "oe_openings_request", project_id=world.projects["foreign"], seq=1, number="OPN-0001", title="Elsewhere"
    )
    await world.add(
        "oe_openings_settings",
        project_id=world.projects["shared"],
        number_prefix="DB",
        preset="DE",
        fire_rating_classes=json.dumps([{"code": "EI 30", "label": "EI 30 Ü"}]),
        seal_systems=None,
        review_days=14,
    )
    await world.add("oe_openings_settings", project_id=world.projects["mine"], preset=None, seal_systems=json.dumps([]))


LIST = ROOT + MINE
STATS, REGISTER = ROOT + "stats/" + MINE, ROOT + "register/" + MINE
SETTINGS, PRESETS = ROOT + "settings/", ROOT + "presets/"

EMPTY = [
    Case("list, no openings", ROOT + "?project_id={shared}"),
    Case("counts, no openings", ROOT + "stats/?project_id={shared}"),
    Case("register, no openings", ROOT + "register/?project_id={shared}"),
    Case("settings, none kept", SETTINGS + "?project_id={shared}"),
]

CASES = [
    Case("list", LIST, check=lambda b: b["total"] == 42),
    Case("list, a page", LIST + "&limit=3&offset=5", check=lambda b: len(b["items"]) == 3),
    Case("list, past the end", LIST + "&offset=999", check=lambda b: b["items"] == []),
    Case("list, one status", LIST + "&status=approved"),
    Case("list, two statuses", LIST + "&status=approved&status=built", check=lambda b: b["total"] == 8),
    Case("list, unknown status", LIST + "&status=nope", check=lambda b: b["total"] == 0),
    Case("list, a level", LIST + "&level=Level%201"),
    Case("list, the empty level", LIST + "&level="),
    Case("list, a host", LIST + "&host_stable_id=stable-a"),
    Case("list, a source", LIST + "&source_kind=clash&source_id=src-1"),
    Case("list, search", LIST + "&q=%20durchbruch%20", check=lambda b: b["total"] > 0),
    Case("list, search with a wildcard", LIST + "&q=100%25"),
    Case("list, search by number", LIST + "&q=opn-0012", check=lambda b: b["total"] == 1),
    Case("list, limit too high", LIST + "&limit=501", expect=422, by="python"),
    Case("list, foreign project, bad limit", ROOT + "?project_id={foreign}&limit=0", expect=422, by="python"),
    Case("list, no project", ROOT, expect=422, by="python"),
    Case("list, foreign project", ROOT + "?project_id={foreign}", expect=404),
    Case("list, unknown project", ROOT + "?project_id={none}", expect=404),
    Case("counts", STATS, check=lambda b: b["total"] == 42 and b["overdue"] > 0),
    Case(
        "counts, no openings in it", ROOT + "stats/?project_id={company}", who="lead", check=lambda b: b["total"] == 0
    ),
    Case("counts, foreign project", ROOT + "stats/?project_id={foreign}", expect=404),
    Case("register", REGISTER, check=lambda b: b["total"] == 16),
    Case("register, a page", REGISTER + "&limit=5&offset=3", check=lambda b: len(b["items"]) == 5),
    Case("register, foreign project", ROOT + "register/?project_id={foreign}", expect=404),
    Case("one", BY_ID, check=lambda b: b["width_mm"] is not None),
    Case("one, a bare row", ROOT + "{opening_1}"),
    Case("one, foreign project", ROOT + "{opening_foreign}", expect=404),
    Case("one, unknown id", ROOT + "{none}", expect=404, by="python"),
    Case("presets", PRESETS),
    Case("settings", SETTINGS + "?project_id={shared}", check=lambda b: b["effective"]["code"] == "DE"),
    Case("settings, own lists empty", SETTINGS + "?project_id={mine}", check=lambda b: b["preset"] is None),
    Case("settings, foreign project", SETTINGS + "?project_id={foreign}", expect=404),
]


# -- delete_opening ------------------------------------------------------------------------------

OPENINGS = "oe_openings_request"
DRAFT, ASKED, THEIRS, SENT, BUILT, REFUSED, OWN, REVIEWED, PASSED, SEALED = (
    f"0be40000-0000-4000-8000-0000000000{n:02}" for n in range(1, 11)
)
#: What a request holds besides its status: a sent one that is good, a refused one without a reason.
STORED = {
    "submitted": {
        "shape": "rect", "width_mm": Decimal(300), "height_mm": Decimal(200), "host_fire_rating": "EI 90",
        "fire_rating_required": "EI 90", "firestop_required": True, "due_date": date(2020, 1, 1), "x": 1.5,
        "history": json.dumps([{"rev": 0, "changes": {"x": [None, 1.5]}, "note": "\u00dc"}]), "revision": 1,
    },
    "rejected": {"shape": "", "title": "Kept", "level": "L1"},
    "built": {"shape": "round", "diameter_mm": Decimal(200)},
}  # fmt: skip
_read_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _read_seed(world)
    for seq, (id, project, status) in enumerate(
        (
            (DRAFT, "shared", "draft"),
            (ASKED, "shared", "requested"),
            (THEIRS, "foreign", "draft"),
            (SENT, "mine", "submitted"),
            (BUILT, "mine", "built"),
            (REFUSED, "mine", "rejected"),
        ),
        100,
    ):
        await world.fill(
            OPENINGS, id=id, project_id=world.projects[project], seq=seq, number=f"W-{id[-2:]}", status=status,
            **{"metadata": "{}", "history": "[]"} | STORED.get(status, {}),
        )  # fmt: skip
    size = {"shape": "round", "diameter_mm": Decimal(200), "metadata": "{}", "history": "[]"}
    for seq, (id, project, status, more) in enumerate(
        (
            (OWN, "own", "draft", {}),
            (REVIEWED, "own", "under_review", {"created_by": world.people["lead"], "decision_note": ""}),
            (PASSED, "own", "approved", {}),
            (SEALED, "own", "approved", {"firestop_required": True}),
        ),
        110,
    ):
        await world.fill(
            OPENINGS, id=id, project_id=world.projects[project], seq=seq, number=f"W-{id[-2:]}", status=status,
            title="Core", **size | more,
        )  # fmt: skip


ONE_OPENING = ROOT + "{opening_id}"
MOVE = "POST " + ONE_OPENING + "/transition/"
BASE = {
    "DELETE " + ONE_OPENING: ROOT + DRAFT,
    "PATCH " + ONE_OPENING: ROOT + DRAFT,
    MOVE: f"{ROOT}{DRAFT}/transition/",
}
#: Reading is enough for the route and not for the move: a viewer may not withdraw a request.
READERS = {
    MOVE: Reader(("ann", "ben", "moved_on", "shut_out", "estimator", "manager", "superuser")),
}
BODY = {
    "POST " + ROOT: {"project_id": "{shared}", "title": "New"},
    "PATCH " + ONE_OPENING: {"title": "New"},
    MOVE: {"to_status": "withdrawn"},
}


def delete(name: str, id: str, expect: int = 204, who: str = "manager", **how) -> Case:
    if expect not in (204, 0):
        how.setdefault("leaves", {})
    return Case(name, ROOT + id, method="DELETE", expect=expect, who=who, **how)


CASES = [
    *CASES,
    delete("a draft deleted", DRAFT, leaves={f"DELETE {OPENINGS}": 1}),
    delete("one that was asked for", ASKED, 409, by="python"),
    delete("deleted by an editor", DRAFT, 403, "ann"),
    delete("a foreign one deleted", THEIRS, 404, "lead"),
    delete("an unknown one deleted", "0be40000-0000-4000-8000-000000000099", 404, by="python"),
    delete("deleted twice", DRAFT, again=404),
    delete("deleted at once", DRAFT, 0, together=4, statuses=(204, 404), leaves={f"DELETE {OPENINGS}": 1}),
]


# -- update_opening ------------------------------------------------------------------------------


def edit(name: str, body: dict, expect: int = 200, id: str = DRAFT, **how) -> Case:
    if expect:
        how.setdefault("leaves", {f"UPDATE {OPENINGS}": 1} if expect == 200 else {})
    return Case(f"edit: {name}", ROOT + id, method="PATCH", expect=expect, body=body, **how)


def warned(*rules: str):  # noqa: ANN201
    return lambda body: [w["rule_id"].removeprefix("openings.") for w in body["validation_warnings"]] == list(rules)


def changed(**changes: list):  # noqa: ANN201
    return lambda body: body["history"][-1]["changes"] == changes


GERMAN = {"Accept-Language": "de"}
BEAM = {"host_element_type": "IfcBEAM", "host_thickness_mm": 500, "width_mm": 300, "height_mm": "300.00"}
EVERY_FIELD = {
    "title": " Durchbruch \u00dc ", "description": "a\nb", "requesting_discipline": "mep",
    "host_discipline": "structural", "host_model_id": "m", "host_element_id": "e", "host_stable_id": "s",
    "host_element_name": "Wall", "host_element_type": "IfcWall", "host_thickness_mm": 200.25,
    "host_fire_rating": None,
    "penetrating_model_id": "p", "penetrating_stable_id": "ps", "penetrating_element_name": "Duct",
    "penetrating_system": "duct", "shape": "round", "width_mm": "12.50", "height_mm": 100, "diameter_mm": 0,
    "clearance_mm": "25", "fire_rating_required": "EI 30", "seal_system": "x", "sleeve_required": True,
    "firestop_required": True, "level": "", "elevation_m": "-3.2500", "x": 1, "y": -0.5, "z": 1234.5678,
    "document_id": "d", "page": 3, "sheet_x": 0, "sheet_y": 1, "reviewer_id": "r", "due_date": "2099-05-06",
    "note": "Why \u00dc", "unknown": 1,
}  # fmt: skip
CASES += [
    edit("every field", EVERY_FIELD),
    edit("nothing", {}, leaves={}, check=lambda b: b["validation_warnings"] == []),
    edit("only a note", {"note": "x"}, leaves={}),
    edit("an empty title", {"title": "", "level": None}, id=REFUSED, check=changed(level=["L1", None])),
    edit("no title", {"title": None}, id=REFUSED, leaves={}, check=lambda b: b["title"] == "Kept"),
    edit("the same size, another spelling", {"width_mm": "300.00", "x": 1.5}, id=SENT, leaves={}),
    edit("a sent one, past its day", {"level": "L2"}, id=SENT, check=warned("not_overdue")),
    edit("a sent one, German", {"level": "L2"}, id=SENT, headers=GERMAN),
    edit("a size taken away", {"width_mm": None}, 422, id=SENT),
    edit("a size taken away, German", {"width_mm": None}, 422, id=SENT, headers=GERMAN),
    edit("a rating taken away", {"fire_rating_required": " "}, 422, id=SENT),
    edit("no stop", {"firestop_required": False}, id=SENT, check=warned("fire_rating_on_rated_host", "not_overdue")),
    edit("a refused one without a reason", {"level": "L2"}, id=REFUSED),
    edit("a rated host in a draft", {"host_fire_rating": "EI 30"}, check=warned("fire_rating_on_rated_host")),
    edit("a wide one", {"width_mm": 9000, "host_thickness_mm": "30"}, check=warned("size_plausible", "size_plausible")),
    edit("a hole in a beam", BEAM, check=warned("size_plausible")),
    edit("a hole in a beam, German", BEAM, headers=GERMAN),
    edit("a clearance that is too much", {**BEAM, "width_mm": 100, "height_mm": 100, "clearance_mm": 50.05}),
    *(
        edit(f"refused: {name}", body, 422, by="python")
        for name, body in {
            "a long title": {"title": "x" * 501},
            "a negative size": {"width_mm": -1},
            "a size too large": {"width_mm": 100001},
            "a shape that is none": {"shape": "oval"},
            "a place off the sheet": {"sheet_x": 1.5},
            "page zero": {"page": 0},
            "a day that is none": {"due_date": "2026-02-30"},
        }.items()
    ),
    edit("a null for the shape", {"shape": None}, 0, by="python"),
    edit("one that is built", {"title": "x"}, 409, id=BUILT, by="python"),
    edit("a foreign one", {"title": "x"}, 404, id=THEIRS),
    edit("an unknown one", {"title": "x"}, 404, id="0be40000-0000-4000-8000-000000000099", by="python"),
    edit("by a viewer", {"title": "x"}, 403, who="viewer"),
    edit("twice", {"title": "x"}, again=200, leaves={f"UPDATE {OPENINGS}": 1}),
    # Who is first shows the history as it wrote it, the others as the column keeps it.
    edit("at once", {"title": "x"}, together=3, unordered=True, leaves={f"UPDATE {OPENINGS}": 1}),
]


# -- transition_opening --------------------------------------------------------------------------


def move(
    name: str, to: str, id: str = OWN, expect: int = 200, who: str = "lead", note: str | None = None, **how: object
) -> Case:
    if expect:
        told = {f"{kind} oe_integrations_delivery": 1 for kind in ("INSERT", "UPDATE")}
        how.setdefault("leaves", {f"UPDATE {OPENINGS}": 1, **told} if expect == 200 else {})
    body = {"to_status": to, "note": note}
    return Case(f"move: {name}", f"{ROOT}{id}/transition/", method="POST", expect=expect, who=who, body=body, **how)


CASES += [
    move(
        "submitted by the owner",
        "submitted",
        check=lambda body: body["due_date"] and body["submitted_at"],
        leaves={
            f"UPDATE {OPENINGS}": 2,
            "INSERT oe_integrations_delivery": 1,
            "UPDATE oe_integrations_delivery": 1,
        },
    ),
    move("withdrawn", "withdrawn", note="Not \u00fc", check=lambda body: body["history"][-1]["note"] == "Not \u00fc"),
    move("submitted without a size", "submitted", DRAFT, 0, "ann", by="python"),
    move("back to draft", "draft", SENT, who="ann", check=lambda body: body["revision"] == 2),
    move("approved by who asked", "approved", REVIEWED),
    move("rejected without a reason", "rejected", REVIEWED, 422),
    move("rejected without a reason, German", "rejected", REVIEWED, 422, headers=GERMAN),
    move("rejected", "rejected", REVIEWED, note="Too near the beam"),
    move("built", "built", PASSED),
    move("built with a seal", "built", SEALED, by="python", leaves=None),
    move("verified", "verified", BUILT, who="ann"),
    move("a step left out", "approved", OWN, 409, by="python"),
    move("resolved by hand", "resolved", OWN, 409, by="python"),
    move("a status that is none", "lost", OWN, 422, by="python"),
    move("approved by an editor", "approved", REVIEWED, 403, "ann", by="python"),
    move("a foreign one", "withdrawn", THEIRS, 404),
    move("by a viewer", "withdrawn", DRAFT, 403, "viewer", by="python"),
]

NEW_OPENING = {"project_id": "{shared}", "title": "Kernbohrung"}
EVERY_FIELD = NEW_OPENING | {
    "description": "Ü",
    "requesting_discipline": "HLS",
    "host_discipline": "ARC",
    "host_stable_id": "w-1",
    "host_element_name": "Wand",
    "host_element_type": "IfcWall",
    "host_thickness_mm": "240.04",
    "host_fire_rating": "F90",
    "penetrating_system": "duct",
    "shape": "rect",
    "width_mm": 300,
    "height_mm": "200.0",
    "clearance_mm": 25,
    "fire_rating_required": "EI90",
    "sleeve_required": True,
    "firestop_required": True,
    "level": "EG",
    "elevation_m": "2.750",
    "x": 1.5,
    "y": 2.0,
    "z": -3.25,
    "page": 2,
    "sheet_x": 0.5,
    "sheet_y": 0.25,
    "due_date": "2027-02-01",
    "metadata": {"z": 1, "a": "ü"},
}


def opened(name: str, body: dict, expect: int = 201, **how) -> Case:
    # leaves=None: subscribers.
    how.setdefault("leaves", None if expect < 300 else {})
    how.setdefault("who", "manager")
    return Case(f"new request{name}", ROOT, method="POST", body=body, expect=expect, **how)


CASES += [
    opened("", EVERY_FIELD),
    opened(": least", NEW_OPENING),
    opened(": nulls", NEW_OPENING | {"description": None, "shape": None, "width_mm": None}),
    opened(": at once", NEW_OPENING, together=2),
    opened(": pinned on a sheet", NEW_OPENING | {"document_id": "d-1"}, by="python"),
    opened(": no title", {"project_id": "{shared}"}, 422, by="python"),
    opened(": a title too long", NEW_OPENING | {"title": "x" * 501}, 422, by="python"),
    opened(": a negative width", NEW_OPENING | {"width_mm": -1}, 422, by="python"),
    opened(": a stranger", NEW_OPENING, 404, who="stranger"),
    opened(": no sign-in", NEW_OPENING, 401, who=None),
]
