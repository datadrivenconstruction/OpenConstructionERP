"""One transmittal with recipients and items, one bare one and one of a foreign project."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

PREFIX = "oe_transmittals_"
TABLES = [PREFIX + "item", PREFIX + "recipient", PREFIX + "transmittal"]
ROOT = "/api/v1/transmittals/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7a2e0000-0000-4000-800c-0000000000{:02}"
FULL, BARE, FOREIGN, UNKNOWN = (ID.format(i) for i in (1, 2, 3, 99))


async def seed(world: World) -> None:
    for key, project, number in ((FULL, "shared", "TR-001"), (BARE, "shared", "TR-002"), (FOREIGN, "foreign", "X-1")):
        await world.add(
            PREFIX + "transmittal",
            id=key,
            project_id=world.projects[project],
            transmittal_number=number,
            subject="Pläne – Rohbau",
            purpose_code="for_approval",
            issued_date="2026-05-06" if key == FULL else None,
            is_locked=key == FULL,
            status="issued" if key == FULL else "draft",
            sender_org_id=UNKNOWN if key == FULL else None,
            created_by=world.people["ann"] if key == FULL else None,
            metadata=json.dumps({"z": 1.5, "a": "Ü"}) if key == FULL else "{}",
            created_at=START,
            updated_at=START + timedelta(days=1, microseconds=10),
        )
    for name, acknowledged in (("Büro Süd", START + timedelta(hours=2, microseconds=300)), (None, None)):
        await world.add(
            PREFIX + "recipient",
            transmittal_id=FULL,
            recipient_name=name,
            recipient_email="site@example.com" if name else None,
            recipient_user_id=None if name else world.people["ben"],
            acknowledged_at=acknowledged,
            responded_at=acknowledged,
            response="ok" if name else None,
            created_at=START,
        )
    for number in (1, 2):
        await world.add(
            PREFIX + "item",
            transmittal_id=FULL,
            item_number=number,
            document_id=UNKNOWN if number == 1 else None,
            description=f"Blatt {number}",
            created_at=START + timedelta(seconds=number),
        )


EMPTY = []

CASES = [
    Case("a transmittal", ROOT + FULL, check=lambda body: len(body["items"]) == 2 and len(body["recipients"]) == 2),
    Case("a bare transmittal", ROOT + BARE, check=lambda body: body["items"] == []),
    Case("a transmittal of a foreign project", ROOT + FOREIGN, expect=404),
    Case("a transmittal, an outsider", ROOT + FULL, who="stranger", expect=404),
    Case("a transmittal, no sign-in", ROOT + FULL, who=None, expect=401),
    Case("a transmittal, a role without the permission", ROOT + FULL, who="nobody", expect=403),
    Case("a transmittal, unknown", ROOT + UNKNOWN, expect=404, by="python"),
    Case("a transmittal, an id that is none", ROOT + "nothing", expect=422, by="python"),
]
