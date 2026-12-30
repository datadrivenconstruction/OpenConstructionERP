"""Review cycles with the days left, and their remarks."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

CYCLE = "oe_review_authority_cycle"
REMARK = "oe_review_authority_remark"
TABLES = [REMARK, CYCLE]
ROOT = "/api/v1/review-authority/cycles/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8010-0000000000{:02}"
LATE, AHEAD, DONE, DRAFT, FOREIGN = (ID.format(i) for i in range(5))
UNKNOWN = ID.format(99)
SHARED = ROOT + "?project_id={shared}"


async def seed(world: World) -> None:
    now = datetime.now(UTC)

    async def cycle(row_id: str, at: int, project: str = "shared", **values: Any) -> None:
        row = {
            "id": row_id,
            "project_id": world.projects[project],
            "authority_name": f"Bauamt {at} – Süd",
            "metadata": "{}",
            "created_at": START + timedelta(minutes=at, microseconds=1200),
            **values,
        }
        await world.add(CYCLE, **row)

    await cycle(
        LATE,
        5,
        authority_kind="municipal",
        status="submitted",
        opened_at=START,
        sla_days=0,
        pinned_document_version="A",
        current_document_version="B",
        metadata=json.dumps({"b": 1.5}),
        submission_ref="S-1",
        jurisdiction="DE",
        notes="bitte prüfen",
        created_by=world.people["ben"],
    )
    await cycle(AHEAD, 4, status="submitted", opened_at=START, due_at=now + timedelta(days=10))
    await cycle(DONE, 3, status="approved", due_at=START, pinned_document_version="A", current_document_version="A")
    await cycle(DRAFT, 2, pinned_document_version="")
    await cycle(FOREIGN, 1, "foreign")
    for at in (2, 1):
        await world.add(
            REMARK,
            cycle_id=LATE,
            project_id=world.projects["shared"],
            ordinal=at,
            text=f"Anmerkung {at}",
            section="3.1" if at == 1 else None,
            responded_at=START if at == 2 else None,
            metadata="{}",
            created_at=START + timedelta(minutes=at, microseconds=3400),
        )
    await world.add(REMARK, cycle_id=DONE, project_id=world.projects["shared"], text="closed", metadata="{}")


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


EMPTY = []

CASES = [
    Case("the vocabularies", "/api/v1/review-authority/meta"),
    Case("the vocabularies, German", "/api/v1/review-authority/meta", headers={"Accept-Language": "de-AT,en;q=0.5"}),
    Case(
        "the vocabularies, Russian by the query",
        "/api/v1/review-authority/meta?locale=ru_RU",
        headers={"Accept-Language": "es"},
    ),
    Case(
        "the vocabularies, a language without labels",
        "/api/v1/review-authority/meta",
        headers={"Accept-Language": "fr"},
    ),
    Case("the vocabularies, a role without the permission", "/api/v1/review-authority/meta", who="nobody", expect=403),
    Case("the vocabularies, no sign-in", "/api/v1/review-authority/meta", who=None, expect=401),
    Case("cycles, newest first", SHARED, check=lambda body: body[0]["overdue"] and body[1]["days_remaining"] == 10),
    Case("cycles in a state", SHARED + "&status=submitted", check=size(2)),
    Case("cycles of an empty state", SHARED + "&status=", check=size(0)),
    Case("cycles of an authority", SHARED + "&authority_kind=municipal", check=size(1)),
    Case("cycles, German", SHARED, headers={"Accept-Language": "de"}),
    Case("cycles of a foreign project", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("cycles, a role without the permission", SHARED, who="nobody", expect=403),
    Case("a cycle past its day", f"{ROOT}{LATE}/", check=lambda body: body["overdue"]),
    Case("a cycle decided", f"{ROOT}{DONE}/", check=lambda body: not body["overdue"]),
    Case("a cycle not submitted", f"{ROOT}{DRAFT}/", check=lambda body: body["days_remaining"] is None),
    Case("a cycle, no sign-in", f"{ROOT}{LATE}/", who=None, expect=401),
    Case("a cycle, a role without the permission", f"{ROOT}{LATE}/", who="nobody", expect=403),
    Case("a cycle of a foreign project", f"{ROOT}{FOREIGN}/", who="stranger", expect=404),
    Case("a cycle, unknown", f"{ROOT}{UNKNOWN}/", expect=404, by="python"),
    Case("a cycle, an id that is none", f"{ROOT}nothing/", expect=400, by="python"),
    Case("remarks in order", f"{ROOT}{LATE}/remarks/", check=lambda body: [r["ordinal"] for r in body] == [1, 2]),
    Case("remarks of an unchanged document", f"{ROOT}{DONE}/remarks/", check=size(1)),
    Case("remarks, a role without the permission", f"{ROOT}{LATE}/remarks/", who="nobody", expect=403),
    Case("remarks of a foreign project", f"{ROOT}{FOREIGN}/remarks/", who="stranger", expect=404),
    Case("stale remarks", f"{ROOT}{LATE}/stale-remarks", check=size(2)),
    Case("no stale remarks", f"{ROOT}{DONE}/stale-remarks", check=size(0)),
    Case("stale remarks, a role without the permission", f"{ROOT}{LATE}/stale-remarks", who="nobody", expect=403),
    Case("stale remarks of a foreign project", f"{ROOT}{FOREIGN}/stale-remarks", who="stranger", expect=404),
]
