"""Cases for the rate proposals and the findings on them."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from kit import Case, World

API = "/api/v1/rate-feedback/proposals"
ID = "4a7e0000-0000-4000-8000-{:012}"

TABLES = ["oe_rate_feedback_proposal"]


async def seed(world: World) -> None:
    item = ID.format(100)
    await world.add(
        "oe_costs_item", id=item, code="RF-CASE-1", description="Beton «C30»", unit="m3", rate="100.00",
        currency="EUR", source="cwicr", classification="{}", components="[]", tags="[]", region=None, is_active=True,
        metadata="{}", descriptions="{}",
    )  # fmt: skip
    # unit, suggested, variance, projects, confidence, status
    rows = [
        ("m3", "300.0000", "200.00", 2, "0.9000", "pending"),
        ("m3", "301.0000", "201.00", 0, "0.2000", "pending"),
        ("m2", "33.3333", "-66.67", 1, "0.5000", "pending"),
        ("m3", "0", None, 1, "0.3000", "pending"),
        ("m3", "101.0000", "1.00", 3, "1.0000", "accepted"),
    ]
    for at, (unit, suggested, variance, projects, confidence, status) in enumerate(rows):
        await world.add(
            "oe_rate_feedback_proposal", id=ID.format(at), cost_item_id=item, unit=unit,
            current_rate=Decimal("100"), suggested_rate=Decimal(suggested),
            variance_pct=Decimal(variance) if variance else None, project_count=projects, line_count=4,
            total_quantity=Decimal("12.5"), project_ids="[]", confidence=Decimal(confidence), status=status,
            decided_at=datetime(2026, 3, 1, tzinfo=UTC) if at == 4 else None,
        )  # fmt: skip
    own, listed = ID.format(200), ID.format(201)
    await world.add("oe_costs_catalog", id=own, name="Own rates", currency="EUR", created_by=world.people["ann"])
    await world.add(
        "oe_costs_item", id=listed, code="RF-CASE-2", description="Own", unit="m3", rate="100.00", currency="EUR",
        source="manual", classification="{}", components="[]", tags="[]", catalog_id=own, is_active=True,
        metadata="{}", descriptions="{}",
    )  # fmt: skip
    await world.add(
        "oe_rate_feedback_proposal", id=ID.format(202), cost_item_id=listed, unit="m3", current_rate=Decimal("100"),
        suggested_rate=Decimal("150"), variance_pct=Decimal("50"), project_count=1, line_count=4,
        total_quantity=Decimal("2"), project_ids="[]", confidence=Decimal("0.4"), status="rejected",
    )  # fmt: skip


def codes(*expected: str):  # noqa: ANN201
    return lambda body: (
        body["total"] == len(expected) and [row["cost_item_code"] for row in body["items"]] == list(expected)
    )


EMPTY = [Case("no proposals", f"{API}?status=all", check=lambda body: body["total"] == 0)]

CASES = [
    Case("pending", API, check=lambda body: body["total"] == 4 and body["items"][0]["warnings"] == []),
    Case("all", f"{API}?status=all", check=lambda body: body["total"] == 6),
    Case("accepted", f"{API}?status=accepted", check=lambda body: body["total"] == 1),
    Case("an item of the own catalogue", f"{API}?status=rejected", check=codes("RF-CASE-2")),
    Case("an item of somebody else's catalogue", f"{API}?status=rejected", who="ben", check=codes()),
    Case("without the items of others", f"{API}?status=all", who="ben", check=lambda body: body["total"] == 5),
    Case("an administrator reads all", f"{API}?status=all", who="admin", check=lambda body: body["total"] == 6),
    Case("a page", f"{API}?offset=1&limit=2"),
    Case("no such state", f"{API}?status=x", expect=422, by="python"),
    Case("without a sign-in", API, who=None, expect=401),
]


def _no(name: str, at: int, body: dict, expect: int = 200, **how) -> Case:  # noqa: ANN003
    return Case(name, f"{API}/{ID.format(at)}/reject", method="POST", body=body, expect=expect, **how)


_DONE = {"UPDATE oe_rate_feedback_proposal": 1}

CASES += [
    _no("reject a proposal", 0, {"note": " zu hoch «Ü» "}, who="admin", leaves=_DONE),
    _no("reject without a note", 1, {}, who="admin", leaves=_DONE),
    _no("reject with a null note", 2, {"note": None}, who="admin", leaves=_DONE),
    _no("reject a decided one", 4, {}, 409, who="admin", leaves={}, by="python"),
    _no("reject no proposal", 999, {}, 404, who="admin", leaves={}, by="python"),
    _no("reject, a note too long", 0, {"note": "x" * 1001}, 422, who="admin", by="python"),
    _no("reject, viewer", 0, {}, 403, who="viewer", leaves={}),
]
