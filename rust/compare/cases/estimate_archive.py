"""Cases for the custody log of a sealed estimate.

The database refuses to delete a seal, so no table is emptied.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

API = "/api/v1/estimate-archive/seals"
ID = "ea5e0000-0000-4000-8000-{:012}"
MINE, FOREIGN, BARE = ID.format(1), ID.format(2), ID.format(3)
EVENTS = f"{API}/{MINE}/events"
START = datetime(2026, 5, 4, 8, 15, 30, 123456, tzinfo=UTC)

TABLES: list[str] = []


async def seed(world: World) -> None:
    for key, project in ((MINE, "shared"), (FOREIGN, "foreign"), (BARE, "shared")):
        await world.add(
            "oe_estimate_archive_seal", id=key, project_id=world.projects[project], label="Award",
            schema_version="oe.estimate_seal/1", payload="{}", content_hash="0" * 64, sealed_at=START,
            award_total=Decimal("0"), currency="EUR", basis_kind="award", status="sealed", deposit_mode="platform",
            supersede_reason="", profile="neutral", metadata="{}",
        )  # fmt: skip
    for at, (kind, actor) in enumerate((("sealed", "ann"), ("read", None), ("export", "lead"))):
        await world.add(
            "oe_estimate_archive_event", seal_id=MINE, event_type=kind,
            actor_id=world.people[actor] if actor else None, actor_name="Ärztin «A»" if actor else "",
            actor_organisation="", detail='{"file": "a.pdf", "sizes": [1, 2.5], "ok": true}' if at else "{}",
            opening_id=ID.format(9) if at == 2 else None, created_at=START + timedelta(hours=at),
        )  # fmt: skip


EMPTY: list[Case] = []

CASES = [
    Case("log", EVENTS, check=lambda body: body["total"] == 3 and body["items"][0]["event_type"] == "export"),
    Case("an empty log", f"{API}/{BARE}/events", check=lambda body: body == {"items": [], "total": 0}),
    Case("log, someone else's", f"{API}/{FOREIGN}/events", expect=404),
    Case("no such seal", f"{API}/{ID.format(8)}/events", expect=404, by="python"),
]

BASE = {API + "/{seal_id}/events": EVENTS}
