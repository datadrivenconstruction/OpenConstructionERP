"""Commitment release: who fills each project role."""

from datetime import UTC, datetime, timedelta

import catalogues
from kit import Case, World

TABLES = ["oe_commitment_assignment", *catalogues.TABLES]
SCHEDULES = "/api/v1/commitment-release/authority-schedules"
CHANGES = SCHEDULES + "/{}/diff"
OWN = "ca7a0001-0000-4000-8000-00000000000{}"
BASE = {SCHEDULES + "/{catalogue_id}/diff": CHANGES.format(OWN.format(1)) + "?from=1&to=2"}
ROOT = "/api/v1/commitment-release/projects"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
PATH = f"{ROOT}/{{shared}}/assignments"


async def seed(world: World) -> None:
    await catalogues.seed(world, "authority_schedule", OWN)
    rows = [
        ("shared", "site_manager", "ann", None, None, None),
        ("shared", "Project director", "ben", "ann", "2026-01-01", "2026-12-31"),
        ("shared", "site_manager", "ben", None, "2026-06-01", None),
        ("foreign", "site_manager", "clerk", None, None, None),
    ]
    for at, (project, role, user, deputy, begins, ends) in enumerate(rows):
        await world.add(
            "oe_commitment_assignment",
            project_id=world.projects[project],
            project_role=role,
            user_id=world.people[user],
            deputy_user_id=world.people[deputy] if deputy else None,
            valid_from=begins,
            valid_to=ends,
            created_at=START + timedelta(minutes=at),
        )


CASES = [
    Case("assignments", PATH, check=lambda body: body["total"] == 3 and len(body["items"]) == 3),
    Case("assignments of an own project", f"{ROOT}/{{own}}/assignments", who="lead"),
    Case("assignments of another company", f"{ROOT}/{{foreign}}/assignments", who="lead", expect=404),
    *catalogues.listed(SCHEDULES, 4),
    *catalogues.changed(CHANGES, OWN, "commitment_types", "tiers", "bands", "novelty_flags"),
    catalogues.another_kind(CHANGES, OWN),
]
EMPTY = [Case("no assignments", PATH, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 0})]
