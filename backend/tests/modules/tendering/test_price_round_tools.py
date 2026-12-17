"""T12 (file channel), reminders, section awards and drawing excerpts: the pure parts."""

from __future__ import annotations

import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from openpyxl import load_workbook

from app.modules.tendering.reminders import deadline_of, due_stage, findings, pending_recipients
from app.modules.tendering.schemas import PackageExcerpt
from app.modules.tendering.scope_excerpts import lines_outside_scope, normalise
from app.modules.tendering.section_award import section_line_ids, stamp_price_source, top_level_sections
from app.modules.tendering.workbooks import BidderLine, render_bidder_xlsx
from app.modules.tendering.xlsx_import import check_rows, parse_bidder_xlsx


def _lines():
    ids = [str(uuid4()) for _ in range(4)]
    lines = [
        BidderLine(True, "01", "Groundworks", "", Decimal("0"), ids[0]),
        BidderLine(False, "01.01", "Dig", "m3", Decimal("10"), ids[1]),
        BidderLine(False, "01.02", "Backfill", "m3", Decimal("6"), ids[2]),
        BidderLine(False, "01.03", "Haul", "m3", Decimal("4"), ids[3]),
    ]
    return lines, ids


def _priceable(lines):
    return {
        ln.position_id: SimpleNamespace(
            id=ln.position_id, ordinal=ln.ordinal, description=ln.description, quantity=str(ln.quantity), unit=ln.unit
        )
        for ln in lines
        if not ln.is_section
    }


def _render(lines):
    return render_bidder_xlsx(
        lines, project_name="P", package_name="Pkg", currency="EUR", deadline="2026-12-31", locale="en"
    )


def _fill(data: bytes, by_id: dict[str, object], *, qty=None, extra=None) -> bytes:
    """Type prices (and a changed quantity) next to the lines named by hidden id; append loose rows below."""
    wb = load_workbook(io.BytesIO(data))
    ws = wb.active
    rows = {str(ws.cell(row=r, column=8).value): r for r in range(1, ws.max_row + 1)}
    for pid, value in by_id.items():
        ws.cell(row=rows[pid], column=5, value=value)
    for pid, value in (qty or {}).items():
        ws.cell(row=rows[pid], column=4, value=value)
    for r in range(1, 12):
        if ws.cell(row=r, column=1).value == "Bidder":
            ws.cell(row=r, column=2, value="Acme Paving")
    start = ws.max_row + 2
    for offset, (ordinal, qty_value, price, pid) in enumerate(extra or []):
        ws.cell(row=start + offset, column=1, value=ordinal)
        ws.cell(row=start + offset, column=4, value=qty_value)
        ws.cell(row=start + offset, column=5, value=price)
        ws.cell(row=start + offset, column=8, value=pid)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_the_position_id_column_is_hidden_in_the_export() -> None:
    lines, _ = _lines()
    ws = load_workbook(io.BytesIO(_render(lines))).active
    assert ws.column_dimensions["H"].hidden is True


def test_export_edit_import_matches_every_line_by_hidden_id() -> None:
    lines, ids = _lines()
    sheet = parse_bidder_xlsx(_fill(_render(lines), {ids[1]: 12.5, ids[2]: "8,40", ids[3]: 30}))
    assert sheet.bidder == "Acme Paving"
    checks, prices, _notes, missing = check_rows(sheet.rows, _priceable(lines))
    assert prices == {ids[1]: Decimal("12.5"), ids[2]: Decimal("8.40"), ids[3]: Decimal("30")}
    assert missing == []
    assert all(not c.issues for c in checks)


def test_rows_with_foreign_ids_or_no_id_are_reported_not_taken() -> None:
    lines, ids = _lines()
    stranger = str(uuid4())
    data = _fill(
        _render(lines),
        {ids[1]: 10, ids[2]: 11},
        extra=[("99", 1, 7, stranger), ("98", 1, 5, None)],
    )
    checks, prices, _, missing = check_rows(parse_bidder_xlsx(data).rows, _priceable(lines))
    by_ordinal = {c.ordinal: c.issues for c in checks}
    assert by_ordinal["99"] == ["unknown_position"]
    assert by_ordinal["98"] == ["missing_id"]
    assert by_ordinal["01.03"] == ["unpriced"]
    assert set(prices) == {ids[1], ids[2]}
    assert missing == []


