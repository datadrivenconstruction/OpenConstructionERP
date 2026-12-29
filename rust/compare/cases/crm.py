"""Customers: the generated rows and cases, and enough deals to measure."""

from datetime import UTC, datetime, timedelta

from generated.crm import CASES as WRITTEN
from generated.crm import ROWS
from kit import Case, World, put

TABLES = [
    "oe_crm_activity",
    "oe_crm_lead",
    "oe_crm_opportunity",
    "oe_crm_account",
    "oe_crm_pipeline_stage",
    "oe_crm_win_loss_reason",
]
LISTS = [f"/api/v1/crm/{name}/" for name in ("accounts", "activities", "opportunities", "win-loss-reasons")]


async def seed(world: World) -> None:
    await put(world, ROWS)
    account, stage = ROWS["oe_crm_account"][0]["id"], ROWS["oe_crm_pipeline_stage"][0]["id"]
    for i in range(300):
        moment = datetime(2025, 1, 1, tzinfo=UTC) + timedelta(minutes=i)
        await world.add(
            "oe_crm_opportunity",
            account_id=account,
            stage_id=stage,
            title=f"Deal {i:03}",
            currency="EUR",
            created_at=moment,
        )


EMPTY = [Case(f"nothing on file: {path}", path, check=lambda body: body == []) for path in LISTS]

CASES = [
    *WRITTEN,
    Case("largest page of deals", LISTS[2] + "?limit=200", check=lambda body: len(body) == 200),
    Case("two filters at once", LISTS[2] + "?status=open&offset=3&limit=5", check=lambda body: len(body) == 5),
    Case("accounts in order", LISTS[0], check=lambda body: [row["name"][0] for row in body] == list("01234")),
    Case("deals from the newest", LISTS[2], check=lambda body: body[0]["title"] == "4ü title shared"),
    Case("due by the end of the text order", LISTS[1] + "?due_before=~", check=lambda body: len(body) > 0),
]
