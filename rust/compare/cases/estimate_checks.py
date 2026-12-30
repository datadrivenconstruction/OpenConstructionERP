"""The settings of the estimate checks and how a user wants the findings shown."""

import json

from kit import Case, World

TABLES = ["oe_estchk_user_pref", "oe_estchk_settings"]
PREFERENCE = "/api/v1/estimate-checks/preference"
SETTINGS = "/api/v1/estimate-checks/settings"
STORED = {
    "min_comparables": 7,
    "warning_margin": 1,
    "comparables": None,
    "other": 1,
    "kpis": {"labour_share": {"enabled": False, "low": 12, "x": 1}, "unknown": {"enabled": True}},
}


async def seed(world: World) -> None:
    await world.add("oe_estchk_user_pref", user_id=str(world.people["ann"]), display_mode="all")
    await world.add("oe_estchk_settings", tenant_key="", settings=json.dumps(STORED))


async def odd_settings(world: World) -> None:
    await world.db.execute("UPDATE oe_estchk_settings SET settings = $1", '{"min_comparables": "7"}')


async def stored_settings(world: World) -> None:
    await world.db.execute("UPDATE oe_estchk_settings SET settings = $1", json.dumps(STORED))


def changed(body: dict) -> bool:
    return body["min_comparables"] == 7 and body["kpis"]["labour_share"] == {
        "enabled": False,
        "low": 12.0,
        "high": None,
    }


EMPTY = [
    Case("no preference stored", PREFERENCE, check=lambda body: body == {"display_mode": "badge"}),
    Case("no settings stored", SETTINGS, check=lambda body: body["min_comparables"] == 5),
]
CASES = [
    Case("a stored preference", PREFERENCE, check=lambda body: body == {"display_mode": "all"}),
    Case("nobody else's", PREFERENCE, who="ben", check=lambda body: body == {"display_mode": "badge"}),
    Case("stored settings", SETTINGS, check=changed),
    Case("settings of another shape", SETTINGS, expect=0, by="python", before=odd_settings),
    Case("stored settings again", SETTINGS, before=stored_settings, check=changed),
]


# -- put_preference ------------------------------------------------------------------------------

PREF = "oe_estchk_user_pref"
BODY = {"PUT " + PREFERENCE: {"display_mode": "issues"}}


def prefer(name: str, body: dict, who: str = "ann", expect: int = 200, **how) -> Case:
    if expect != 200:
        how.setdefault("leaves", {})
    return Case(name, PREFERENCE, method="PUT", body=body, who=who, expect=expect, **how)


CASES = [
    *CASES,
    prefer("changed", {"display_mode": "off"}, leaves={f"UPDATE {PREF}": 1}),
    prefer("the same again", {"display_mode": "all"}, leaves={}),
    prefer("a first one", {"display_mode": "issues"}, "ben", leaves={f"INSERT {PREF}": 1}),
    prefer("the default", {}, "ben", leaves={f"INSERT {PREF}": 1}),
    prefer("another mode", {"display_mode": "x"}, expect=422, by="python"),
    prefer("set twice", {"display_mode": "off"}, again=200),
    prefer("set at once", {"display_mode": "off"}, together=4),
]
