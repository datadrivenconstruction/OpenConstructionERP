"""Cases for the saved filters of the file screen."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from kit import Case, World

API = "/api/v1/file-saved-views/"
SHARED = f"{API}?project_id={{shared}}"

TABLES = ["oe_file_saved_view"]


async def seed(world: World) -> None:
    rows = [("Pläne", "ann", "shared", False, True, 1), ("Global", "ann", None, False, False, 0),
            ("Team", "lead", "shared", True, False, 0), ("Privat", "lead", "shared", False, False, 0)]  # fmt: skip
    for at, (name, owner, project, shared, pinned, order) in enumerate(rows):
        await world.add(
            "oe_file_saved_view", user_id=world.people[owner],
            project_id=world.projects[project] if project else None, name=name, icon="star" if at == 0 else None,
            filter_json='{"kind": "pdf", "tags": ["a"]}' if at == 0 else "{}", sort_order=order, is_pinned=pinned,
            is_shared=shared, last_used_at=datetime(2026, 3, 1, tzinfo=UTC) if at == 2 else None, use_count=at,
            created_at=datetime(2026, 2, 1, tzinfo=UTC) + timedelta(hours=at),
        )  # fmt: skip


EMPTY = [Case("no views", SHARED, check=lambda body: body["total"] == 0)]

CASES = [
    Case("of no project", API, by="python", check=lambda body: body["total"] == 1),
    Case("of a project", SHARED, check=lambda body: body["total"] == 3 and body["items"][0]["is_pinned"]),
    Case("of another user", SHARED, who="ben", check=lambda body: body["total"] == 1),
    Case("someone else's project", f"{API}?project_id={{foreign}}", expect=404),
    Case("without a sign-in", SHARED, who=None, expect=401),
]
