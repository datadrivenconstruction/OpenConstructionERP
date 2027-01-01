"""Soft locks: those the caller holds."""

from datetime import UTC, datetime, timedelta

from kit import Case, Reader, World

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


#: The two requests of a general case may be in two seconds.
COUNTDOWNS = {MINE: "remaining_seconds"}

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


# Releasing. The route answers a bare 204, also for a lock that is gone.
ONE = "/api/v1/collaboration-locks/{lock_ann_document}/"
NOBODY = "00000000-0000-4000-8000-000000000000"
RECORDS = {}
BASE = {"DELETE /api/v1/collaboration-locks/{lock_id}/": ONE}
READERS = dict.fromkeys(BASE, Reader(("ann",), refused=403, admin=False, by="rust"))


def release(name: str, path: str, expect: int = 204, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {})
    return Case(name, path, method="DELETE", expect=expect, **how)


# The delivery of the event is compared without a count.
CASES += [
    release("released", ONE, leaves=None),
    release("released twice", ONE, again=204, leaves=None),
    release("released at once", ONE, together=3, python_repeats=True, leaves={"DELETE oe_collab_lock": 1}),
    release("an ended lock released", "/api/v1/collaboration-locks/{lock_ann_task}/", leaves=None),
    release("a lock of somebody else", "/api/v1/collaboration-locks/{lock_ben_document}/", 403),
    release(
        "a lock of somebody else, German",
        "/api/v1/collaboration-locks/{lock_ben_document}/",
        403,
        headers={"Accept-Language": "de"},
    ),
    release("an unknown lock", f"/api/v1/collaboration-locks/{NOBODY}/"),
    release("released without a token", ONE, 401, who=None),
]
