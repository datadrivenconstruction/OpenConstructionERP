"""Notifications: the counter, the list, marking one as read, the preferences and the digest settings."""

import json
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

from app.modules.notifications.localized import CATALOGUE_LOCALES
from app.modules.notifications.schemas import _LEGACY_TITLE_ALIASES
from app.modules.notifications.service import KNOWN_EVENT_TYPES
from app.modules.notifications.templates import _TYPE_TO_ICON, all_template_keys, english_template

TABLES = [
    "oe_notifications_notification",
    "oe_notification_preference",
    "oe_notification_digest_setting",
    "oe_notification_project_digest",
    "oe_integrations_config",
]
#: The digest of Python writes here from time to time.
RESTLESS = ["oe_notification_digest_setting", "oe_notification_project_digest"]
UNREAD = "/api/v1/notifications/unread-count/"
LIST = "/api/v1/notifications/"
PREFERENCES = "/api/v1/notifications/preferences/"
EVENT_TYPES = "/api/v1/notifications/event-types/"
DIGEST = "/api/v1/notifications/digest/settings/"
PROJECT_DIGEST = "/api/v1/notifications/digest/projects/"
READ = "/api/v1/notifications/{note}/read/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
#: A digest sent in the past is due, and the Python server would send it in the middle of the comparison.
SENT = datetime(2099, 5, 6, 7, 8, 9, tzinfo=UTC)
#: Every key Python can write, and one it does not know. The list holds 100 at a time.
KEYS = [*all_template_keys(), *_LEGACY_TITLE_ALIASES, "compare.unknown", ""]
KINDS = [*_TYPE_TO_ICON, "compare_unknown", ""]
#: Fills every placeholder there is, with a value of each kind.
VALUES: dict[str, Any] = {}


def _fill_values() -> None:
    names = sorted(
        {name for key in all_template_keys() for name in re.findall(r"{(\w+)}", english_template(key) or "")}
    )
    for i, name in enumerate(names):
        VALUES[name] = ["Tür Süd", 7, "Смета «Б»", True, None, '"quoted" \\ {x}\n'][i % 6]


_fill_values()


async def notify(world: World, who: str, at: int, **values: Any) -> str:
    row = {
        "user_id": world.people[who],
        "notification_type": "info",
        "title_key": "compare",
        "is_read": False,
        "created_at": START + timedelta(seconds=at, microseconds=at % 3 * 1200),
        "body_context": "{}",
        "metadata": "{}",
        **values,
    }
    return await world.add("oe_notifications_notification", **row)


async def seed(world: World) -> None:
    for who, unread, read in (("ann", 3, 2), ("ben", 1, 0)):
        for i in range(unread + read):
            note = await notify(
                world,
                who,
                i,
                title_key="notifications.boq.created.title",
                body_key="notifications.boq.created.body",
                body_context=json.dumps({"boq_name": "Rohbau Süd", "zz": 1, "a": [1, {"b": None}]}),
                metadata=json.dumps({"longer": "x", "b": 2}),
                is_read=i >= unread,
                read_at=START if i >= unread else None,
                entity_type="boq",
                entity_id="compare-1",
                action_url="/boq?id=1&x=ü",
            )
            if who == "ann":
                world.objects.setdefault("read_note" if i >= unread else "note", note)
    for i, key in enumerate(KEYS):
        await notify(
            world,
            "manager",
            i,
            title_key=key,
            body_key=key,
            notification_type=KINDS[i % len(KINDS)],
            # Every fifth lacks its values, so the text stays unfilled.
            body_context=json.dumps({"other": 1} if i % 5 == 4 else VALUES),
        )

    await seed_settings(world)


