"""People and machines: the generated rows and cases, and certificates around today."""

from datetime import UTC, datetime, timedelta

from generated.resources import CASES as WRITTEN
from generated.resources import ROWS
from kit import Case, World, put

TABLES = [
    "oe_resources_resource_link",
    "oe_resources_certification",
    "oe_resources_skill",
    "oe_resources_resource",
]
ROOT = "/api/v1/resources/"
EXPIRING, SKILLS = ROOT + "certifications/expiring", ROOT + "skills/"
RESOURCE = ROWS["oe_resources_resource"][0]["id"]


async def seed(world: World) -> None:
    await put(world, ROWS)
    today = datetime.now(UTC)
    for i, days in enumerate((-1, 0, 1, 60, 61, 365, 366)):
        for j, status in enumerate(("valid", "revoked")):
            await world.add(
                "oe_resources_certification",
                resource_id=RESOURCE,
                cert_type=f"{status} {days}",
                valid_until=(today + timedelta(days=days)).date().isoformat(),
                status=status,
                created_at=today + timedelta(minutes=2 * i + j),
            )


def expiring(*days: int) -> object:
    return lambda body: [row["cert_type"] for row in body] == [f"valid {day}" for day in days]


EMPTY = [Case(f"nothing on file: {path}", path, check=lambda body: body == []) for path in (EXPIRING, SKILLS)]

CASES = [
    *WRITTEN,
    Case("two months ahead, both ends in", EXPIRING, check=expiring(0, 1, 60)),
    Case("one day ahead", EXPIRING + "?days=1", check=expiring(0, 1)),
    Case("a year ahead", EXPIRING + "?days=365", check=expiring(0, 1, 60, 61, 365)),
    Case("skills by code", SKILLS, check=lambda body: [row["code"][0] for row in body] == list("01234")),
]
