"""Notifications: the unread counter, the list and marking one as read."""

import json
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

from app.modules.notifications.localized import CATALOGUE_LOCALES
from app.modules.notifications.schemas import _LEGACY_TITLE_ALIASES
from app.modules.notifications.templates import _TYPE_TO_ICON, all_template_keys, english_template

TABLES = ["oe_notifications_notification"]
UNREAD = "/api/v1/notifications/unread-count/"
LIST = "/api/v1/notifications/"
READ = "/api/v1/notifications/{note}/read/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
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


EMPTY = [
    Case("nothing there", UNREAD, check=lambda body: body == {"count": 0}),
    Case("an empty list", LIST, check=lambda body: body == {"items": [], "total": 0, "unread_count": 0}),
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
]
