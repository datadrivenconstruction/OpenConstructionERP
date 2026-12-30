"""Distribution lists and subscriptions: each caller sees their own, and what a project shares."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, World, put

TABLES = ["oe_file_distribution_member", "oe_file_distribution_list", "oe_file_distribution_subscription"]
ROOT = "/api/v1/file-distribution/"
LISTS, SUBSCRIPTIONS = ROOT + "lists/", ROOT + "subscriptions/"
SHARED = "?project_id={shared}"


async def seed(world: World) -> None:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    lists = (
        ("ann", None, False, "Zeta own"),
        ("ann", "shared", False, "alpha in the project"),
        ("ben", "shared", True, "Mitte shared by another"),
        ("ben", "shared", False, "private of another"),
        ("ben", None, False, "of another, no project"),
    )
    for i, (who, project, shared, name) in enumerate(lists):
        found = await world.add(
            "oe_file_distribution_list",
            owner_id=world.people[who],
            project_id=None if project is None else world.projects[project],
            name=name,
            description=None if i else "Über",
            is_shared=shared,
            created_at=start + timedelta(days=i),
        )
        for j in range(i % 3):
            await world.add(
                "oe_file_distribution_member",
                list_id=found,
                email=f"m{j}@example.com",
                display_name=None if j else "Jö",
                role="cc" if j else None,
                created_at=start + timedelta(days=i, seconds=j),
            )
    for i, (who, kind) in enumerate((("ann", "drawing"), ("ann", "bim"), ("ben", "drawing"))):
        await world.add(
            "oe_file_distribution_subscription",
            project_id=world.projects["shared"],
            file_kind=kind,
            subscriber_email=f"{who}@example.com",
            subscriber_user_id=world.people[who],
            notify_on='["upload", "version"]' if i else "[]",
            active=bool(i % 2),
            created_at=start + timedelta(days=i),
        )


def total(wanted: int) -> object:
    return lambda body: body["total"] == wanted and len(body["items"]) == wanted


EMPTY = [Case("no lists", LISTS, check=total(0)), Case("no subscriptions", SUBSCRIPTIONS, check=total(0))]
CASES = [
    Case("own lists of no project", LISTS, check=total(1)),
    Case("lists of a project", LISTS + SHARED, check=total(3)),
    Case("lists of another caller", LISTS + SHARED, who="ben", check=total(3)),
    Case("lists, foreign", LISTS + "?project_id={foreign}", who="stranger", expect=404, by="python"),
    Case("subscriptions", SUBSCRIPTIONS, check=total(2)),
    Case("subscriptions of a project", SUBSCRIPTIONS + SHARED, check=total(2)),
    Case("subscriptions of nobody", SUBSCRIPTIONS, who="admin", check=total(0)),
]
