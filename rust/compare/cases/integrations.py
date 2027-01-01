"""Integrations: a person's own webhooks, their deliveries and the connectors."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, Reader, World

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
            id=ID.format(20 + minutes),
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
            id=ID.format(10 + minutes),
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
    await held_by_manager(world)


CONFIGS = "/api/v1/integrations/configs/"
DELIVERIES = ROOT + "{}/deliveries/"
CONNECTOR, HOOK, AGAIN = CONFIGS + "{config_id}", ROOT + "{webhook_id}", ROOT + "deliveries/{delivery_id}/redeliver/"
#: The manager's own rows: only a manager may change one, and nobody those of somebody else.
SWITCHED, FILLED, HELD, LOST = (ID.format(i) for i in range(30, 34))
BASE = {ROOT + "{webhook_id}/deliveries/": DELIVERIES.format(SIGNED)}
BASE |= {f"{method} {CONNECTOR}": CONFIGS + HELD for method in ("PATCH", "DELETE")}
BASE |= {f"{method} {HOOK}": ROOT + SWITCHED for method in ("PATCH", "DELETE")}
BASE["POST " + AGAIN] = ROOT + f"deliveries/{LOST}/redeliver/"
READERS = {ROOT + "{webhook_id}/deliveries/": Reader(("ann",), refused=404, admin=False)}
READERS |= {
    route: Reader(("manager",), refused=404, admin=False)
    for route in BASE
    if route.startswith(("PATCH", "DELETE", "POST"))
}


async def held_by_manager(world: World) -> None:
    """Two webhooks, a connector and deliveries of the manager."""
    at = {"created_at": START, "updated_at": START, "user_id": world.people["manager"], "project_id": None}
    for id, active, failures in ((SWITCHED, False, 1), (FILLED, True, 0)):
        await world.add(
            "oe_integrations_webhook",
            id=id,
            name="Büro 1",
            url="https://example.invalid/hook",
            secret="s3cret",
            events='["nothing.happens"]',
            is_active=active,
            failure_count=failures,
            metadata="{}",
            **at,
        )
    await world.add(
        "oe_integrations_config",
        id=HELD,
        integration_type="slack",
        name="Büro 0",
        config=json.dumps({"webhook_url": "https://example.invalid/s", "channel": "bau"}),
        events='["nothing.happens"]',
        is_active=True,
        metadata="{}",
        **at,
    )
    for id, status in ((ID.format(34), "delivered"), (ID.format(35), "retrying"), (LOST, "dead")):
        await world.fill(
            "oe_integrations_delivery", id=id, webhook_id=FILLED, event_type="boq.created", attempt=2, status=status,
            last_error="timeout", payload='{"name": "Büro"}', created_at=START, updated_at=START,
        )  # fmt: skip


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

# ── Writes ───────────────────────────────────────────────────────────────

SLACK, THEIRS = HELD, ID.format(12)
DEAD, PENDING = LOST, ID.format(23)
_CONFIG, _HOOK = "oe_integrations_config", "oe_integrations_webhook"
_REDELIVER = ROOT + "deliveries/{}/redeliver/"


def change(
    name: str, method: str, path: str, leaves: dict[str, int], body: object = None, expect: int = 200, **how: object
) -> Case:
    return Case(name, path, method=method, body=body, leaves=leaves, expect=expect, **how)


def stays(name: str, method: str, path: str, body: object = None, expect: int = 404, **how: object) -> Case:
    return change(name, method, path, {}, body, expect, by="python", **how)


CASES += [
    change(
        "connector renamed and switched off",
        "PATCH",
        CONFIGS + SLACK,
        {f"UPDATE {_CONFIG}": 1},
        {"name": " Baustelle ", "is_active": False, "events": ["boq.created"], "metadata": {"ort": "Köln"}},
        check=lambda body: body["name"] == "Baustelle" and body["config"]["webhook_url"] == "***REDACTED***",
    ),
    change("connector sent its own values", "PATCH", CONFIGS + SLACK, {}, {"name": "Büro 0", "is_active": True}),
    change(
        "connector given settings", "PATCH", CONFIGS + SLACK, {f"UPDATE {_CONFIG}": 1}, {"config": {"channel": "x"}}
    ),
    stays("connector of someone else renamed", "PATCH", CONFIGS + THEIRS, {"name": "x"}),
    change("connector removed", "DELETE", CONFIGS + SLACK, {f"DELETE {_CONFIG}": 1}, expect=204, again=404),
    stays("connector of someone else removed", "DELETE", CONFIGS + THEIRS),
    change(
        "webhook switched back on",
        "PATCH",
        ROOT + SWITCHED,
        {},
        {"is_active": True, "name": None, "metadata": {"ort": "Köln"}},
        check=lambda body: body["failure_count"] == 0 and body["is_active"],
    ),
    stays("webhook given an address", "PATCH", ROOT + FILLED, {"url": "https://example.invalid/new"}, 200),
    stays("webhook of someone else renamed", "PATCH", ROOT + OTHERS, {"name": "x"}),
    change(
        "webhook removed with its deliveries",
        "DELETE",
        ROOT + FILLED,
        {"DELETE oe_integrations_delivery": 3},
        expect=204,
        again=404,
    ),
    stays("webhook of someone else removed", "DELETE", ROOT + OTHERS),
    change(
        "dead delivery sent again",
        "POST",
        _REDELIVER.format(DEAD),
        {"UPDATE oe_integrations_delivery": 1},
        check=lambda body: body["status"] == "pending" and body["attempt"] == 0 and body["last_error"] == "",
    ),
    stays("delivery of someone else sent again", "POST", _REDELIVER.format(PENDING)),
]