def test_a_line_the_sheet_leaves_out_is_named_as_missing() -> None:
    lines, ids = _lines()
    sheet = parse_bidder_xlsx(_fill(_render(lines[:3]), {ids[1]: 10, ids[2]: 11}))
    _, prices, _, missing = check_rows(sheet.rows, _priceable(lines))
    assert set(prices) == {ids[1], ids[2]}
    assert missing == ["01.03"]


def test_a_changed_quantity_or_unreadable_price_is_left_out() -> None:
    lines, ids = _lines()
    data = _fill(_render(lines), {ids[1]: 10, ids[2]: "abc", ids[3]: -3}, qty={ids[1]: 11})
    checks, prices, _, _ = check_rows(parse_bidder_xlsx(data).rows, _priceable(lines))
    by_ordinal = {c.ordinal: c.issues for c in checks}
    assert by_ordinal["01.01"] == ["quantity_changed"]
    assert by_ordinal["01.02"] == ["invalid_price"]
    assert by_ordinal["01.03"] == ["invalid_price"]
    assert prices == {}


def test_a_duplicated_row_is_taken_once() -> None:
    lines, ids = _lines()
    data = _fill(_render(lines), {ids[1]: 10}, extra=[("01.01", 10, 99, ids[1])])
    checks, prices, _, _ = check_rows(parse_bidder_xlsx(data).rows, _priceable(lines))
    assert [c.issues for c in checks if c.ordinal == "01.01"] == [[], ["duplicate_position"]]
    assert prices[ids[1]] == Decimal("10")


def test_a_non_workbook_is_refused_as_such() -> None:
    try:
        parse_bidder_xlsx(b"not a workbook")
    except ValueError as exc:
        assert str(exc) == "not_a_workbook"
    else:  # pragma: no cover
        raise AssertionError("expected ValueError")


# ── reminders ────────────────────────────────────────────────────────────────

DEADLINE = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def test_the_nearest_passed_stage_is_due_once() -> None:
    assert due_stage(DEADLINE, DEADLINE - timedelta(days=10), []) is None
    assert due_stage(DEADLINE, DEADLINE - timedelta(days=6), []) == 7
    assert due_stage(DEADLINE, DEADLINE - timedelta(days=2), []) == 3
    assert due_stage(DEADLINE, DEADLINE - timedelta(days=2), ["3"]) is None
    assert due_stage(DEADLINE, DEADLINE - timedelta(hours=5), [7, 3]) == 1


def test_no_reminder_after_the_deadline_or_without_one() -> None:
    assert due_stage(DEADLINE, DEADLINE + timedelta(minutes=1), []) is None
    assert due_stage(None, DEADLINE, []) is None


def test_a_package_deadline_reads_as_end_of_day() -> None:
    assert deadline_of(SimpleNamespace(deadline="2026-12-20", bids_due=None)) == datetime(
        2026, 12, 20, 23, 59, 59, 999999, tzinfo=UTC
    )
    assert deadline_of(SimpleNamespace(deadline=None, bids_due=date(2026, 12, 20))).day == 20
    assert deadline_of(SimpleNamespace(deadline="", bids_due=None)) is None


def test_only_invited_firms_that_have_not_answered_are_reminded() -> None:
    recipients = [
        {"id": "a", "status": "sent", "email": "a@x.test"},
        {"id": "b", "status": "sent", "email": "b@x.test"},
        {"id": "c", "status": "sent", "email": "c@x.test"},
        {"id": "d", "status": "pending", "email": "d@x.test"},
        {"id": "e", "status": "sent", "email": ""},
    ]
    invitations = [
        SimpleNamespace(recipient_id="a", submitted_at=DEADLINE, declined_at=None),
        SimpleNamespace(recipient_id="b", submitted_at=None, declined_at=DEADLINE),
        SimpleNamespace(recipient_id="c", submitted_at=None, declined_at=None),
    ]
    assert [r["id"] for r in pending_recipients(recipients, invitations)] == ["c"]


