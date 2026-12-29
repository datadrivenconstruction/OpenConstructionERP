"""Users: sidebar preferences."""

import json

from kit import Case, World

TABLES: list[str] = []
#: Long enough for the answer to be compressed on request.
LONG = [f"module_{i}" for i in range(120)]
SIDEBAR = "/api/v1/users/me/sidebar-preferences/"


async def seed(world: World) -> None:
    stored = {
        "ann": ["boq", " ", "", 5, None, " spaced ", "ümlaut"],
        "ben": ["schedule"],
        "viewer": None,
        "manager": "boq",
        "admin": LONG,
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
    Case("a long answer", SIDEBAR, who="admin", check=hidden(*LONG)),
    Case("a long answer, compressed", SIDEBAR, who="admin", check=hidden(*LONG), headers={"Accept-Encoding": "gzip"}),
]
