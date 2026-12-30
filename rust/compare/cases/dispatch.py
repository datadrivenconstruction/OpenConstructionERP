"""Cases for the dispatch lists: a column bound to a project is seen by who may open the project."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from kit import Case, World

API = "/api/v1/dispatch"
ID = "d15a0000-0000-4000-8000-{:012}"
START = datetime(2026, 3, 2, 6, 0, tzinfo=UTC)

TABLES = ["oe_dispatch_view_pref", "oe_dispatch_scheduled_move", "oe_dispatch_crew", "oe_dispatch_location"]


async def seed(world: World) -> None:
    columns = [
        ("Yard", None, True), ("Baustelle Süd", "shared", True), ("Mine", "mine", True), ("Foreign", "foreign", True),
        ("Company", "company", True), ("Closed", None, False), ("Archive", "archived", True),
    ]  # fmt: skip
    for at, (name, project, active) in enumerate(columns):
        await world.add(
            "oe_dispatch_location", id=ID.format(at), name=name, kind="project" if project else "yard",
            project_id=world.projects[project] if project else None, sort_order=at % 3, is_active=active,
        )  # fmt: skip
        for offset, status in ((at, "pending"), (at + 10, "applied")):
            await world.add(
                "oe_dispatch_scheduled_move", card_kind="worker", card_ref=ID.format(50 + at),
                to_location_id=ID.format(at), effective_date=date(2026, 3, 2) + timedelta(days=offset % 4),
                status=status, notes="«früh»", applied_at=START if status == "applied" else None,
                created_at=START + timedelta(minutes=offset),
            )  # fmt: skip
    for name, members, active in (("Bravo", "[]", True), ("Alpha Ärzte", f'["{ID.format(50)}", "x"]', True),
                                  ("Gone", "[]", False)):  # fmt: skip
        await world.add(
            "oe_dispatch_crew", name=name, member_ids=members, is_active=active, min_size=2, trade="Beton",
            foreman_user_id=world.people["ann"], foreman_resource_id=ID.format(60),
        )  # fmt: skip
    await world.add(
        "oe_dispatch_view_pref", user_id=world.people["ann"], card_density="compact",
        settings='{"hidden": ["a"], "n": 1.5}',
    )  # fmt: skip


EMPTY = [
    Case("no columns", f"{API}/locations", check=lambda body: body["total"] == 0),
    Case("no crews", f"{API}/crews", check=lambda body: body["total"] == 0),
    Case("no moves", f"{API}/moves", check=lambda body: body["total"] == 0),
    Case("no view setting", f"{API}/preferences", check=lambda body: body["card_density"] == "detailed"),
]

LISTS = [f"{API}/locations", f"{API}/moves", f"{API}/moves?status=applied"]

CASES = [
    # A member, someone who is in no project, the member of a company and an administrator.
    *[Case(f"{path} as {who}", path, who=who) for path in LISTS for who in ("ann", "stranger", "lead", "admin")],
    Case("columns, a stranger", f"{API}/locations", who="stranger", check=lambda body: body["total"] == 1),
    Case("columns, an administrator", f"{API}/locations", who="admin", check=lambda body: body["total"] == 6),
    Case("closed columns too", f"{API}/locations?include_inactive=true", who="admin"),
    Case("columns, a page", f"{API}/locations?offset=1&limit=2", who="admin"),
    Case("columns, too many", f"{API}/locations?limit=501", expect=422, by="python"),
    Case("moves, a page", f"{API}/moves?offset=1&limit=1", who="admin"),
    Case("moves, cancelled", f"{API}/moves?status=cancelled", check=lambda body: body["items"] == []),
    Case("moves, no such state", f"{API}/moves?status=x", expect=422, by="python"),
    Case("crews", f"{API}/crews", check=lambda body: body["total"] == 2),
    Case("crews, a page", f"{API}/crews?offset=1&limit=1"),
    Case("my view setting", f"{API}/preferences", check=lambda body: body["card_density"] == "compact"),
    Case("no view setting of mine", f"{API}/preferences", who="lead"),
]
