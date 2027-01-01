"""Bid day: one board with its rows and quotes, and every change a person types into it."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = [
    "oe_bid_day_event",
    "oe_bid_day_snapshot",
    "oe_bid_day_quote",
    "oe_bid_day_row",
    "oe_bid_day_board",
    "oe_tendering_package",
]
API = "/api/v1/bid-day/boards/"
ID = "b1dd0000-0000-4000-8000-{:012d}"
UNKNOWN = ID.format(999)
BOARD, FROZEN, THEIRS = ID.format(1), ID.format(2), ID.format(3)
CONCRETE, STEEL, PACKAGE, EMPTY_ROW = (ID.format(i) for i in range(11, 15))
LOW, HIGH, PORTAL, ALONE = (ID.format(i) for i in range(21, 25))
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
PLUGGED = [
    {"id": "x1", "text": "crane", "status": "plugged", "plug_amount": "250.00"},
    {"id": "x2", "text": "scaffold", "status": "open", "plug_amount": "0.00"},
]


async def own_project(world: World) -> None:
    """A project of these cases, open to the same people as "shared" while they run."""
    ident = str(uuid.uuid5(uuid.NAMESPACE_URL, "bid_case"))
    await world.db.execute(
        "INSERT INTO oe_projects_project SELECT (json_populate_record(p, json_build_object('id', $1::text, "
        "'name', 'bid_case', 'fx_rates', $3::text::json))).* FROM oe_projects_project p WHERE p.id = $2",
        ident,
        world.projects["shared"],
        '[{"code": "USD", "rate": "0.90"}]',
    )
    world.projects["bid_case"] = ident
    world.objects["bid_team"] = await world.add("oe_teams_team", project_id=ident, name="compare", metadata="{}")
    await leave(world)


async def owned_by(world: World, who: str) -> None:
    await world.db.execute(
        "UPDATE oe_projects_project SET owner_id = $2 WHERE id = $1",
        world.projects["bid_case"],
        world.people[who],
    )


async def arrive(world: World) -> None:
    await owned_by(world, "ben")
    for who, user in world.people.items():
        if who not in ("lead", "clerk", "stranger"):
            await world.add("oe_teams_membership", team_id=world.objects["bid_team"], user_id=user, role="member")


async def leave(world: World) -> None:
    """Only an administrator sees the project, so the lists of the other modules stay as they are."""
    await owned_by(world, "admin")
    await world.db.execute("DELETE FROM oe_teams_membership WHERE team_id = $1", world.objects["bid_team"])


async def seed(world: World) -> None:
    await own_project(world)

    async def add(table: str, ident: str, at: int, **values: Any) -> None:
        moment = START + timedelta(minutes=at, microseconds=at * 7)
        await world.add(table, id=ident, created_at=moment, updated_at=START, **values)

    async def board(n: int, ident: str, project: str, **more: Any) -> None:
        tender = ID.format(100 + n)
        await world.fill(
            "oe_tendering_package",
            id=tender,
            project_id=world.projects[project],
            name=f"Tender {n} Δ",
            deadline="2026-06-01",
        )
        row = {"project_id": world.projects[project], "tender_id": tender, "currency": "EUR"}
        await add("oe_bid_day_board", ident, n, **{**row, **more})

    await board(1, BOARD, "bid_case", overhead_pct="8", risk_pct="2.5", profit_pct="5")
    await board(
        2, FROZEN, "bid_case", status="frozen", settings=json.dumps({"stale_days": 9000, "deviation_pct_limit": "0.5"})
    )
    await board(3, THEIRS, "foreign")

    async def row(ident: str, n: int, board_id: str, name: str, plug: str, **more: Any) -> None:
        values = {"board_id": board_id, "name": name, "plug_amount": plug, "sort_order": n}
        await add("oe_bid_day_row", ident, n, **{**values, **more})

    await row(CONCRETE, 1, BOARD, "Concrete", "10000.00", chosen_quote_id=LOW)
    await row(STEEL, 2, BOARD, "Steel", "5000.00")
    await row(PACKAGE, 3, BOARD, "Roof", "700.00", bid_package_id=ID.format(31))
    await row(EMPTY_ROW, 4, FROZEN, "Glass", "0.00")

    async def quote(ident: str, n: int, row_id: str, vendor: str, amount: str, **more: Any) -> None:
        values = {
            "row_id": row_id,
            "vendor": vendor,
            "amount": amount,
            "currency": "EUR",
            "received_at": START,
            "exclusions": "[]",
        }
        await add("oe_bid_day_quote", ident, n, **{**values, **more})

    await quote(LOW, 1, CONCRETE, "Alpha", "9000.00", exclusions=json.dumps(PLUGGED))
    await quote(HIGH, 2, CONCRETE, "Beta", "9900.00", channel="phone")
    await quote(PORTAL, 3, STEEL, "Gamma", "4800.00", source="submission", source_amount="4800.00")
    await quote(ALONE, 4, PACKAGE, "Delta", "650.00", currency="USD", fx_rate="0.9", received_at=None)
    await add(
        "oe_bid_day_event",
        ID.format(201),
        1,
        board_id=BOARD,
        user_name="Ann",
        kind="row_added",
        message="Concrete added",
        params=json.dumps({"row": "Concrete"}),
    )
    await add(
        "oe_bid_day_snapshot",
        ID.format(301),
        1,
        board_id=BOARD,
        project_id=world.projects["bid_case"],
        tender_id=ID.format(101),
        currency="EUR",
        bid_total="17000.00",
        content_sha256="0" * 64,
    )


def write(name: str, path: str, body: Any, leaves: dict | None = None, method: str = "POST", **more: Any) -> Case:
    return Case(name, path, method=method, body=body, leaves=leaves, **more)


ONE = API + BOARD
ROWS = f"{ONE}/rows"
QUOTES = f"{ROWS}/{STEEL}/quotes"
MARKUPS = f"{ONE}/markups"
LOG = {"UPDATE oe_bid_day_board": 1, "INSERT oe_bid_day_event": 1}
# The percentages are written first, the raised version after them.
MARKED = {"UPDATE oe_bid_day_board": 2, "INSERT oe_bid_day_event": 1}
ROW_SET = {"UPDATE oe_bid_day_row": 1, **LOG}
QUOTE_SET = {"UPDATE oe_bid_day_quote": 1, **LOG}
QUOTE_NEW = {"INSERT oe_bid_day_quote": 1, **ROW_SET}
NEW_QUOTE = {"vendor": " Epsilon ", "amount": "4700.005"}
GERMAN = {"Accept-Language": "de"}


def total(expected: str):
    return lambda body: body["totals"]["bid_total"] == expected


CASES = [
    Case("a board", ONE),
    Case("a board in German", ONE, headers=GERMAN),
    Case("a frozen board", API + FROZEN),
    Case("a board viewer", ONE, who="viewer"),
    Case("a board stranger", ONE, who="stranger", expect=404),
    Case("a board of somebody else", API + THEIRS, expect=404),
    Case("a board unknown", API + UNKNOWN, expect=404),
    write("add a row", ROWS, {"name": " Paint ", "plug_amount": 100}, {"INSERT oe_bid_day_row": 1, **LOG}),
    write("add a bare row", ROWS, {"name": "Paint", "kind": "material"}, {"INSERT oe_bid_day_row": 1, **LOG}),
    write("add a row, frozen", f"{API}{FROZEN}/rows", {"name": "Paint"}, expect=409),
    write("add a row without a name", ROWS, {"name": ""}, expect=422, by="python"),
    write("add a row viewer", ROWS, {"name": "Paint"}, who="viewer", expect=403),
    write("edit a row", f"{ROWS}/{STEEL}", {"name": "Rebar", "plug_amount": "5100", "rev": 1}, ROW_SET, "PATCH",
          again=409),
    write("edit nothing of a row", f"{ROWS}/{STEEL}", {}, ROW_SET, "PATCH"),
    write("edit a row, stale", f"{ROWS}/{STEEL}", {"name": "x", "rev": 7}, method="PATCH", expect=409),
    write("edit a row unknown", f"{ROWS}/{UNKNOWN}", {"name": "x"}, method="PATCH", expect=404),
    write("remove a row", f"{ROWS}/{STEEL}", None,
          {"DELETE oe_bid_day_row": 1, "DELETE oe_bid_day_quote": 1, **LOG}, "DELETE", again=404),
    write("remove a package row", f"{ROWS}/{PACKAGE}", None, method="DELETE", expect=409),
    write("remove a row stranger", f"{ROWS}/{STEEL}", None, method="DELETE", who="stranger", expect=404),
    write("choose a quote", f"{ROWS}/{STEEL}/choice", {"quote_id": PORTAL}, ROW_SET, "PUT"),
    write("choose no quote", f"{ROWS}/{CONCRETE}/choice", {"quote_id": None, "rev": 1}, ROW_SET, "PUT"),
    write("choose a quote of another row", f"{ROWS}/{STEEL}/choice", {"quote_id": LOW}, method="PUT", expect=404),
    write("choose, stale", f"{ROWS}/{STEEL}/choice", {"quote_id": PORTAL, "rev": 3}, method="PUT", expect=409),
    write("a late quote", QUOTES, dict(NEW_QUOTE), QUOTE_NEW, expect=200),
    write("a late quote with exclusions", QUOTES,
          {**NEW_QUOTE, "currency": "eur", "channel": "email", "note": "n", "received_at": "2026-05-07T10:00:00Z",
           "exclusions": [{"text": "lift", "status": "plugged", "plug_amount": "12.5"}, {"id": "k"}]}, QUOTE_NEW),
    write("a late quote in another currency", QUOTES, {**NEW_QUOTE, "currency": "XTS"}, by="python", expect=422),
    write("a late quote in a currency the project has a rate for", QUOTES, {**NEW_QUOTE, "currency": "usd"}, QUOTE_NEW),
    write("edit a quote into a currency of the project", f"{ONE}/quotes/{HIGH}", {"currency": "USD", "rev": 1},
          QUOTE_SET, "PATCH"),
    write("a late quote without an amount", QUOTES, {"vendor": "x"}, expect=422, by="python"),
    write("a late quote, unknown row", f"{ROWS}/{UNKNOWN}/quotes", dict(NEW_QUOTE), expect=404),
    write("edit a quote", f"{ONE}/quotes/{HIGH}", {"vendor": "Beta AG", "amount": "8000", "rev": 1}, QUOTE_SET,
          "PATCH", again=409),
    write("edit a quote, only a note", f"{ONE}/quotes/{LOW}", {"note": "ok", "exclusions": []}, QUOTE_SET, "PATCH"),
    write("edit a quote unknown", f"{ONE}/quotes/{UNKNOWN}", {"note": "x"}, method="PATCH", expect=404),
    write("remove a quote", f"{ONE}/quotes/{LOW}", None,
          {"DELETE oe_bid_day_quote": 1, **ROW_SET}, "DELETE", again=404),
    write("remove a portal quote", f"{ONE}/quotes/{PORTAL}", None, method="DELETE", expect=409),
    write("markups", MARKUPS, {"overhead_pct": "10", "risk_pct": "2.50", "profit_pct": 120, "stale_days": 14,
          "deviation_pct_limit": "3.5", "rev": 1}, MARKED, "PATCH", again=409),
    write("markups of nothing", MARKUPS, {}, MARKED, "PATCH"),
    write("markups out of range", MARKUPS, {"risk_pct": "1001"}, method="PATCH", expect=422, by="python"),
    write("markups stranger", MARKUPS, {}, method="PATCH", who="stranger", expect=404),
    write("reopen", f"{API}{FROZEN}/reopen", None, LOG, who="admin", again=200),
    write("reopen an open board", f"{ONE}/reopen", None, who="admin"),
    write("reopen viewer", f"{API}{FROZEN}/reopen", None, who="viewer", expect=403),
]
# Python writes the new currency of a quote before its rate.
IN_STEPS = {"PATCH /api/v1/bid-day/boards/{board_id}/quotes/{quote_id}"}
EMPTY: list[Case] = []

# Python changes the row once for what was sent and once for what follows from it.
IN_STEPS = {
    "PATCH /api/v1/bid-day/boards/{board_id}/quotes/{quote_id}",
    "POST /api/v1/bid-day/boards/{board_id}/reopen",
}
