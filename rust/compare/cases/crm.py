"""Customers: the generated rows and cases, and enough deals to measure."""

from datetime import UTC, datetime, timedelta

from generated.crm import CASES as WRITTEN
from generated.crm import ROWS
from kit import Case, World, put

TABLES = [
    "oe_crm_opportunity_stage_history",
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
    for i in range(2):
        await world.add(
            "oe_crm_opportunity_stage_history",
            opportunity_id=ROWS["oe_crm_opportunity"][0]["id"],
            from_stage_id=stage if i else None,
            to_stage_id=stage,
            changed_at="2025-02-01T10:00:00" if i else None,
            duration_in_previous_seconds=3600 * i or None,
            created_at=datetime(2025, 2, 1 + i, tzinfo=UTC),
        )


def one(table: str, plural: str, view: str = "") -> list[Case]:
    path = f"/api/v1/crm/{plural}/{ROWS[table][0]['id']}{view}"
    unknown = f"/api/v1/crm/{plural}/{{nowhere}}{view}"
    cases = [Case(f"one of {plural}{view}", path)]
    return cases if view else [*cases, Case(f"no such of {plural}", unknown, expect=404, by="python")]


EMPTY = [Case(f"nothing on file: {path}", path, check=lambda body: body == []) for path in LISTS]

CASES = [
    *WRITTEN,
    *one("oe_crm_activity", "activities"),
    *one("oe_crm_opportunity", "opportunities"),
    *one("oe_crm_opportunity", "opportunities", "/history"),
    Case("largest page of deals", LISTS[2] + "?limit=200", check=lambda body: len(body) == 200),
    Case("two filters at once", LISTS[2] + "?status=open&offset=3&limit=5", check=lambda body: len(body) == 5),
    Case("accounts in order", LISTS[0], check=lambda body: [row["name"][0] for row in body] == list("01234")),
    Case("deals from the newest", LISTS[2], check=lambda body: body[0]["title"] == "4ü title shared"),
    Case("due by the end of the text order", LISTS[1] + "?due_before=~", check=lambda body: len(body) > 0),
]