def test_a_package_without_deadline_or_recipients_is_not_remindable() -> None:
    rules = {f["rule_id"] for f in findings(SimpleNamespace(deadline=None, bids_due=None), [])}
    assert rules == {"tendering.reminder.package_has_deadline", "tendering.reminder.recipients_have_email"}


# ── awards by section ────────────────────────────────────────────────────────


def _bill():
    s1, a, b, s2, c = (uuid4() for _ in range(5))
    rows = [
        SimpleNamespace(id=s1, parent_id=None, unit="", ordinal="01"),
        SimpleNamespace(id=a, parent_id=s1, unit="m3", ordinal="01.01"),
        SimpleNamespace(id=b, parent_id=s1, unit="m3", ordinal="01.02"),
        SimpleNamespace(id=s2, parent_id=None, unit="section", ordinal="02"),
        SimpleNamespace(id=c, parent_id=s2, unit="m2", ordinal="02.01"),
    ]
    return rows, s1, a, b, s2, c


def test_a_section_award_covers_the_lines_below_it_that_the_package_holds() -> None:
    rows, s1, a, b, s2, c = _bill()
    assert sorted(section_line_ids(rows, str(s1), set())) == sorted([str(a), str(b)])
    assert section_line_ids(rows, str(s1), {str(a)}) == [str(a)]
    assert section_line_ids(rows, str(s2), set()) == [str(c)]
    assert top_level_sections(rows) == [str(s1), str(s2)]


def test_an_awarded_price_names_its_source_and_locks_the_mode() -> None:
    meta = stamp_price_source(
        {"resources": [1], "note": "x"},
        package_id="p",
        bid_id="b",
        company_name="Acme",
        awarded_at="2026-12-14T00:00:00+00:00",
        awarded_by="u",
        section_id="s",
    )
    assert meta["pricing_mode"] == "unit_price"
    assert meta["unit_price_source"] == {
        "kind": "tender_award",
        "package_id": "p",
        "bid_id": "b",
        "company_name": "Acme",
        "awarded_at": "2026-12-14T00:00:00+00:00",
        "awarded_by": "u",
        "section_id": "s",
    }
    assert meta["resources"] == [1] and meta["note"] == "x"


# ── drawing excerpts ─────────────────────────────────────────────────────────


def test_excerpts_are_merged_per_drawing_page_and_label() -> None:
    doc, p1, p2 = uuid4(), uuid4(), uuid4()
    items = [
        PackageExcerpt(document_id=doc, page=3, label="Paving", position_ids=[p1]),
        PackageExcerpt(document_id=doc, page=3, label="Paving", position_ids=[p1, p2]),
        PackageExcerpt(document_id=doc, page=4, label="Paving", position_ids=[]),
    ]
    entries = normalise(items)
    assert len(entries) == 2
    assert entries[0]["position_ids"] == [str(p1), str(p2)]


def test_excerpt_lines_outside_the_package_are_reported() -> None:
    entries = [{"document_id": "d", "position_ids": ["in", "out"]}]
    assert lines_outside_scope(entries, {"in"}) == [
        {"rule_id": "tendering.excerpt.lines_in_scope", "document_id": "d", "position_id": "out"}
    ]
    assert lines_outside_scope(entries, set()) == []


def test_award_by_section_lists_only_the_sections_the_package_covers() -> None:
    from app.modules.tendering.section_award import package_sections

    def row(rid: str, parent: str | None, unit: str) -> SimpleNamespace:
        return SimpleNamespace(id=rid, parent_id=parent, unit=unit)

    bill = [
        row("s1", None, "section"),
        row("a", "s1", "m2"),
        row("s2", None, "section"),
        row("b", "s2", "m2"),
        row("c", "s2", "m"),
    ]
    assert package_sections(bill, {"b", "c"}, set()) == ["s2"]
    assert package_sections(bill, set(), set()) == ["s1", "s2"]
    assert package_sections(bill, {"b"}, {"s1"}) == ["s1", "s2"]
