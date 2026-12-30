"""Cases for the captured messages of a project."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

ID = "5e2b0000-0000-4000-8000-{:012}"
APART = ID.format(900)
LIST = "/api/v1/inbound-capture/projects/{shared}/captured"
TABLE = "oe_correspondence_correspondence"

#: The entries belong to the cases of correspondence, so these are put into a project of their own.
TABLES: list[str] = []

START = datetime(2026, 4, 5, 6, 7, 8, tzinfo=UTC)
FULL = {
    "channel": "email", "external_message_id": "<1@example.org>", "idempotency_key": "ab12", "sender": "bau@example.org",
    "recipients": ["a@example.org", "b@example.org"], "sent_at": "2026-04-05T06:00:00+00:00",
    "in_reply_to": "<0@example.org>", "raw_refs": ["RFI-1", "ссылка"],
    "attachments": [
        {"filename": "Plan «A».pdf", "content_type": "application/pdf", "size_bytes": 1234, "storage_hint": "s3://x"},
        {"filename": None, "size_bytes": None, "storage_hint": ""},
        "not an attachment",
    ],
}  # fmt: skip


async def message(world: World, at: int, envelope: Any, **values: Any) -> None:
    row = {
        "project_id": APART, "reference_number": f"COR-{at:03}", "direction": "incoming", "subject": f"message {at}",
        "correspondence_type": "email", "created_at": START + timedelta(minutes=at),
        "metadata": json.dumps({"other": 1, "inbound_capture": envelope}), **values,
    }  # fmt: skip
    await world.fill(TABLE, id=ID.format(at), **row)


async def seed(world: World) -> None:
    """Nothing: the rows are only there while these cases run."""


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    await message(world, 1, FULL, notes='Guten Tag\n"Bau"')
    await message(world, 2, {"channel": "sms"})
    await message(world, 3, {"channel": None, "recipients": "all", "attachments": {}, "raw_refs": None}, notes="")
    await message(world, 4, {})
    await message(world, 5, FULL, metadata="{}")
    await message(world, 6, "text")
    await message(world, 7, FULL, metadata="[]")
    await message(world, 8, FULL, direction="outgoing")


def also(at: int, envelope: Any, **values: Any) -> Callable[[World], Awaitable[None]]:
    """One more message, in place of the one before."""

    async def change(world: World) -> None:
        await world.db.execute(f"DELETE FROM {TABLE} WHERE project_id = $1 AND reference_number >= 'COR-1'", APART)
        await message(world, at, envelope, **values)

    return change


async def none_left(world: World) -> None:
    await world.db.execute(f"DELETE FROM {TABLE} WHERE project_id = $1", APART)


async def leave(world: World) -> None:
    await world.clear_apart(APART, TABLE)


def numbers(*wanted: int) -> Callable[[Any], bool]:
    return lambda body: [row["reference_number"] for row in body["items"]] == [f"COR-{at:03}" for at in wanted]


EMPTY = [Case("no entries", LIST, check=lambda body: body == {"items": [], "total": 0})]

CASES = [
    Case("captured", LIST, check=lambda body: numbers(3, 2, 1)(body) and body["total"] == 3),
    Case("a page", f"{LIST}?limit=1&offset=1", check=lambda body: numbers(2)(body) and body["total"] == 3),
    Case("beyond the last", f"{LIST}?offset=3", check=lambda body: body == {"items": [], "total": 3}),
    Case("for a stranger", LIST, who="stranger", expect=404),
    Case("no such page", f"{LIST}?limit=0", expect=422, by="python"),
    Case("a longer page than allowed", f"{LIST}?limit=201", expect=422, by="python"),
    Case("a negative offset", f"{LIST}?offset=-1", expect=422, by="python"),
    Case("a number for a sender", LIST, by="python", before=also(100, {"sender": 7})),
    Case("a size as a text", LIST, by="python", before=also(101, {"attachments": [{"size_bytes": "12"}]})),
    Case("a recipient that is no text", LIST, by="python", before=also(102, {"recipients": [1]})),
    Case("two of one moment", LIST, by="python", before=also(103, FULL, created_at=START + timedelta(minutes=1))),
    Case("nothing captured", LIST, before=none_left, check=lambda body: body == {"items": [], "total": 0}),
]
