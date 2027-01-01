"""Bid or no bid: the ledger of a project."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_bid_no_bid_event", "oe_bid_no_bid_scorecard", "oe_win_loss_entry"]
TENDER, ENTRY, CHANCE = "oe_tendering_package", "oe_win_loss_entry", "oe_crm_opportunity"
APART = "6b1d0000-0000-4000-8000-000000000002"
BROKEN = "6b1d0000-0000-4000-8000-000000000003"
LEDGER = "/api/v1/bid-no-bid/ledger?project_id="
START = datetime(2026, 2, 3, 4, 5, 6, 70000, tzinfo=UTC)
FULL = {"client": 4, "capacity": 3, "risk": 5, "margin": 2, "competition": 1}


async def seed(world: World) -> None:
    """Everything hangs on tenders, which belong to other cases, and is added in `arrive`."""


async def chance(world: World, status: str, project: str | None) -> str:
    return await world.fill(CHANCE, title="bid ledger", status=status, project_id=project, **world.objects["_crm"])


async def card(world: World, project: str, at: int, tender: str | None = None, **values: Any) -> None:
    tender = tender or await world.fill(TENDER, project_id=project, name=f"Los {at} Größe")
    outcome = values.pop("outcome", None)
    if outcome:
        await world.fill(ENTRY, project_id=project, tender_id=tender, title="bid ledger", outcome=outcome)
    row = {"weights": {}, "scores": FULL, "threshold": 60, "decision": "", "decision_reason": "", **values}
    row |= {name: json.dumps(row[name]) for name in ("weights", "scores")}
    await world.add(
        "oe_bid_no_bid_scorecard", project_id=project, tender_id=tender, notes="{}", version=1,
        created_at=START + timedelta(minutes=at), **row,
    )  # fmt: skip


ROOT = "/api/v1/bid-no-bid"
PLACES = ("own", "shared", "company", "foreign", "archived")


def tender_of(number: int) -> str:
    return f"6b1d0000-0000-4000-8000-0000000001{number:02d}"


def card_of(number: int) -> str:
    return f"6b1d0000-0000-4000-8000-0000000002{number:02d}"


async def scorecard(world: World, project: str, number: int, **values: Any) -> None:
    """A card with a known id on a tender with a known id, for the routes of one card."""
    await world.fill(TENDER, id=tender_of(number), project_id=project, name=f"bid card {number}")
    row = {"weights": {}, "scores": FULL, "notes": {}, "decision": "", "decision_reason": "", **values}
    row |= {name: json.dumps(row[name]) for name in ("weights", "scores", "notes")}
    await world.add(
        "oe_bid_no_bid_scorecard", id=card_of(number), project_id=project, tender_id=tender_of(number),
        threshold=60, version=3, created_at=START + timedelta(seconds=number), **row,
    )  # fmt: skip


async def writable(world: World) -> None:
    bid = {"decision": "bid", "decided_at": START}
    for number, place in enumerate(PLACES):
        await scorecard(world, world.projects[place], number)
        world.objects[f"card_id_{place}"] = card_of(number)
        world.objects[f"tender_id_{place}"] = tender_of(number)
        # An outcome needs a decision to bid.
        await scorecard(world, world.projects[place], 30 + number, **bid)
        world.objects[f"bid_card_id_{place}"] = card_of(30 + number)
    shared = world.projects["shared"]
    await scorecard(
        world, shared, 10, scores={**FULL, "risk": 1, "client": None}, notes={"margin": "dünn", "risk": " "}
    )
    await scorecard(world, shared, 11, **bid)
    await scorecard(world, shared, 12, **bid)
    await world.fill(ENTRY, project_id=shared, tender_id=tender_of(12), title="bid card", outcome="won", version=2)
    await world.fill("oe_tendering_package", id=tender_of(20), project_id=shared, name="bid card without a card")


async def arrive(world: World) -> None:
    await writable(world)
    await world.project_apart(APART)
    apart = world.objects["shared"]
    account = await world.fill("oe_crm_account", name="bid ledger")
    stage = await world.fill("oe_crm_pipeline_stage", name="bid ledger", code="bid ledger")
    world.objects["_crm"] = {"account_id": account, "stage_id": stage}  # type: ignore[assignment]
    bid = {"decision": "bid", "decision_reason": "Kapazität frei", "decided_at": START}
    await card(world, apart, 1, outcome="won", **bid)
    await card(world, apart, 2, outcome="lost", **bid, opportunity_id=await chance(world, "won", apart))
    await card(world, apart, 3, outcome="pending", **bid, opportunity_id=await chance(world, "won", None))
    await card(world, apart, 4, **bid, opportunity_id=await chance(world, "lost", world.projects["foreign"]))
    await card(world, apart, 5, outcome="withdrawn", **bid)
    await card(world, apart, 6, decision="no_bid", threshold=61, opportunity_id=await chance(world, "won", apart))
    await card(world, apart, 7, threshold=62)
    await card(world, apart, 8, scores={**FULL, "risk": None})
    await card(world, apart, 9, scores={**FULL, "risk": 3.0})
    await card(world, apart, 10, scores={**FULL, "risk": " 3 "}, weights={"client": "7", "margin": True, "risk": -4})
    await card(world, apart, 11, weights=dict.fromkeys(FULL, 0))
    await card(world, apart, 12, weights={"client": 1, "capacity": 1, "risk": 1, "margin": 0, "competition": 0})
    # A project of its own with a card whose tender is gone.
    await world.db.execute(
        "INSERT INTO oe_projects_project SELECT (jsonb_populate_record(p, jsonb_build_object('id', $1::text))).* "
        "FROM oe_projects_project p WHERE p.id::text = $2",
        BROKEN,
        apart,
    )
    await card(world, BROKEN, 1, tender="6b1d0000-0000-4000-8000-000000000009")


async def leave(world: World) -> None:
    world.objects.pop("_crm", None)
    for table, column in (("oe_win_loss_entry", "tender_id"), ("oe_bid_no_bid_scorecard", "tender_id"), (TENDER, "id")):
        await world.db.execute(f"DELETE FROM {table} WHERE {column}::text LIKE '6b1d0000-0000-4000-8000-0000000001%'")
    for table, column in (
        (CHANCE, "title"), ("oe_crm_pipeline_stage", "name"), ("oe_crm_account", "name"),
    ):  # fmt: skip
        await world.db.execute(f"DELETE FROM {table} WHERE {column} = 'bid ledger'")
    await world.db.execute(
        "DELETE FROM oe_bid_no_bid_scorecard WHERE project_id::text = ANY($1::text[])", [APART, BROKEN]
    )
    await world.db.execute("DELETE FROM oe_projects_project WHERE id::text = $1", BROKEN)
    await world.clear_apart(APART, ENTRY, TENDER)


def outcomes(body: dict[str, Any]) -> bool:
    summary = body["summary"]
    found = [(row["outcome"], row["outcome_source"]) for row in reversed(body["rows"])][:6]
    ledger = [("won", "ledger"), ("lost", "ledger"), ("won", "crm"), ("", ""), ("withdrawn", "ledger"), ("", "")]
    return found == ledger and (summary["won"], summary["lost"], summary["win_rate_pct"]) == (2, 1, "66.7")


EMPTY: list[Case] = []
CASES = [
    Case("the ledger of a project", LEDGER + "{shared}", check=outcomes),
    Case("a project with two cards", LEDGER + "{own}", who="lead", check=lambda body: len(body["rows"]) == 2),
    Case("a card whose tender is gone", LEDGER + BROKEN, who="admin", expect=404),
    Case("the ledger of a foreign project", LEDGER + "{foreign}", who="stranger", expect=404),
]

CARD = ROOT + "/scorecards/{card_id}"
TENDERS = ROOT + "/tenders/{tender_id}/scorecard"
CHANGE, DECIDE, ENDING = "PATCH " + CARD, "POST " + CARD + "/decision", "PUT " + CARD + "/outcome"
RECORDS = {"GET " + TENDERS: True, CHANGE: True, DECIDE: True, ENDING: "bid_card_id"}
BASE = {
    "GET " + TENDERS: TENDERS.replace("{tender_id}", "{tender_id_shared}"),
    CHANGE: CARD.replace("{card_id}", "{card_id_shared}"),
    DECIDE: CARD.replace("{card_id}", "{card_id_shared}") + "/decision",
    ENDING: CARD.replace("{card_id}", card_of(11)) + "/outcome",
}
BODY = {CHANGE: {"threshold": 70}, DECIDE: {"decision": "bid"}, ENDING: {"outcome": "lost", "note": "Preis"}}
NOTHING_NEW = {"UPDATE oe_bid_no_bid_scorecard": 1, "INSERT oe_bid_no_bid_event": 1}
TAKEN_BACK = NOTHING_NEW | {"UPDATE oe_bid_no_bid_scorecard": 2}
ENTERED = NOTHING_NEW | {"INSERT oe_win_loss_entry": 1}


def change(name: str, number: int, body: Any, **how: Any) -> Case:
    how.setdefault("leaves", NOTHING_NEW if how.get("expect", 200) == 200 else {})
    return Case(f"change {name}", f"{ROOT}/scorecards/{card_of(number)}", method="PATCH", body=body, **how)


def decide(name: str, number: int, body: Any, **how: Any) -> Case:
    how.setdefault("leaves", NOTHING_NEW if how.get("expect", 200) == 200 else {})
    return Case(f"decision {name}", f"{ROOT}/scorecards/{card_of(number)}/decision", method="POST", body=body, **how)


def ending(name: str, number: int, body: Any, **how: Any) -> Case:
    how.setdefault("leaves", NOTHING_NEW if how.get("expect", 200) == 200 else {})
    return Case(f"outcome {name}", f"{ROOT}/scorecards/{card_of(number)}/outcome", method="PUT", body=body, **how)


CASES += [
    Case("the card of a tender", TENDERS.replace("{tender_id}", "{tender_id_shared}")),
    Case("a card with gaps and a low rating", f"{ROOT}/tenders/{tender_of(10)}/scorecard"),
    Case("a card with its outcome", f"{ROOT}/tenders/{tender_of(12)}/scorecard", headers={"Accept-Language": "de"}),
    # Python is asked first and makes the card, so Rust finds it.
    Case("the first opening of a card", f"{ROOT}/tenders/{tender_of(20)}/scorecard"),
    change(
        "everything",
        1,
        {
            "weights": {"margin": 30, "client": 15},
            "scores": {"risk": 1, "client": None},
            "notes": {"risk": " knapp ", "client": "neu"},
            "threshold": 75,
            "version": 3,
        },
    ),  # fmt: skip
    change("notes over stored ones", 10, {"notes": {"competition": "viele", "risk": "x"}}),
    change("nothing", 1, {}, leaves={}),
    change("the same threshold", 1, {"threshold": 60, "opportunity_id": None}, leaves={}),
    change("the same ratings again", 1, {"scores": {}}),
    change("an unknown opportunity", 1, {"opportunity_id": APART}, expect=404),
    change("a stale version", 1, {"threshold": 70, "version": 2}, expect=409, by="python"),
    change("a weight too high", 1, {"weights": {"client": 101}}, expect=422, by="python"),
    change("an unknown criterion", 1, {"notes": {"weather": "x"}}, expect=422, by="python"),
    decide("to bid", 1, {"decision": "bid", "version": 3}),
    decide("against the score with a reason", 1, {"decision": "no_bid", "reason": " keine Leute "}, leaves=TAKEN_BACK),
    decide(
        "that drops an outcome",
        12,
        {"decision": "no_bid", "reason": "zurück"},
        leaves=TAKEN_BACK | {"UPDATE oe_win_loss_entry": 1},
    ),  # fmt: skip
    decide("changed with no entry", 11, {"decision": "bid"}),
    decide("against the score without a reason", 1, {"decision": "no_bid"}, expect=409, by="python"),
    decide("with a gap", 10, {"decision": "bid"}, expect=409, by="python"),
    decide("that is neither", 1, {"decision": "maybe"}, expect=422, by="python"),
    ending("lost, a new entry", 11, {"outcome": "lost", "note": " Preis "}, leaves=ENTERED),
    ending("cleared, a new entry", 11, {"outcome": ""}, leaves=ENTERED),
    ending(
        "over a stored one",
        12,
        {"outcome": "withdrawn", "version": 3},
        leaves=NOTHING_NEW | {"UPDATE oe_win_loss_entry": 1},
    ),  # fmt: skip
    ending("of a tender not bid for", 1, {"outcome": "won"}, expect=409, by="python"),
    ending("that is none", 11, {"outcome": "maybe"}, expect=422, by="python"),
]
