"""Integrations: a person's own webhooks, their deliveries and the connectors."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = ["oe_integrations_delivery", "oe_integrations_webhook", "oe_integrations_config"]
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
    for minutes, (hook, status, code) in enumerate(
        ((SIGNED, "delivered", 200), (SIGNED, "retrying", None), (SIGNED, "dead", 500), (OTHERS, "pending", None))
    ):
        await world.add(
            "oe_integrations_delivery",
            webhook_id=hook,
            created_at=START + timedelta(minutes=minutes, microseconds=minutes),
            updated_at=START,
            event_type="boq.created",
            payload=json.dumps({"name": "Büro", "n": [1, 2.5, None]}) if minutes else "{}",
            status_code=code,
            response_body=None if code is None else "ok",
            duration_ms=None if code is None else 12,
            attempt=minutes,
            next_retry_at=START + timedelta(hours=1) if status == "retrying" else None,
            status=status,
            last_error="" if code == 200 else "timeout",
        )

    configs = [
        ("ann", "slack", {"webhook_url": "https://example.invalid/s", "Bot_Token": "", "channel": "bau"}),
        ("ann", "email", {"smtp_password": 0, "password": None, "smtp_port": 587}),
        ("ben", "slack", {"api_key": "k"}),
    ]
    for minutes, (who, kind, config) in enumerate(configs):
        await world.add(
            "oe_integrations_config",
            created_at=START + timedelta(minutes=minutes),
            updated_at=START,
            user_id=world.people[who],
            project_id=None if minutes else world.projects["shared"],
            # No event of the other modules may be delivered to these.
            integration_type=kind,
            name="Büro " + str(minutes),
            config=json.dumps(config),
            events=json.dumps(["nothing.happens"]),
            is_active=True,
            metadata="{}",
        )


CONFIGS = "/api/v1/integrations/configs/"
DELIVERIES = ROOT + "{}/deliveries/"
BASE = {ROOT + "{webhook_id}/deliveries/": DELIVERIES.format(SIGNED)}

CASES = [
    Case("own connectors", CONFIGS, check=lambda body: body["total"] == 2),
    Case("own connectors of one kind", CONFIGS + "?integration_type=slack", check=lambda body: body["total"] == 1),
    Case("own connectors of an empty kind", CONFIGS + "?integration_type=", check=lambda body: body["total"] == 2),
    Case("someone else's connectors", CONFIGS, who="ben", check=lambda body: body["total"] == 1),
    Case("connectors, a role without the permission", CONFIGS, who="nobody", expect=403),
    Case(
        "own webhooks",
        ROOT,
        check=lambda body: (
            [row["secret"] for row in body if row["name"].startswith("Büro")] == [None, "***REDACTED***"]
        ),
    ),
    Case("someone else's webhooks", ROOT, who="ben", check=lambda body: body[0]["secret"] is None),
    Case(
        "deliveries, newest first",
        DELIVERIES.format(SIGNED),
        check=lambda body: [row["status"] for row in body] == ["dead", "retrying", "delivered"],
    ),
    Case("no deliveries", DELIVERIES.format(BARE), check=lambda body: body == []),
    Case("deliveries of someone else's webhook", DELIVERIES.format(OTHERS), expect=404, by="python"),
    Case("deliveries of no webhook", DELIVERIES.format(ID.format(99)), expect=404, by="python"),
]
EMPTY = [
    Case("no webhooks", ROOT, check=lambda body: body == []),
    Case("no connectors", CONFIGS, check=lambda body: body["items"] == []),
]
