"""Design management: the distribution matrix of a project."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

RULE = "oe_design_dist_rule"
TABLES = [RULE]
ROOT = "/api/v1/design-management/projects/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
LIST = ROOT + "{shared}/distribution-rules"


async def seed(world: World) -> None:
    async def rule(at: int, project: str = "shared", **values: object) -> None:
        row = {
            "project_id": world.projects[project],
            "discipline_codes": json.dumps(["ARC", "Tragwerk – Süd"]),
            "form_codes": "[]",
            "phase_codes": "[]",
            "wbs_node_ids": "[]",
            "purpose": "",
            "format": "pdf",
            "copies_paper": at,
            "ack_required": bool(at % 2),
            "active": True,
            "created_at": START + timedelta(minutes=at, microseconds=at % 2 * 1200),
            "updated_at": START,
            **values,
        }
        await world.add(RULE, **row)

    await rule(2, min_suitability="S2", purpose="construction", format="both")
    await rule(1, recipient_role_id="7c2e0000-0000-4000-8014-000000000001")
    await rule(3, "foreign")


CASES = [
    Case("rules in the order written", LIST, check=lambda body: body["total"] == 2 and body["limit"] == 2),
    Case("rules, German", LIST, headers={"Accept-Language": "de"}),
    Case("rules of a foreign project", ROOT + "{foreign}/distribution-rules", who="stranger", expect=404),
    Case("rules, no sign-in", LIST, who=None, expect=401),
    Case("rules, a role without the permission", LIST, who="nobody", expect=403),
]
EMPTY = []
