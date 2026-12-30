"""The display preference of the estimate checks."""

from kit import Case, World

TABLES = ["oe_estchk_user_pref"]
PREFERENCE = "/api/v1/estimate-checks/preference"


async def seed(world: World) -> None:
    await world.add("oe_estchk_user_pref", user_id=str(world.people["ann"]), display_mode="column")


EMPTY = [Case("no preference stored", PREFERENCE, check=lambda body: body == {"display_mode": "badge"})]
CASES = [
    Case("a stored preference", PREFERENCE, check=lambda body: body == {"display_mode": "column"}),
    Case("nobody else's", PREFERENCE, who="ben", check=lambda body: body == {"display_mode": "badge"}),
]