async def seed_settings(world: World) -> None:
    for i, (event, channel) in enumerate(
        (("rfi.created", "inapp"), ("rfi.created", "email"), ("compare.ü", "webhook"))
    ):
        await world.add(
            "oe_notification_preference",
            user_id=world.people["ann"],
            event_type=event,
            channel=channel,
            enabled=i != 1,
            digest=("realtime", "hourly", "daily")[i],
            created_at=START + timedelta(microseconds=i * 1200),
        )
    await world.add(
        "oe_notification_preference", user_id=world.people["ben"], event_type="a", channel="inapp", enabled=True
    )
    await world.add(
        "oe_notification_digest_setting",
        user_id=world.people["ann"],
        enabled=True,
        frequency="hourly",
        channels=json.dumps(["telegram", "email"]),
        send_hour=0,
        quiet_start=22,
        quiet_end=0,
        timezone="Asia/Kolkata",
        locale="de",
        ai_summary=True,
        project_ids=json.dumps([world.projects["shared"], world.projects["own"]]),
        unsubscribe_token="ann",
        last_sent_at=SENT + timedelta(microseconds=120),
    )
    await world.add(
        "oe_notification_digest_setting",
        user_id=world.people["ben"],
        channels="[]",
        project_ids="[]",
        unsubscribe_token="ben",
        last_sent_at=SENT,
    )
    await world.db.execute(
        "UPDATE oe_users_user SET timezone = 'Europe/Berlin', locale = 'fr' WHERE id = $1", world.people["viewer"]
    )
    for i, (project, kind, active) in enumerate(
        (("own", "slack", True), ("own", "teams", False), ("own", "email", True), ("shared", "whatsapp", True))
    ):
        connector = await world.add(
            "oe_integrations_config",
            user_id=world.people["ben"],
            project_id=world.projects[project],
            integration_type=kind,
            name=f"Baustelle Süd {i}",
            config='{"webhook_url": "https://compare.test"}',
            is_active=active,
        )
        if i == 0:
            await world.add(
                "oe_notification_project_digest",
                project_id=world.projects["own"],
                enabled=True,
                frequency="hourly",
                send_hour=23,
                quiet_start=0,
                timezone="Europe/Berlin",
                locale="de",
                ai_summary=True,
                integration_ids=json.dumps([connector, "gone"]),
                last_sent_at=SENT,
            )


def digest_row(who: str, **values: Any) -> Callable[[World], Awaitable[None]]:
    async def change(world: World) -> None:
        for name, value in values.items():
            await world.db.execute(
                f"UPDATE oe_notification_digest_setting SET {name} = $2 WHERE user_id = $1", world.people[who], value
            )

    return change


def reader(who: str, locale: str) -> Callable[[World], Awaitable[None]]:
    async def change(world: World) -> None:
        await world.db.execute("UPDATE oe_users_user SET locale = $2 WHERE id = $1", world.people[who], locale)

    return change


def only(who: str, **values: Any) -> Callable[[World], Awaitable[None]]:
    async def change(world: World) -> None:
        await world.db.execute("DELETE FROM oe_notifications_notification WHERE user_id = $1", world.people[who])
        await notify(world, who, 1, **values)

    return change


def counts(items: int, total: int, unread: int):  # noqa: ANN201
    return lambda body: (len(body["items"]), body["total"], body["unread_count"]) == (items, total, unread)


CHOICE = {"event_type": "compare.new", "channel": "inapp"}
CHOSEN = "INSERT oe_notification_preference"
REWRITTEN = "UPDATE oe_notification_preference"
BODY = {"POST " + PREFERENCES: CHOICE}


def choose(
    name: str,
    body: Any = None,
    expect: int = 200,
    who: str = "ann",
    leaves: Any = None,
    **rest: Any,
) -> Case:
    rest.setdefault("by", "rust" if expect == 200 else "python")
    sent = CHOICE if body is None else body
    wrote = leaves if leaves is not None else ({CHOSEN: 1} if expect == 200 else {})
    return Case(
        name,
        PREFERENCES,
        method="POST",
        body=sent,
        who=who,
        expect=expect,
        leaves=wrote,
        **rest,
    )


