"""Soft locks: those the caller holds."""

from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = ["oe_collab_lock"]
MINE = "/api/v1/collaboration-locks/my/"


async def seed(world: World) -> None:
    now = datetime.now(UTC)
    for who, kind, project, ends in (
        ("ann", "boq_position", "own", 3600),
        ("ann", "document", "shared", 7200),
        ("ann", "task", "own", -60),
        ("ben", "document", "company", 3600),
    ):
        world.objects[f"lock_{who}_{kind}"] = await world.add(
            "oe_collab_lock",
            entity_type=kind,
            entity_id=world.projects[project],
            user_id=world.people[who],
            locked_at=now - timedelta(hours=1),
            heartbeat_at=now.replace(microsecond=0),
            expires_at=now + timedelta(seconds=ends),
        )


async def in_the_middle_of_a_second(world: World) -> None:
    """Both sides are asked within half a second, so they count the same whole seconds."""
    await world.db.execute(
        "UPDATE oe_collab_lock SET expires_at = now() + interval '1000.5 seconds' WHERE expires_at > now()"
    )


_NAME: list[str | None] = []


async def without_a_name(world: World) -> None:
    await in_the_middle_of_a_second(world)
    _NAME[:] = [await world.db.fetchval("SELECT full_name FROM oe_users_user WHERE id = $1", world.people["ben"])]
    await world.db.execute("UPDATE oe_users_user SET full_name = $1 WHERE id = $2", " \u3000", world.people["ben"])


async def named_again(world: World) -> None:
    for name in _NAME:
        await world.db.execute("UPDATE oe_users_user SET full_name = $1 WHERE id = $2", name, world.people["ben"])


EMPTY: list[Case] = [Case("no locks", MINE, check=lambda body: body == [])]
CASES = [
    Case(
        "own locks that have not ended",
        MINE,
        before=in_the_middle_of_a_second,
        check=lambda body: [row["remaining_seconds"] for row in body] == [1000, 1000],
    ),
    Case(
        "a user without a name",
        MINE,
        who="ben",
        before=without_a_name,
        check=lambda body: len(body) == 1 and "@" in body[0]["user_name"],
    ),
    Case("locks of somebody without any", MINE, who="viewer", before=named_again, check=lambda body: body == []),
]
