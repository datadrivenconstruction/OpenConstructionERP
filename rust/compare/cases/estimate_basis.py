"""Basis of estimate: the classes, the documents of a project and one document."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_estimate_basis_document"]
ROOT = "/api/v1/estimate-basis/"
CLASSES = ROOT + "classes"
LIST = ROOT + "projects/{shared}"
ONE = ROOT + "documents/"
FULL, BARE, FOREIGN, ODD = (f"7d010000-0000-4000-8000-00000000000{i}" for i in range(1, 5))
UNKNOWN = "7d010000-0000-4000-8000-000000000009"
BASE = {ONE + "{document_id}": ONE + FULL}
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)


def line(name: str, category: str, **values: Any) -> dict[str, Any]:
    return {"id": name, "category": category, "text": f"Text {name}", **values}


async def seed(world: World) -> None:
    async def document(at: int, row: str, project: str = "shared", **values: Any) -> None:
        cells = {
            name: json.dumps(value) if isinstance(value, (dict, list)) else value for name, value in values.items()
        }
        plain = {"title": f"document {at}", "created_at": START + timedelta(minutes=at)}
        await world.add("oe_estimate_basis_document", id=row, project_id=world.projects[project], **{**plain, **cells})

    await document(
        1,
        FULL,
        title="Kostenbasis Süd",
        status="final",
        notes="Смета",
        inclusions=[
            line("a", "inclusion", trade_code="330", trade_label="Wände", basis="plan", more=1),
            line("b", "inclusion"),
        ],
        exclusions=[line("c", "exclusion", source="manual", enabled=False, linked_task_id=UNKNOWN)],
        assumptions=[line("d", "assumption", trade_code=None)],
        coverage={
            "present_trades": [{"code": "330", "label": "Wände", "core": True, "position_count": 2, "total": "12.50"}],
            "absent_trades": [{"code": "340", "label": "Decken"}],
            "total_positions": 3,
        },
        financials={"grand_total": "1000.05", "currency": "EUR", "markup_count": 2},
        provenance={
            "buckets": [{"source": "manual", "family": "own", "total": "1.00"}],
            "families": [{"family": "own"}],
            "suggestion": {"suggested_class": 3, "base_class": 4, "reasons": [{"code": "x"}]},
        },
        currency="EUR",
        pricing_date="2026-05-01",
        estimate_class=3,
        accuracy_low_pct="-20%",
        accuracy_high_pct="+30%",
        market_conditions="calm",
        contingency_rationale="5 %",
        budget_target={"amount": "900.00", "currency": "EUR"},
        generated_at="2026-05-06T07:08:09+00:00",
        created_by=world.people["ann"],
    )
    await document(2, BARE, created_at=START.replace(microsecond=0) + timedelta(minutes=2))
    await document(3, FOREIGN, "foreign")
    await document(4, ODD, "mine", inclusions=[line("a", "something else")])


EMPTY = [Case("no documents", LIST, check=lambda body: body["items"] == [])]
CASES = [
    Case("the classes", CLASSES, check=lambda body: len(body["items"]) == 9),
    Case(
        "documents of a project",
        LIST,
        check=lambda body: (
            [row["title"] for row in body["items"]] == ["document 2", "Kostenbasis Süd"]
            and body["items"][1]["inclusion_count"] == 2
            and body["items"][1]["grand_total"] == "1000.05"
        ),
    ),
    Case(
        "a full document",
        ONE + FULL,
        check=lambda body: body["accuracy_low_amount"] == "800.04" and body["accuracy_high_amount"] == "1300.07",
    ),
    Case("a bare document", ONE + BARE, check=lambda body: body["inclusions"] == []),
    Case("a line of an unknown kind", ONE + ODD, expect=0, by="python"),
    Case("a document of a foreign project", ONE + FOREIGN, who="stranger", expect=404, by="python"),
    Case("an unknown document", ONE + UNKNOWN, expect=404, by="python"),
    Case("an id that is none", ONE + "nothing", expect=0, by="python"),
]
