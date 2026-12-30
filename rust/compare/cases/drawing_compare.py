"""Judging one change of a drawing compare and deleting a compare."""

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

TABLES = ["oe_drawing_compare_change", "oe_drawing_compare_comparison"]
ROOT = "/api/v1/drawing-compare/"
ID = "d4a30000-0000-4000-8000-0000000000{:02}"
MINE, THEIRS, FIRST, SECOND, OF_THEIRS = (ID.format(i) for i in range(1, 6))
START = datetime(2026, 4, 2, 3, 4, 5, 70000, tzinfo=UTC)


async def seed(world: World) -> None:
    for compare, project in ((MINE, "shared"), (THEIRS, "foreign")):
        await world.add(
            "oe_drawing_compare_comparison", id=compare, created_at=START, updated_at=START,
            project_id=world.projects[project], name="A vs B", source_kind="pdf", old_ref_id="old",
            new_ref_id="new", old_label="", new_label="", alignment="{}", settings="{}", summary="{}",
            created_by="", metadata="{}",
        )  # fmt: skip
    for at, (change, compare) in enumerate(((FIRST, MINE), (SECOND, MINE), (OF_THEIRS, THEIRS))):
        await world.add(
            "oe_drawing_compare_change", id=change, created_at=START, updated_at=START, comparison_id=compare,
            seq=at, kind="added", page=1, x=0.25, y=1.0, w=10.5, h=3.0, score=None, new_text="Tür Δ",
            details='{"count": 2}', status="open", comment="alt" if at == 1 else None,
            flagged_at=START if at == 1 else None, flagged_measurement_ids='["m1"]', flagged_annotation_ids="[]",
            flagged_position_ids="[]",
        )  # fmt: skip


def change(name: str, change_id: str, sent: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    path = ROOT + "changes/" + change_id
    return Case(name, path, method="PATCH", body=sent, expect=expect, **how)


def drop(name: str, compare: str, expect: int = 204, **how: Any) -> Case:
    return Case(name, ROOT + "comparisons/" + compare, method="DELETE", expect=expect, **how)


CHANGED = {"UPDATE oe_drawing_compare_change": 1}
GONE = {"DELETE oe_drawing_compare_comparison": 1, "DELETE oe_drawing_compare_change": 2}
BASE = {
    "PATCH " + ROOT + "changes/{change_id}": ROOT + "changes/" + FIRST,
    "DELETE " + ROOT + "comparisons/{comparison_id}": ROOT + "comparisons/" + MINE,
}
BODY = {"PATCH " + ROOT + "changes/{change_id}": {"status": "relevant"}}
EMPTY: list[Case] = []
CASES = [
    change("judge a change", FIRST, {"status": "relevant", "comment": " Prüfen "}, leaves=CHANGED),
    change("clear the comment", SECOND, {"comment": ""}, leaves=CHANGED),
    change("status null", SECOND, {"status": None, "comment": None}, leaves=CHANGED),
    change("nothing sent", SECOND, {}, leaves=CHANGED, again=200),
    change("judge at once", FIRST, {"status": "not_relevant"}, together=4, statuses=(200,)),
    change("a status Python does not know", FIRST, {"status": "x"}, 422, by="python"),
    change("someone else's change", OF_THEIRS, {"status": "relevant"}, 404, who="stranger", leaves={}),
    change("no change", ID.format(99), {}, 404, by="python"),
    change("judge, no sign-in", FIRST, {}, 401, who=None),
    drop("delete a compare", MINE, leaves=GONE, again=404),
    drop("delete someone else's compare", THEIRS, 404, who="stranger", leaves={}),
    drop("delete no compare", ID.format(99), 404, by="python"),
    drop("delete, no sign-in", MINE, 401, who=None),
]
