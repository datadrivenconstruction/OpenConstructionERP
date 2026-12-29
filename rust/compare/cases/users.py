"""Users: sidebar preferences."""

import json

from kit import Case, World

TABLES: list[str] = []
SIDEBAR = "/api/v1/users/me/sidebar-preferences/"


async def seed(world: World) -> None:
    stored = {
        "ann": ["boq", " ", "", 5, None, " spaced ", "ümlaut"],
        "ben": ["schedule"],
        "viewer": None,
        "manager": "boq",
    }
    for who, hidden in stored.items():
        await world.db.execute(
            "UPDATE oe_users_user SET metadata = $2 WHERE id = $1",
            world.people[who],
            json.dumps({"sidebar_hidden_modules": hidden}),
        )


def hidden(*names: str):  # noqa: ANN201
    return lambda body: body == {"hidden_modules": list(names)}


EMPTY = [Case("never customised", SIDEBAR, check=hidden())]
CASES = [
    Case("own preferences", SIDEBAR, check=hidden("boq", " spaced ", "ümlaut")),
    Case("another user", SIDEBAR, who="ben", check=hidden("schedule")),
    Case("null in the record", SIDEBAR, who="viewer", check=hidden()),
    Case("text in the record", SIDEBAR, who="manager", check=hidden()),
]
