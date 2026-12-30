"""Cases for the saved views of the issue list and the answers of guests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from kit import Case, World

API = "/api/v1/issues"
ID = "155e0000-0000-4000-8000-{:012}"
VIEWS = f"{API}/views/?project_id={{shared}}"
ANSWERS = f"{API}/guest-responses/?project_id={{shared}}"
START = datetime(2026, 4, 1, 12, 30, tzinfo=UTC)

TABLES = ["oe_issues_guest_response", "oe_issues_saved_view", "oe_documents_share_link"]


async def seed(world: World) -> None:
    shared = world.projects["shared"]
    views = [("Mängel", "ann", False), ("Alle", "lead", True), ("Privat", "lead", False), ("b", "ann", True)]
    for at, (name, owner, open_) in enumerate(views):
        await world.add(
            "oe_issues_saved_view", project_id=shared, owner_id=world.people[owner], name=name, is_shared=open_,
            filters='{"status": ["open"], "q": "Tür", "n": 2}' if at == 0 else "{}",
            created_at=START + timedelta(minutes=at),
        )  # fmt: skip
    link = ID.format(1)
    await world.add("oe_documents_share_link", id=link, token="t" * 40, created_by=world.people["ann"],
                    project_id=shared)  # fmt: skip
    for at in range(6):
        await world.add(
            "oe_issues_guest_response", project_id=shared, share_link_id=link, source="punch" if at % 2 else "ncr",
            source_id=f"{at}:x" if at == 5 else str(at), kind="comment", guest_name=f"Gast {at}",
            guest_email="a@example.com", guest_company=None if at % 3 else "Bau «GmbH»", body="line\none",
            acknowledged=at % 3 == 0, created_at=START + timedelta(minutes=at),
        )  # fmt: skip


EMPTY = [
    Case("no views", VIEWS, check=lambda body: body == []),
    Case("no answers", ANSWERS, check=lambda body: body["total"] == 0),
]

CASES = [
    Case("views", VIEWS, check=lambda body: len(body) == 3 and any(view["is_mine"] for view in body)),
    Case("views of another", VIEWS, who="lead", check=lambda body: len(body) == 3),
    Case("views, someone else's", f"{API}/views/?project_id={{foreign}}", expect=404),
    Case("answers", ANSWERS, check=lambda body: body["total"] == 6),
    Case("answers of one issue", f"{ANSWERS}&issue_id=punch:1", check=lambda body: body["total"] == 1),
    Case("answers of an id with a colon", f"{ANSWERS}&issue_id=punch:5:x", check=lambda body: body["total"] == 1),
    Case("answers, no colon", f"{ANSWERS}&issue_id=punch", check=lambda body: body["total"] == 6),
    Case("answers, an empty id", f"{ANSWERS}&issue_id="),
    Case("answers, open", f"{ANSWERS}&unacknowledged=true", check=lambda body: body["total"] == 4),
    Case("answers, a page", f"{ANSWERS}&offset=2&limit=2"),
    Case("answers, too long an id", f"{ANSWERS}&issue_id={'x' * 81}", expect=422, by="python"),
    Case("answers, someone else's", f"{API}/guest-responses/?project_id={{foreign}}", expect=404),
]
