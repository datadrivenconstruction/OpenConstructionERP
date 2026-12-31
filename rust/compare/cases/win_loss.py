"""The register of bids and its figures."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World, changed_rules

TABLES = ["oe_win_loss_entry"]
LIST = "/api/v1/win-loss/"
SUMMARY = LIST + "summary"
SOLICITATION = "7d050000-0000-4000-8000-000000000001"
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)

_MANY = """
    INSERT INTO oe_win_loss_entry (id, created_at, updated_at, title, client_name, trade, submitted_on, outcome, currency,
                                   our_price, winning_price, second_price, competitor_count, notes, metadata, project_id)
    SELECT gen_random_uuid()::text, $1::timestamptz + i * interval '1 minute', $1, 'bid ' || i, 'client ' || i % 40,
           'trade ' || i % 7, date '2025-01-01' + i % 300, (ARRAY['won', 'lost', 'pending', 'withdrawn'])[1 + i % 4], 'EUR',
           1000.25 * i, 990.10 * i, 1010.75 * i, i % 6, '', '{}', $2
      FROM generate_series(1, $3::int) AS i"""


async def seed(world: World) -> None:
    async def entry(at: int, outcome: str, price: str, /, **values: Any) -> None:
        row = {
            "title": f"entry {at}",
            "client_name": "Stadt Köln",
            "trade": "Rohbau",
            "submitted_on": date(2026, 4, at),
            "outcome": outcome,
            "currency": "EUR",
            "our_price": Decimal(price),
            "notes": "",
            "metadata": "{}",
            "created_at": START + timedelta(minutes=at),
        }
        await world.add("oe_win_loss_entry", **{**row, **values})

    async def many(project: str) -> None:
        await world.db.execute(_MANY, START, world.projects[project], min(world.scale, 3000))

    await many("mine")
    await entry(1, "won", "100000", second_price=Decimal("112345.67"), competitor_count=3)
    await entry(2, "won", "99999.9999", second_price=Decimal(90000), client_name=" Stadt Köln ")
    await entry(3, "lost", "1000000", winning_price=Decimal("999999.99"), lost_reason="price", competitor_count=0)
    await entry(4, "lost", "0", winning_price=Decimal(5), trade="")
    await entry(5, "pending", "10000000", submitted_on=None, notes="Заметка", project_id=world.projects["shared"])
    await entry(6, "won", "1500", currency="JPY", second_price=Decimal("1600.4"), competitor_count=2)
    await entry(7, "lost", "12.3456", currency="BHD", winning_price=Decimal("11.1"))
    await entry(8, "won", "77", project_id=world.projects["foreign"])
    await entry(
        9,
        "pending",
        "5",
        solicitation_id=SOLICITATION,
        metadata='{"from_solicitation": ["title", "client_name"]}',
        version=3,
    )


def titles(*wanted: str):  # noqa: ANN201
    return lambda body: [row["title"] for row in body["items"]] == list(wanted)


EMPTY = [
    Case("no entries", LIST, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 500}),
    Case("nothing to sum up", SUMMARY, check=lambda body: body["submitted"] == 0 and body["currency"] == ""),
]
CASES = [
    Case(
        "newest first",
        LIST + "?limit=7",
        check=titles("entry 9", "entry 7", "entry 6", "entry 4", "entry 3", "entry 2", "entry 1"),
    ),
    Case("of somebody without the projects", LIST, who="stranger", check=lambda body: body["total"] == 7),
    Case(
        "of the default company",
        LIST,
        who="clerk",
        check=lambda body: "entry 8" in [row["title"] for row in body["items"]],
    ),
    Case("of an administrator", LIST + "?limit=10", who="admin", check=lambda body: len(body["items"]) == 10),
    Case(
        "of one client", LIST + "?client=Stadt%20K%C3%B6ln&outcome=lost", check=titles("entry 7", "entry 4", "entry 3")
    ),
    Case("of an empty outcome", LIST + "?outcome=&limit=3"),
    Case("of an unknown outcome", LIST + "?outcome=nothing", check=titles()),
    Case("the last ones", LIST + "?limit=2&offset=1000000", check=titles()),
    Case("a page that is too long", LIST + "?limit=5001", expect=422, by="python"),
    Case("the figures", SUMMARY, check=lambda body: body["currency"] == "EUR" and body["won"] > 2),
    Case(
        "the figures of somebody without the projects",
        SUMMARY,
        who="stranger",
        check=lambda body: body["left_on_table"] == "12345.67" and body["won"] == 2 and body["lost"] == 2,
    ),
    Case("in yen", SUMMARY + "?currency=jpy", who="stranger", check=lambda body: body["left_on_table"] == "100"),
    Case("in dinar", SUMMARY + "?currency=BHD", who="stranger", check=lambda body: body["submitted"] == 1),
    Case("in a currency nobody uses", SUMMARY + "?currency=CHF", check=lambda body: body["submitted"] == 0),
    Case("in no currency", SUMMARY + "?currency=", check=lambda body: body["submitted"] == 0),
    Case("in a long currency", SUMMARY + "?currency=" + "x" * 11, expect=422, by="python"),
]
LARGE = [LIST + "?limit=5000"]


CASES += [
    Case("delete", "/api/v1/win-loss/{gone}", method="DELETE", expect=204, leaves={"DELETE oe_win_loss_entry": 1}),
    Case("delete twice", "/api/v1/win-loss/{gone}", method="DELETE", expect=204, again=404),
    Case(
        "delete, an outsider",
        "/api/v1/win-loss/{gone}",
        who="stranger",
        method="DELETE",
        expect=404,
        by="python",
        leaves={},
    ),
    Case(
        "delete an unknown one",
        "/api/v1/win-loss/7c2e0000-0000-4000-8041-000000000001",
        method="DELETE",
        expect=404,
        by="python",
    ),
]


async def arrive(world: World) -> None:
    """A row that only the delete removes, and one that no rule finds anything on."""
    project = world.projects["shared"]
    world.objects["gone"] = await world.fill("oe_win_loss_entry", project_id=project)
    world.objects["clean"] = await world.fill(
        "oe_win_loss_entry",
        project_id=project,
        title="Clean",
        outcome="pending",
        currency="EUR",
        our_price=Decimal("10.5"),
        solicitation_id=None,
        metadata="{}",
    )


async def leave(world: World) -> None:
    for name in ("gone", "clean"):
        await world.db.execute("DELETE FROM oe_win_loss_entry WHERE id = $1", world.objects[name])


ONE = "/api/v1/win-loss/{clean}"
NEW = {"title": "New bid", "our_price": "1200.50", "currency": " eur ", "submitted_on": "2026-05-01"}
INSERT, UPDATE = {"INSERT oe_win_loss_entry": 1}, {"UPDATE oe_win_loss_entry": 1}
CASES += [
    Case("one entry", ONE),
    Case("one entry, an outsider", ONE, who="stranger", expect=404, by="python"),
    Case("record a bid", LIST, method="POST", body=NEW, expect=201, leaves=INSERT),
    Case(
        "record a lost bid without the winner",
        LIST,
        method="POST",
        body={**NEW, "outcome": "lost"},
        expect=201,
        by="python",
    ),
    Case("record a bid without a price", LIST, method="POST", body={"title": "x"}, expect=422, by="python"),
    Case("change a bid", ONE, method="PATCH", body={"notes": "seen", "our_price": 11, "version": 1}, leaves=UPDATE),
    Case(
        "change a bid on an old version",
        ONE,
        method="PATCH",
        body={"notes": "x", "version": 9},
        expect=409,
        by="python",
    ),
]

CASES += changed_rules("bid_outcome", ONE)
