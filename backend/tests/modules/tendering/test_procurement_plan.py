# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The procurement plan of a bill: trades out to tender, awarded, or not yet packaged.

Positions carry an ``element_key`` (own design tools) or an IFC guid in their
metadata; the plan reads neither, so both kinds of bill give the same answer.

Run:
    cd backend
    python -m pytest tests/modules/tendering/test_procurement_plan.py -q
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.validation.engine import ValidationContext
from app.modules.tendering.procurement_plan import build_plan, unpackaged_section_ids
from app.modules.tendering.validators import (
    PlanAwardWithinBudget,
    PlanEveryTradePackaged,
    PlanNoLineInTwoPackages,
)


def _pos(ordinal: str, total: str, parent: Any = None, unit: str = "m2", key: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        parent_id=parent.id if parent else None,
        ordinal=ordinal,
        description=f"Item {ordinal}",
        unit=unit,
        quantity="10",
        unit_rate="1",
        total=total,
        metadata_={"element_key": key} if key else {},
    )


def _bill(element_key: bool) -> dict[str, SimpleNamespace]:
    key = (lambda n: f"wall:{n}") if element_key else (lambda n: None)
    shell = _pos("01", "0", unit="section")
    fit = _pos("02", "0", unit="section")
    return {
        "shell": shell,
        "fit": fit,
        "a": _pos("01.010", "1000", shell, key=key("a")),
        "b": _pos("01.020", "500", shell, key=key("b")),
        "c": _pos("02.010", "2000", fit, key=key("c")),
    }


def _package(*lines: SimpleNamespace, status: str = "draft", awarded: str | None = None, **meta: Any) -> dict:
    return {
        "id": uuid.uuid4(),
        "name": "P",
        "status": status,
        "metadata": {"scope_position_ids": [str(p.id) for p in lines], **meta},
        "awarded_total": awarded,
    }


@pytest.mark.parametrize("element_key", [True, False])
def test_a_bill_without_packages_is_all_unpackaged(element_key: bool) -> None:
    bill = _bill(element_key)

    plan = build_plan(bill.values(), [])

    assert [(r["ordinal"], r["state"], r["budget"]) for r in plan["sections"]] == [
        ("01", "unpackaged", "1500.00"),
        ("02", "unpackaged", "2000.00"),
    ]
    assert plan["totals"]["unpackaged_budget"] == "3500.00"
    assert unpackaged_section_ids(plan) == [str(bill["shell"].id), str(bill["fit"].id)]


def test_states_follow_the_packages() -> None:
    bill = _bill(True)
    shell = _package(bill["a"], bill["b"], status="awarded", awarded="1400")
    fit_part = _package(bill["c"], status="collecting")

    plan = build_plan(bill.values(), [shell, fit_part])

    assert {r["ordinal"]: r["state"] for r in plan["sections"]} == {"01": "awarded", "02": "out_to_tender"}
    row = next(p for p in plan["packages"] if p["status"] == "awarded")
    assert (row["budget"], row["awarded_total"], row["delta"], row["delta_pct"]) == (
        "1500.00",
        "1400.00",
        "-100.00",
        "-6.7",
    )
    assert plan["totals"]["awarded_delta"] == "-100.00"


def test_a_package_over_part_of_a_trade_leaves_it_partial() -> None:
    bill = _bill(False)

    plan = build_plan(bill.values(), [_package(bill["a"])])

    assert next(r for r in plan["sections"] if r["ordinal"] == "01")["state"] == "partial"


def test_a_cancelled_package_covers_nothing() -> None:
    bill = _bill(True)

    plan = build_plan(bill.values(), [_package(bill["a"], bill["b"], bill["c"], status="cancelled")])

    assert {r["state"] for r in plan["sections"]} == {"unpackaged"}
    assert plan["packages"] == []


def test_a_package_without_declared_scope_covers_the_whole_bill() -> None:
    bill = _bill(True)
    whole = {"id": uuid.uuid4(), "name": "All", "status": "issued", "metadata": {}, "awarded_total": None}

    plan = build_plan(bill.values(), [whole])

    assert {r["state"] for r in plan["sections"]} == {"out_to_tender"}


def test_overlap_is_reported_unless_a_package_is_split_by_component() -> None:
    bill = _bill(True)
    one, two = _package(bill["a"]), _package(bill["a"])
    assert build_plan(bill.values(), [one, two])["overlaps"] == [str(bill["a"].id)]

    labour_only = _package(bill["a"], resource_scope={"kinds": ["labor"], "excluded": {}})
    assert build_plan(bill.values(), [one, labour_only])["overlaps"] == []


@pytest.mark.asyncio
async def test_rules() -> None:
    bill = _bill(True)
    plan = build_plan(
        bill.values(),
        [_package(bill["a"], bill["b"], status="awarded", awarded="1800"), _package(bill["a"])],
    )
    ctx = ValidationContext(data=plan)

    trades = await PlanEveryTradePackaged().validate(ctx)
    assert [r.passed for r in trades] == [True, False]
    assert (await PlanNoLineInTwoPackages().validate(ctx))[0].passed is False
    over = await PlanAwardWithinBudget().validate(ctx)
    assert [r.passed for r in over] == [False]