#: Ann has this one: enabled and in realtime.
SAVED = {"event_type": "rfi.created", "channel": "inapp"}
PREFERENCE_WRITES = [
    choose(
        "a new preference",
        check=lambda b: (b["enabled"], b["digest"]) == (True, "realtime"),
    ),
    choose(
        "a new preference with blanks around",
        {"event_type": " a.ü ", "channel": " none ", "digest": "daily "},
    ),
    choose(
        "a preference of another user is left alone",
        {"event_type": "a", "channel": "inapp", "enabled": False},
    ),
    choose("a preference switched off", {**SAVED, "enabled": False}, leaves={REWRITTEN: 1}),
    choose("a preference saved as it is", SAVED, leaves={}),
    choose(
        "a preference saved twice",
        {**SAVED, "digest": "hourly"},
        leaves={REWRITTEN: 1},
        again=200,
    ),
    choose(
        "a preference saved four times at once",
        {**SAVED, "digest": "daily"},
        leaves={REWRITTEN: 1},
        together=4,
    ),
    choose("an unknown channel", {"event_type": "a", "channel": "pigeon"}, 422),
    choose("an unknown cadence", {**SAVED, "digest": "weekly"}, 422),
    choose("a blank event", {"event_type": "  ", "channel": "email"}, 422),
    choose(
        "an event too long, German",
        {"event_type": "x" * 81, "channel": "email"},
        422,
        headers={"Accept-Language": "de"},
    ),
    choose("no token for a preference", expect=401, who=None, by="rust"),
]


EMPTY = [
    Case("nothing there", UNREAD, check=lambda body: body == {"count": 0}),
    Case("an empty list", LIST, check=lambda body: body == {"items": [], "total": 0, "unread_count": 0}),
    Case("no preferences", PREFERENCES, check=lambda body: body == []),
    Case("digest never saved", DIGEST, check=lambda body: body["channels"] == ["email"] and body["send_hour"] == 8),
    Case("project digest never saved", PROJECT_DIGEST + "{shared}/", check=lambda body: body["connectors"] == []),
]
CASES = [
    Case(
        "mark as read",
        READ,
        method="POST",
        check=lambda body: body == {"success": True},
        leaves={
            "UPDATE oe_notifications_notification": 1,
            "INSERT oe_integrations_delivery": 1,
            "UPDATE oe_integrations_delivery": 1,
        },
    ),
    Case("mark as read twice", READ.replace("note", "read_note"), method="POST", expect=404, leaves={}),
    Case("mark a note of someone else", READ, who="admin", method="POST", expect=404, leaves={}),
    Case("mark an unknown note", READ.replace("note", "nowhere"), method="POST", expect=404, leaves={}),
    Case("mark no note", READ.replace("{note}", "nothing"), method="POST", expect=0, by="python"),
    Case("own notifications", UNREAD, check=lambda body: body == {"count": 3}),
    Case("another user", UNREAD, who="ben", check=lambda body: body == {"count": 1}),
    Case("an administrator sees only their own", UNREAD, who="admin", check=lambda body: body == {"count": 0}),
    Case("German by query", UNREAD + "?locale=de", headers={"Accept-Language": "fr"}),
    Case("own list", LIST, check=counts(5, 5, 3)),
    Case("own list without the last slash", LIST.rstrip("/"), check=counts(5, 5, 3)),
    Case("list of another user", LIST, who="ben", check=counts(1, 1, 1)),
    Case("an administrator lists only their own", LIST, who="admin", check=counts(0, 0, 0)),
    Case("unread only", LIST + "?is_read=false", check=counts(3, 3, 3)),
    Case("read only", LIST + "?is_read=true", check=counts(2, 2, 3)),
    Case("a page", LIST + "?limit=2&offset=1", check=counts(2, 5, 3)),
    Case("a page after the end", LIST + "?offset=50", check=counts(0, 5, 3)),
    *(
        Case(f"list with {query}", f"{LIST}?{query}", expect=0, by="python")
        for query in ("limit=0", "limit=101", "offset=-1", "limit=x", "is_read=yes", "is_read=maybe", "is_read=")
    ),
    *(
        Case(
            f"every text, reader {locale}, from {offset}",
            f"{LIST}?limit=100&offset={offset}",
            who="manager",
            before=reader("manager", locale),
        )
        for locale in (*CATALOGUE_LOCALES, "tr-TR", "DE_at", "xx", "")
        for offset in range(0, len(KEYS), 100)
    ),
    *(
        Case(f"left to Python: {values}", LIST, who="ben", expect=0, by="python", before=only("ben", **values))
        for values in (
            {"body_context": '{"due_date_iso": "2026-10-10", "due_date_display": "x"}'},
            {"body_context": '{"amount": 12.50}'},
            {"body_context": "[]"},
            {"title_key": "notifications.boq.created.body", "body_context": '{"boq_name": ["a"]}'},
        )
    ),
    Case("own preferences", PREFERENCES, check=lambda body: len(body) == 3),
    Case("preferences of another user", PREFERENCES, who="ben", check=lambda body: len(body) == 1),
    Case("an administrator has no preferences", PREFERENCES, who="admin", check=lambda body: body == []),
    Case("every event type", EVENT_TYPES, check=lambda body: body == KNOWN_EVENT_TYPES),
    Case("every event type, German", EVENT_TYPES, headers={"Accept-Language": "de"}),
    Case("own digest", DIGEST, check=lambda body: body["channels"] == ["telegram", "email"] and body["quiet_end"] == 0),
    Case("digest to no channel", DIGEST, who="ben", check=lambda body: body["channels"] == [] and not body["enabled"]),
    Case(
        "digest never saved, with a profile",
        DIGEST,
        who="viewer",
        check=lambda body: (body["timezone"], body["profile_timezone"]) == (None, "Europe/Berlin"),
    ),
    Case(
        "saved project digest",
        PROJECT_DIGEST + "{own}/",
        who="lead",
        check=lambda body: [c["type"] for c in body["connectors"]] == ["slack"] and len(body["integration_ids"]) == 2,
    ),
    Case(
        "project digest with a connector only", PROJECT_DIGEST + "{shared}/", check=lambda b: len(b["connectors"]) == 1
    ),
    Case("digest with channels of null", DIGEST, who="ben", before=digest_row("ben", channels="null")),
    Case(
        "digest with an odd channel",
        DIGEST,
        who="ben",
        expect=0,
        by="python",
        before=digest_row("ben", channels="[]", project_ids="[7]"),
    ),
    *PREFERENCE_WRITES,
]


