"""Openings: the list with its filters, the counts, the approved register and the presets."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, World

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
    Case("list", LIST, check=lambda b: b["total"] == 40),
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
    Case("counts", STATS, check=lambda b: b["total"] == 40 and b["overdue"] > 0),
    Case("counts, no openings in it", ROOT + "stats/?project_id={mine}", check=lambda b: b["total"] == 0),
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
DRAFT, ASKED, THEIRS = (f"0be40000-0000-4000-8000-0000000000{n:02}" for n in (1, 2, 3))
_read_seed = seed


async def seed(world: World) -> None:  # noqa: F811
    await _read_seed(world)
    for seq, (id, project, status) in enumerate(
        ((DRAFT, "mine", "draft"), (ASKED, "mine", "requested"), (THEIRS, "foreign", "draft"))
    ):
        await world.fill(
            OPENINGS, id=id, project_id=world.projects[project], seq=seq, number=f"W-{id[-2:]}", status=status,
            metadata="{}",
        )  # fmt: skip


ONE_OPENING = ROOT + "{opening_id}"
BASE = {"DELETE " + ONE_OPENING: ROOT + DRAFT}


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
