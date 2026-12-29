"""Notifications: the unread counter."""

from kit import Case, World

TABLES = ["oe_notifications_notification"]
UNREAD = "/api/v1/notifications/unread-count/"


async def seed(world: World) -> None:
    for who, unread, read in (("ann", 3, 2), ("ben", 1, 0)):
        for i in range(unread + read):
            await world.add(
                "oe_notifications_notification",
                user_id=world.people[who],
                notification_type="info",
                title_key="compare",
                is_read=i >= unread,
            )


EMPTY = [Case("nothing there", UNREAD, check=lambda body: body == {"count": 0})]
CASES = [
    Case("own notifications", UNREAD, check=lambda body: body == {"count": 3}),
    Case("another user", UNREAD, who="ben", check=lambda body: body == {"count": 1}),
    Case("an administrator sees only their own", UNREAD, who="admin", check=lambda body: body == {"count": 0}),
    Case("German by query", UNREAD + "?locale=de", headers={"Accept-Language": "fr"}),
]
