"""Cases for the unread mentions of a user."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from kit import Case, World

API = "/api/v1/file-comments/mentions/me/"
ID = "fc0e0000-0000-4000-8000-{:012}"
START = datetime(2026, 3, 1, tzinfo=UTC)

TABLES = ["oe_file_comment_mention", "oe_file_comment"]


async def seed(world: World) -> None:
    bodies = ["short «ä»", "ü" * 160, "ü" * 161, "[deleted]", "read already"]
    for at, body in enumerate(bodies):
        await world.add(
            "oe_file_comment", id=ID.format(at), project_id=world.projects["shared"], file_kind="document",
            file_id=ID.format(90), author_id=world.people["lead"], body=body,
        )  # fmt: skip
        await world.add(
            "oe_file_comment_mention", comment_id=ID.format(at), mentioned_user_id=world.people["ann"],
            notified_at=START if at == 4 else None, created_at=START + timedelta(minutes=at),
        )  # fmt: skip


EMPTY = [Case("no mentions", API, check=lambda body: body == {"items": [], "total": 0})]

CASES = [
    Case("mentions", API, check=lambda body: body["total"] == 3 and body["items"][0]["body_excerpt"].endswith("…")),
    Case("a page", f"{API}?limit=1", check=lambda body: body["total"] == 1),
    Case("of another", API, who="lead", check=lambda body: body["total"] == 0),
    Case("too many", f"{API}?limit=201", expect=422, by="python"),
    Case("without a sign-in", API, who=None, expect=401),
]