ALL_READ = "/api/v1/notifications/read-all/"
ONE = "/api/v1/notifications/{note}"
READ_ONE = "/api/v1/notifications/{read_note}"
MARKED = "UPDATE oe_notifications_notification"
DROPPED = "DELETE oe_notifications_notification"
HEARD = {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}
CASES += [
    Case("mark all read", ALL_READ, method="POST", who="ann", by="rust", leaves={MARKED: 3, **HEARD}, again=200),
    Case("mark all read at once", ALL_READ, method="POST", who="ann", by="rust", together=3),
    Case(
        "delete an unread note",
        ONE,
        method="DELETE",
        expect=204,
        who="ann",
        by="rust",
        leaves={DROPPED: 1, **HEARD},
        again=404,
    ),
    Case(
        "delete a read note", READ_ONE, method="DELETE", expect=204, who="ann", by="rust", leaves={DROPPED: 1, **HEARD}
    ),
    Case("delete another person's note", ONE, method="DELETE", expect=404, who="ben", leaves={}),
    Case(
        "delete an unknown note",
        "/api/v1/notifications/00000000-0000-0000-0000-000000000001",
        method="DELETE",
        expect=404,
        who="ann",
        leaves={},
    ),
    Case(
        "delete a note that is no id", "/api/v1/notifications/nope", method="DELETE", expect=400, who="ann", by="python"
    ),
    Case(
        "delete a note at once", ONE, method="DELETE", expect=204, who="ann", by="rust", together=3, statuses=(204, 404)
    ),
]
