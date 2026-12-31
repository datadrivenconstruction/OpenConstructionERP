"""Bid or no bid: the ledger of a project."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_bid_no_bid_event", "oe_bid_no_bid_scorecard"]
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


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    apart = world.objects["shared"]
    account = await world.fill("oe_crm_account", name="bid ledger")
    pipeline = await world.fill("oe_crm_pipeline", name="bid ledger")
    stage = await world.fill("oe_crm_pipeline_stage", name="bid ledger", pipeline_id=pipeline)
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
    for table, column in (
        (CHANCE, "title"), ("oe_crm_pipeline_stage", "name"), ("oe_crm_pipeline", "name"), ("oe_crm_account", "name"),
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
    Case("a project without cards", LEDGER + "{own}", who="lead", check=lambda body: body["rows"] == []),
    Case("a card whose tender is gone", LEDGER + BROKEN, who="admin", expect=404),
    Case("the ledger of a foreign project", LEDGER + "{foreign}", who="stranger", expect=404),
]
