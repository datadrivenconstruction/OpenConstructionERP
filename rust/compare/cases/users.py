"""Users: the caller's own preferences."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import shipped
from kit import Case, World

TABLES = ["oe_users_webauthn_credential"]
#: Long enough for the answer to be compressed on request.
LONG = [f"module_{i}" for i in range(120)]
ME = "/api/v1/users/me/"
SIDEBAR, ONBOARDING, BLOCKS = ME + "sidebar-preferences/", ME + "onboarding/", ME + "info-blocks/"
MODE, PREFERENCES = ME + "view-mode/", ME + "preferences/"
PASSKEYS = ME + "mfa/passkeys/"

NO_ONBOARDING = {
    "completed": False,
    "company_type": None,
    "company_size": None,
    "enabled_modules": [],
    "interface_mode": None,
}
DONE = {
    "completed": True,
    "company_type": "general_contractor",
    "company_size": "Büro 1-10",
    "enabled_modules": ["schedule", "boq", "смета"],
    "interface_mode": "advanced",
}
FULL = {
    "sidebar_hidden_modules": ["boq", " ", "", 5, None, " spaced ", "ümlaut"],
    "onboarding": {**DONE, "finished_at": "2026-01-01"},
    "info_blocks": {"zeta": True, "b": False, " boq ": "false", "größe": 1, "a": 0, "n": None, "list": [], " ": True},
    "view_mode": "simple",
    "digit_system": "arab",
}


async def write(world: World, who: str, metadata: Any) -> None:
    await world.db.execute(
        "UPDATE oe_users_user SET metadata = $2 WHERE id = $1", world.people[who], json.dumps(metadata)
    )


def having(who: str, metadata: Any) -> Callable[[World], Awaitable[None]]:
    async def change(world: World) -> None:
        await write(world, who, metadata)

    return change


async def seed(world: World) -> None:
    await write(world, "ann", FULL)
    stored = {"ben": ["schedule"], "viewer": None, "manager": "boq"}
    for who, hidden in {**stored, "admin": LONG}.items():
        await write(world, who, {"sidebar_hidden_modules": hidden})
    await world.db.execute(
        "UPDATE oe_users_user SET timezone = 'Europe/Zürich', measurement_system = 'imperial', paper_size = 'Letter', "
        "number_format = '1''234.56', date_format = 'YYYY年MM月DD日', currency_code = 'CHF', "
        "secondary_calendar = 'hijri' WHERE id = $1",
        world.people["ann"],
    )
    for who, name, created, used in (
        ("ann", "Schlüssel «neu»", 9, None),
        ("ann", "phone", 2, datetime(2026, 5, 3, 8, 0, 0, 120, tzinfo=UTC)),
        ("ben", "of ben", 1, None),
        ("viewer", "a", 4, None),
        ("viewer", "b", 5, None),
    ):
        await world.fill(
            "oe_users_webauthn_credential",
            user_id=world.people[who],
            credential_id=f"{who}-{name}",
            name=name,
            created_at=datetime(2026, 5, created, 8, tzinfo=UTC),
            last_used_at=used,
        )


def hidden(*names: str):  # noqa: ANN201
    return lambda body: body == {"hidden_modules": list(names)}


def is_(expected: Any):  # noqa: ANN201
    return lambda body: body == expected


def odd(path: str, name: str, *values: Any) -> list[Case]:
    """Stored data of another shape: Python answers, whatever it answers."""
    return [
        Case(
            f"{name} stored as {value!r}",
            path,
            who="manager",
            expect=0,
            by="python",
            before=having("manager", {name: value}),
        )
        for value in values
    ]


async def at_once(world: World) -> None:
    sql = "UPDATE oe_users_webauthn_credential SET created_at = $2 WHERE user_id = $1"
    await world.db.execute(sql, world.people["viewer"], datetime(2026, 5, 4, 8, tzinfo=UTC))


EMPTY = [
    Case("no passkeys", PASSKEYS, check=is_({"items": [], "total": 0})),
    Case("never customised", SIDEBAR, check=hidden()),
    Case("never onboarded", ONBOARDING, check=is_(NO_ONBOARDING)),
    Case("never collapsed", BLOCKS, check=is_({"blocks": {}})),
    Case("never chosen", MODE, check=is_({"mode": None})),
    Case("defaults", PREFERENCES, check=lambda body: body["digit_system"] == "auto"),
]
CASES = [
    Case(
        "passkeys", PASSKEYS, check=lambda body: [key["name"] for key in body["items"]] == ["phone", "Schlüssel «neu»"]
    ),
    Case("passkeys of another user", PASSKEYS, who="ben", check=lambda body: body["items"][0]["name"] == "of ben"),
    Case("passkeys, none", PASSKEYS, who="stranger", check=is_({"items": [], "total": 0})),
    Case("passkeys made at the same moment", PASSKEYS, who="viewer", by="python", before=at_once),
    Case("own preferences", SIDEBAR, check=hidden("boq", " spaced ", "ümlaut")),
    Case("another user", SIDEBAR, who="ben", check=hidden("schedule")),
    Case("null in the record", SIDEBAR, who="viewer", check=hidden()),
    Case("text in the record", SIDEBAR, who="manager", check=hidden()),
    Case("a long answer", SIDEBAR, who="admin", check=hidden(*LONG)),
    Case("a long answer, compressed", SIDEBAR, who="admin", check=hidden(*LONG), headers={"Accept-Encoding": "gzip"}),
    Case("own onboarding", ONBOARDING, check=is_(DONE)),
    Case("onboarding of another user", ONBOARDING, who="ben", check=is_(NO_ONBOARDING)),
    Case(
        "onboarding with nulls",
        ONBOARDING,
        who="ben",
        before=having("ben", {"onboarding": {"company_type": None}}),
        check=is_(NO_ONBOARDING),
    ),
    *odd(
        ONBOARDING,
        "onboarding",
        None,
        "x",
        [],
        {"completed": None},
        {"completed": "true"},
        {"completed": 1},
        {"company_type": 5},
        {"enabled_modules": None},
        {"enabled_modules": ["boq", 5]},
    ),
    Case(
        "own blocks",
        BLOCKS,
        check=is_(
            {"blocks": {"zeta": True, "b": False, "boq": True, "größe": True, "a": False, "n": False, "list": False}}
        ),
    ),
    Case("blocks of another user", BLOCKS, who="ben", check=is_({"blocks": {}})),
    *(
        Case(
            f"blocks stored as {value!r}",
            BLOCKS,
            who="ben",
            before=having("ben", {"info_blocks": value}),
            check=is_({"blocks": {}}),
        )
        for value in (None, [], ["a"], "x", 5, {"  ": True})
    ),
    Case(
        "two keys that trim to one",
        BLOCKS,
        who="ben",
        before=having("ben", {"info_blocks": {"a": True, "bb": True, " a": False}}),
        check=is_({"blocks": {"a": False, "bb": True}}),
    ),
    Case(
        "long keys",
        BLOCKS,
        who="ben",
        before=having("ben", {"info_blocks": {"é" * 200: 1.5, "x" * 127 + " y": 0.0, "k" * 128: {"a": 1}}}),
        check=lambda body: {len(key) for key in body["blocks"]} == {128},
    ),
    Case(
        "too many blocks",
        BLOCKS,
        who="ben",
        before=having("ben", {"info_blocks": {f"block-{i}": i % 2 for i in range(700)}}),
        check=lambda body: len(body["blocks"]) == 500,
    ),
    Case("own mode", MODE, check=is_({"mode": "simple"})),
    Case("mode of another user", MODE, who="ben", check=is_({"mode": None})),
    Case(
        "advanced mode",
        MODE,
        who="ben",
        before=having("ben", {"view_mode": "advanced"}),
        check=is_({"mode": "advanced"}),
    ),
    *(
        Case(
            f"mode stored as {value!r}",
            MODE,
            who="ben",
            before=having("ben", {"view_mode": value}),
            check=is_({"mode": None}),
        )
        for value in (None, "Simple", ["simple"], 1, "простой")
    ),
    Case(
        "own regional preferences",
        PREFERENCES,
        check=is_(
            {
                "timezone": "Europe/Zürich",
                "measurement_system": "imperial",
                "paper_size": "Letter",
                "number_format": "1'234.56",
                "date_format": "YYYY年MM月DD日",
                "currency_code": "CHF",
                "digit_system": "arab",
                "secondary_calendar": "hijri",
            }
        ),
    ),
    Case(
        "regional preferences of another user",
        PREFERENCES,
        who="ben",
        check=lambda body: body["digit_system"] == "auto" and body["secondary_calendar"] is None,
    ),
    *(
        Case(
            f"digits stored as {value!r}",
            PREFERENCES,
            who="ben",
            before=having("ben", {"digit_system": value}),
            check=lambda body: body["digit_system"] == "auto",
        )
        for value in ("", None, 5)
    ),
    *(
        Case(f"no metadata record but an empty {value!r}", path, who="ben", before=having("ben", value))
        for value in ([], "", 0)
        for path in (SIDEBAR, ONBOARDING, BLOCKS, MODE, PREFERENCES)
    ),
    *(
        Case("without the last slash", path.rstrip("/"), expect=0, by="python")
        for path in (SIDEBAR, ONBOARDING, BLOCKS, MODE, PREFERENCES)
    ),
]
CASES += shipped.cases(
    "/api/v1/users/onboarding-presets/",
    "/api/v1/users/onboarding-presets/core/",
    "/api/v1/users/onboarding-presets/sizes/",
)
