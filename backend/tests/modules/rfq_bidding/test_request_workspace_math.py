"""The calculation behind the request workspace: what of a bill is requested, open or requested twice.

Worked example, bill of 2,000.00:

====  =====  ======  =========  ==========================================
line  qty    total   per unit   resources
====  =====  ======  =========  ==========================================
1.1   10 m3  1,000   100        concrete 1 m3 at 60, crew 2 h at 20
1.2   4 m2   400     100        roofer 1 m2 at 100 (subcontract)
1.3   50 m2  600     12         none
====  =====  ======  =========  ==========================================

An RFQ over all the concrete covers 60 of every 100 of line 1.1, so 600.00. A
package over line 1.3 covers 600.00. Together 1,200.00 of 2,000.00, 60 percent.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

from app.modules.rfq_bidding.request_workspace import (
    Bill,
    Ledger,
    RequestRef,
    build_bill,
    coverage,
    excesses,
    scale_portions,
)


def _row(ordinal: str, qty: str, total: str, unit: str = "m3", parent: str | None = None, resources=None, meta=None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        parent_id=parent,
        ordinal=ordinal,
        description=f"Line {ordinal}",
        unit=unit,
        quantity=qty,
        unit_rate="0" if Decimal(qty) == 0 else str(Decimal(total) / Decimal(qty)),
        total=total,
        cost_line_id=None,
        metadata_={"resources": resources or [], **(meta or {})},
    )


def _res(name: str, kind: str, unit: str, norm: str, rate: str) -> dict:
    return {"name": name, "type": kind, "unit": unit, "quantity": norm, "unit_rate": rate}


def _example() -> tuple[Bill, dict[str, str], dict[str, str]]:
    section = _row("1", "0", "0", unit="section")
    rows = [
        section,
        _row(
            "1.1",
            "10",
            "1000",
            parent=section.id,
            resources=[_res("Concrete", "material", "m3", "1", "60"), _res("Crew", "labor", "h", "2", "20")],
        ),
        _row("1.2", "4", "400", "m2", section.id, [_res("Roofer", "subcontractor", "m2", "1", "100")]),
        _row("1.3", "50", "600", "m2", section.id),
    ]
    bill = build_bill(rows)
    ids = {r.ordinal: str(r.id) for r in rows}
    keys = {c.name: c.key for line in bill.lines.values() for c in line.components.values()}
    return bill, ids, keys


RFQ_1 = RequestRef("rfq", "r1", "RFQ-001 Concrete", "draft")
PKG_1 = RequestRef("tender_package", "p1", "Paint", "draft")


def test_the_worked_example_is_sixty_percent_requested() -> None:
    bill, ids, keys = _example()
    ledger = Ledger()
    ledger.add(RFQ_1, ids["1.1"], keys["Concrete"], Decimal("10"))
    ledger.add(PKG_1, ids["1.3"], None, Decimal("50"))

    result = coverage(bill, ledger)

    assert (result.value_total, result.value_requested, result.percent) == (
        Decimal("2000.00"),
        Decimal("1200.00"),
        Decimal("60.0"),
    )
    assert (result.lines_total, result.lines_full, result.lines_partial, result.lines_open) == (3, 1, 1, 1)
    assert excesses(bill, ledger) == []


def test_half_a_quantity_covers_half_the_value() -> None:
    bill, ids, _ = _example()
    ledger = Ledger()
    ledger.add(RFQ_1, ids["1.3"], None, Decimal("25"))
    assert coverage(bill, ledger).value_requested == Decimal("300.00")


def test_the_whole_line_after_its_concrete_asks_for_the_concrete_twice() -> None:
    bill, ids, keys = _example()
    ledger = Ledger()
    ledger.add(RFQ_1, ids["1.1"], keys["Concrete"], Decimal("10"))
    ledger.add(PKG_1, ids["1.1"], None, Decimal("10"))

    (over,) = excesses(bill, ledger)

    assert (over.position_id, over.name, over.unit) == (ids["1.1"], "Concrete", "m3")
    assert (over.bill_quantity, over.requested_quantity) == (Decimal("10"), Decimal("20"))
    assert {r.id for r in over.requests} == {"r1", "p1"}
    # A quantity asked for twice is still covered once.
    assert coverage(bill, ledger).value_requested == Decimal("1000.00")


def test_a_split_of_one_quantity_between_two_requests_is_not_a_double_request() -> None:
    bill, ids, _ = _example()
    ledger = Ledger()
    ledger.add(RFQ_1, ids["1.3"], None, Decimal("50") / 3)
    ledger.add(PKG_1, ids["1.3"], None, Decimal("100") / 3)
    assert excesses(bill, ledger) == []
    assert coverage(bill, ledger).lines_full == 1


def test_a_line_without_a_quantity_counts_once_requested_and_twice_when_asked_again() -> None:
    row = _row("9", "0", "0", unit="h")
    row.unit_rate = "45"
    bill = build_bill([row])
    ledger = Ledger()
    ledger.add(RFQ_1, str(row.id), None, Decimal("0"))
    result = coverage(bill, ledger)
    # Nothing in the bill has a value, so the figure is a share of lines.
    assert (result.lines_full, result.percent, result.basis) == (1, Decimal("100.0"), "lines")
    ledger.add(PKG_1, str(row.id), None, Decimal("0"))
    assert len(excesses(bill, ledger)) == 1


def test_a_deduction_is_shown_but_never_requested_or_counted() -> None:
    bill = build_bill([_row("1", "10", "1000"), _row("2", "-1", "-100")])
    result = coverage(bill, Ledger())
    assert (result.lines_total, result.lines_not_counted, result.value_total) == (1, 1, Decimal("1000.00"))
    assert result.value_not_counted == Decimal("-100.00")


def test_an_edited_line_quantity_is_spread_over_its_positions() -> None:
    portions = {"a": Decimal("10"), "b": Decimal("30")}
    assert scale_portions(portions, Decimal("20")) == {"a": Decimal("5"), "b": Decimal("15")}
    assert scale_portions(portions, Decimal("40.0000")) == portions
    assert scale_portions(portions, None) == portions


def test_rows_of_a_bill_imported_flat_hang_under_the_heading_above_them() -> None:
    heading = _row("1", "0", "0", unit="section")
    line = _row("1.1", "3", "30")
    bill = build_bill([heading, line])
    assert [(n.ordinal, n.parent_id) for n in bill.nodes] == [("1", None), ("1.1", str(heading.id))]


def test_the_same_resource_twice_on_one_line_is_one_component() -> None:
    bill = build_bill(
        [
            _row(
                "1",
                "10",
                "100",
                resources=[_res("Nail", "material", "kg", "0.5", "2"), _res("Nail", "material", "kg", "0.25", "2")],
            )
        ]
    )
    (line,) = bill.lines.values()
    (component,) = line.components.values()
    assert (component.norm, component.quantity) == (Decimal("0.75"), Decimal("7.50"))
