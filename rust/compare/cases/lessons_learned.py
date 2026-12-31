"""Cases for lessons learned: a lesson is seen by who may open its project."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from kit import Case, World, changed_rules

API = "/api/v1/lessons-learned/"
SEEN = f"{API}seen"
ID = "1e550000-0000-4000-8000-{:012}"
START = datetime(2026, 3, 1, tzinfo=UTC)

TABLES = ["oe_lessons_learned_lesson"]


async def seed(world: World) -> None:
    # project, title, description, recommendation, trade, code, risk, impact, status
    rows = [
        ("shared", "Abdichtung Straße", "leak", "seal early", "Roofing", "330", "weather", "low", "confirmed"),
        ("mine", "Beton", "", "", "roofing", "331.10", "", "high", "confirmed"),
        ("foreign", "Fremd", "x", "y", "roofing", "330", "weather", "medium", "confirmed"),
        ("shared", "  ", "", "", "", "  ", "", "medium", "draft"),
        ("own", "Own", "d", "", "", "4 00", "ground", "medium", "confirmed"),
    ]
    for at, (project, title, text, advice, trade, code, risk, impact, status) in enumerate(rows):
        await world.add(
            "oe_lessons_learned_lesson", id=ID.format(at), project_id=world.projects[project], title=title,
            description=text, recommendation=advice, trade=trade, cost_code=code, risk_category=risk,
            impact=impact, status=status, confirmed_by=world.people["ann"] if status == "confirmed" else None,
            confirmed_at=START if status == "confirmed" else None, created_at=START + timedelta(minutes=at),
        )  # fmt: skip


EMPTY = [
    Case("no lessons", API, check=lambda body: body["total"] == 0),
    Case("nothing seen", SEEN, check=lambda body: body["lessons"] == 0),
]

LISTS = [API, f"{API}?status=confirmed", SEEN, f"{SEEN}?trade=ROOFING", f"{SEEN}?cost_code=33"]

CASES = [
    *[Case(f"{path} as {who}", path, who=who) for path in LISTS for who in ("ann", "stranger", "lead", "admin")],
    Case("one project", f"{API}?project_id={{shared}}", check=lambda body: body["total"] == 2),
    Case(
        "a draft lists what it lacks", f"{API}?status=draft", check=lambda body: len(body["items"][0]["findings"]) == 3
    ),
    Case("a page", f"{API}?offset=1&limit=2"),
    Case("someone else's", f"{API}?project_id={{foreign}}", expect=404),
    Case("no such state", f"{API}?status=x", expect=422, by="python"),
    Case("seen from the own project", f"{SEEN}?project_id={{shared}}&trade=roofing&risk_category=Weather"),
    Case("seen by a folded word", f"{SEEN}?trade=Roofing&cost_code=4%2000"),
    Case("seen, someone else's", f"{SEEN}?project_id={{foreign}}", expect=404),
    Case("without a sign-in", API, who=None, expect=401),
]


async def arrive(world: World) -> None:
    """A row that only the delete removes."""
    world.objects["gone"] = await world.fill(
        "oe_lessons_learned_lesson", project_id=world.projects["shared"], title="gone"
    )


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_lessons_learned_lesson WHERE id = $1", world.objects["gone"])


CASES += [
    Case(
        "delete",
        "/api/v1/lessons-learned/{gone}",
        method="DELETE",
        expect=204,
        leaves={"DELETE oe_lessons_learned_lesson": 1},
    ),
    Case("delete twice", "/api/v1/lessons-learned/{gone}", method="DELETE", expect=204, again=404),
    Case(
        "delete, an outsider",
        "/api/v1/lessons-learned/{gone}",
        who="stranger",
        method="DELETE",
        expect=404,
        by="python",
        leaves={},
    ),
    Case(
        "delete an unknown one",
        "/api/v1/lessons-learned/7c2e0000-0000-4000-8041-000000000001",
        method="DELETE",
        expect=404,
        by="python",
    ),
]

CASES += changed_rules("lessons_learned", f"{API}?status=draft")
