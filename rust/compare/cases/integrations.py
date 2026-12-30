"""Integrations: a person's own webhooks."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = ["oe_integrations_webhook"]
ROOT = "/api/v1/integrations/webhooks/"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "c5c5c5c5-0000-4000-8000-0000000000{:02}"
SIGNED, BARE, OTHERS = (ID.format(i) for i in range(3))


async def seed(world: World) -> None:
    hooks = [(SIGNED, "ann", "s3cret", ["*"]), (BARE, "ann", None, []), (OTHERS, "ben", "", ["boq.created"])]
    for minutes, (id, who, secret, events) in enumerate(hooks):
        await world.add(
            "oe_integrations_webhook",
            id=id,
            created_at=START + timedelta(minutes=minutes),
            updated_at=START,
            user_id=world.people[who],
            project_id=world.projects["shared"] if id == SIGNED else None,
            name="Büro " + str(minutes),
            url="https://example.invalid/hook",
            secret=secret,
            events=json.dumps(events),
            is_active=id != BARE,
            failure_count=minutes,
            metadata="{}",
        )


CASES = [
    Case(
        "own webhooks",
        ROOT,
        check=lambda body: (
            [row["secret"] for row in body if row["name"].startswith("Büro")] == [None, "***REDACTED***"]
        ),
    ),
    Case("someone else's webhooks", ROOT, who="ben", check=lambda body: body[0]["secret"] is None),
]
EMPTY = [Case("no webhooks", ROOT, check=lambda body: body == [])]
