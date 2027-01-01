"""Cases for the logged phone calls."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from kit import Case, World

API = "/api/v1/phonelog/"
ID = "9b0e0000-0000-4000-8000-{:012}"
LIST = f"{API}?project_id={{shared}}"
ONE = f"{API}{ID.format(0)}"

TABLES = ["oe_phonelog_phone_log"]


async def seed(world: World) -> None:
    for at, (project, direction, channel) in enumerate(
        (("shared", "incoming", "phone"), ("shared", "outgoing", "voip"), ("foreign", "incoming", "phone"))
    ):
        await world.add(
            "oe_phonelog_phone_log", id=ID.format(at), project_id=world.projects[project], direction=direction,
            channel=channel, parties='["Müller", "Bauleitung"]', occurred_at=None if at else "2026-03-01T08:00",
            duration_seconds=None if at else 65, transcript="line\none", summary="", instructions="[]", word_count=2,
            audio_storage_key="", status="logged", created_by=world.people["ann"], metadata='{"a": 1}',
            created_at=datetime(2026, 3, 1, tzinfo=UTC) + timedelta(minutes=at),
        )  # fmt: skip


EMPTY = [Case("no calls", LIST, check=lambda body: body == [])]

CASES = [
    # The row of `arrive` is a call by phone as well.
    Case("calls", LIST, check=lambda body: len(body) == 3),
    Case("by direction", f"{LIST}&direction=outgoing", check=lambda body: len(body) == 1),
    Case("by channel", f"{LIST}&channel=phone", check=lambda body: len(body) == 2),
    Case("empty filters", f"{LIST}&channel=&direction=", check=lambda body: len(body) == 3),
    Case("a page", f"{LIST}&offset=1&limit=1"),
    Case("too many", f"{LIST}&limit=101", expect=422, by="python"),
    Case("someone else's", f"{API}?project_id={{foreign}}", expect=404),
    Case("one call", ONE, check=lambda body: body["parties"][0] == "Müller"),
    Case("a call of another project", f"{API}{ID.format(2)}", expect=404),
    Case("no such call", f"{API}{ID.format(9)}", expect=404, by="python"),
]

BASE = {API + "{phone_log_id}": ONE}


async def arrive(world: World) -> None:
    """A row that only the delete removes."""
    world.objects["gone"] = await world.fill(
        "oe_phonelog_phone_log", project_id=world.projects["shared"], audio_storage_key=""
    )


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_phonelog_phone_log WHERE id = $1", world.objects["gone"])


CASES += [
    Case("delete", "/api/v1/phonelog/{gone}", method="DELETE", expect=204, leaves={"DELETE oe_phonelog_phone_log": 1}),
    Case("delete twice", "/api/v1/phonelog/{gone}", method="DELETE", expect=204, again=404),
    Case(
        "delete, an outsider",
        "/api/v1/phonelog/{gone}",
        who="stranger",
        method="DELETE",
        expect=404,
        leaves={},
    ),
    Case(
        "delete an unknown one",
        "/api/v1/phonelog/7c2e0000-0000-4000-8041-000000000001",
        method="DELETE",
        expect=404,
        by="python",
    ),
]
