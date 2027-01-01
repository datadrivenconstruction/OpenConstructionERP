"""Retrieval: the searches a person keeps for a project."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

SEARCH = "oe_retrieval_saved_search"
TABLES = [SEARCH]
SAVED = "/api/v1/retrieval/saved-searches"
OF = SAVED + "?project_id={}"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
FINDINGS = [
    {
        "rule_id": "retrieval.dates",
        "severity": "warning",
        "message": "Ende vor Beginn – prüfen",
        "suggestion": "tausche",
    },
    {"rule_id": "retrieval.text", "severity": "info", "message": "short", "extra": 1},
]

ROOT = "/api/v1/retrieval/saved-searches/"
ID = "5a7ed000-0000-4000-8000-0000000000{:02}"
MINE, TWICE, DROP, BENS, FLAGGED = (ID.format(i) for i in range(1, 6))
ADDED = datetime(2026, 4, 2, 3, 4, 5, 60000, tzinfo=UTC)
FINDING = '[{"rule_id": "r", "severity": "warning", "message": "m"}]'


#: In a project that none of the lists below asks for.
async def seed_writes(world: World) -> None:
    for at, (saved, who, findings) in enumerate(
        ((MINE, "ann", "[]"), (TWICE, "ann", "[]"), (DROP, "ann", "[]"), (BENS, "ben", "[]"), (FLAGGED, "ann", FINDING))
    ):
        await world.add(
            "oe_retrieval_saved_search", id=saved, created_at=ADDED, updated_at=ADDED, user_id=world.people[who],
            project_id=world.projects["foreign"], label=f"search {at} Δ", text="Beton", party="", record_type="",
            date_from="2026-01-01", date_to="", entity="", signature=f"signature-{at}", use_count=at,
            last_used_at=None, validation_status="passed", validation_findings=findings,
        )  # fmt: skip


async def seed(world: World) -> None:
    await seed_writes(world)

    async def pin(who: str, project: str, label: str, minute: int, used: int | None, **values: Any) -> None:
        await world.add(
            SEARCH,
            user_id=world.people[who],
            project_id=world.projects[project],
            label=label,
            signature=f"{label:0<64}",
            created_at=START + timedelta(minutes=minute),
            last_used_at=None if used is None else START + timedelta(days=used, microseconds=120),
            **values,
        )

    await pin(
        "ann", "shared", "Mängel «Süd»", 1, 3,
        text="Riß 100%", party="Bau AG", record_type="document", date_from="2026-01-01", date_to="2026-02-01",
        entity="A-101", use_count=4, validation_status="warnings", validation_findings=json.dumps(FINDINGS),
    )  # fmt: skip
    await pin("ann", "shared", "never used", 5, None)
    await pin("ann", "shared", "used last", 0, 9, validation_findings="null")
    await pin("ann", "shared", "never used, older", 2, None)
    await pin("ann", "mine", "elsewhere", 2, None)
    await pin("ben", "shared", "of ben", 2, 1)
    await pin("admin", "own", "odd", 2, 1, validation_findings=json.dumps([{"rule_id": 5}]))
    await pin("lead", "own", "of lead", 2, 1)
    for minute in range(33):
        await pin("viewer", "shared", f"many {minute:02}", minute, None if minute % 2 else minute)


def labels(*wanted: str):  # noqa: ANN201
    return lambda body: [row["label"] for row in body["results"]] == list(wanted) and body["count"] == len(wanted)


EMPTY = [Case("no searches kept", OF.format("{shared}"), check=labels())]
CASES = [
    Case(
        "searches",
        OF.format("{shared}"),
        check=labels("used last", "Mängel «Süd»", "never used", "never used, older"),
    ),
    Case("searches of another person", OF.format("{shared}"), who="ben", check=labels("of ben")),
    Case("searches of a person with none", OF.format("{shared}"), who="estimator", check=labels()),
    Case("more searches than are shown", OF.format("{shared}"), who="viewer", check=lambda body: body["count"] == 30),
    Case("a finding of another shape", OF.format("{own}"), who="admin", expect=0, by="python"),
    Case("searches in another project", OF.format("{mine}"), check=labels("elsewhere")),
    Case("searches in a project of somebody else", OF.format("{own}"), expect=404),
    Case("searches, stranger", OF.format("{shared}"), who="stranger", expect=404),
    Case("searches without a project", SAVED, expect=422, by="python"),
]


def use(saved: str) -> str:
    return ROOT + saved + "/use"


USE, GONE = {"UPDATE oe_retrieval_saved_search": 1}, {"DELETE oe_retrieval_saved_search": 1}
BASE = {"POST " + ROOT + "{saved_id}/use": use(MINE), "DELETE " + ROOT + "{saved_id}": ROOT + DROP}
CASES += [
    Case("a use", use(MINE), method="POST", leaves=USE, check=lambda body: body["use_count"] == 1),
    Case("a use twice", use(TWICE), method="POST", leaves={"UPDATE oe_retrieval_saved_search": 2}, again=200),
    Case(
        "uses at once",
        use(TWICE),
        method="POST",
        alone=(200,) * 4,
        leaves=USE,
        check=lambda answers: len({one["use_count"] for one in answers}) == 4,
    ),
    Case("a use of someone else's search", use(BENS), method="POST", expect=404, leaves={}),
    Case("a use of no search", use(ID.format(99)), method="POST", expect=404, leaves={}),
    Case("a use of a search with findings", use(FLAGGED), method="POST", by="python"),
    Case("a use, no sign-in", use(MINE), method="POST", who=None, expect=401),
    Case("delete", ROOT + DROP, method="DELETE", expect=204, leaves=GONE, again=404),
    Case("delete at once", ROOT + DROP, method="DELETE", expect=204, together=4, statuses=(204, 404)),
    Case("delete someone else's", ROOT + BENS, method="DELETE", expect=404, leaves={}),
    Case("delete none, German", ROOT + ID.format(99), method="DELETE", expect=404, headers={"Accept-Language": "de"}),
]
