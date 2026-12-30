"""Cases for the list of file transmittals."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from kit import Case, World

API = "/api/v1/file-transmittals/"
ID = "f70a0000-0000-4000-8000-{:012}"
LIST = f"{API}?project_id={{shared}}"
START = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)

TABLES = ["oe_file_transmittal_recipient", "oe_file_transmittal_item", "oe_file_transmittal"]


async def seed(world: World) -> None:
    for at, subject in enumerate(("Pläne «A»", "Empty")):
        await world.add(
            "oe_file_transmittal", id=ID.format(at), project_id=world.projects["shared"], number=f"FT-{at}",
            subject=subject, reason_code="for_information", sender_id=None if at else world.people["ann"],
            sent_at=START, status="sent", notes="", created_at=START + timedelta(minutes=at),
        )  # fmt: skip
    for at in range(2):
        await world.add(
            "oe_file_transmittal_item", transmittal_id=ID.format(0), file_kind="document", file_id=ID.format(10 + at),
            sort_order=at, canonical_name_snapshot="a.pdf",
        )  # fmt: skip
    for at, ack in enumerate((START, None, None)):
        await world.add(
            "oe_file_transmittal_recipient", transmittal_id=ID.format(0), email=f"r{at}@example.com",
            display_name="R", role="to", acknowledged_at=ack,
        )  # fmt: skip


EMPTY = [Case("no transmittals", LIST, check=lambda body: body == [])]

CASES = [
    Case("transmittals", LIST, check=lambda body: [row["item_count"] for row in body] == [0, 2]),
    Case("counts", LIST, check=lambda body: body[1]["recipient_count"] == 3 and body[1]["acknowledged_count"] == 1),
    Case("someone else's", f"{API}?project_id={{foreign}}", expect=404),
    Case("without a sign-in", LIST, who=None, expect=401),
]
