# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Sheet-set completeness without a database: matching, verdicts, ranges and the import reader."""

from __future__ import annotations

import io
from datetime import date

import pytest

from app.modules.design_management import completeness as cp

TODAY = date(2026, 12, 1)


def _c(cid: str, code: str, seq: str | None = None, suit: str | None = "S4", **kw) -> cp.Candidate:
    return cp.Candidate(container_id=cid, code=code, sequence=seq, suitability=suit, **kw)


def _expected(*codes: str, **kw) -> list[cp.Expected]:
    return [cp.Expected(code=c, **kw) for c in codes]


def test_ten_of_twelve_names_the_two_missing_sheets() -> None:
    expected = _expected(*cp.code_range(1, 12))
    have = [_c(f"c{n}", f"A-{n:03d}", f"{n:03d}", linked=True) for n in range(1, 11)]
    v = cp.evaluate(expected, have, default_target="S4", today=TODAY)
    assert (v.state, v.expected, v.present, v.ok) == ("incomplete", 12, 10, 10)
    assert v.missing == ["011", "012"]
    assert cp.headline(v.summary()) == "10 of 12, missing 011, 012"


def test_all_present_at_the_target_is_complete() -> None:
    v = cp.evaluate(
        _expected("001", "002"), [_c("a", "X-1", "1"), _c("b", "X-2", "2")], default_target="S3", today=TODAY
    )
    assert v.state == "complete" and not v.missing and not v.wrong_status


def test_a_sheet_below_its_required_status_is_wrong_status_not_missing() -> None:
    expected = [cp.Expected("001"), cp.Expected("002", required_suitability="A1")]
    v = cp.evaluate(expected, [_c("a", "X-001"), _c("b", "X-002", suit="S4")], default_target="S4", today=TODAY)
    assert v.state == "incomplete"
    assert (v.missing, v.wrong_status, v.present) == ([], ["002"], 2)


def test_full_code_wins_over_a_sequence_and_each_container_counts_once() -> None:
    expected = _expected("ARC-001", "001")
    have = [_c("full", "ARC-001", "001"), _c("other", "STR-001", "001")]
    v = cp.evaluate(expected, have, default_target="S4", today=TODAY)
    by_code = {s.code: s.container_id for s in v.sheets}
    assert by_code == {"ARC-001": "full", "001": "other"}


def test_a_pinned_container_satisfies_its_sheet_whatever_its_code() -> None:
    v = cp.evaluate(
        [cp.Expected("007", container_id="odd")], [_c("odd", "LEGACY-NAME")], default_target=None, today=TODAY
    )
    assert v.state == "complete"


def test_padding_and_case_do_not_matter() -> None:
    v = cp.evaluate(_expected("0011", "b-2"), [_c("x", "Q-11"), _c("y", "B-2")], default_target="S0", today=TODAY)
    assert v.state == "complete"


def test_linked_drawings_that_match_nothing_are_extras_and_archived_ones_are_ignored() -> None:
    have = [
        _c("a", "A-001", "001", linked=True),
        _c("b", "A-099", "099", linked=True),
        _c("z", "A-002", "002", linked=True, cde_state="archived"),
    ]
    v = cp.evaluate(_expected("001", "002"), have, default_target="S4", today=TODAY)
    assert v.extras == ["A-099"]
    assert v.missing == ["002"]


def test_no_revision_is_missing() -> None:
    v = cp.evaluate(_expected("001"), [_c("a", "A-001", has_revision=False)], default_target="S0", today=TODAY)
    assert v.missing == ["001"]


def test_late_is_overdue_undelivered_or_delivered_after_the_due_date() -> None:
    expected = [
        cp.Expected("001", due_date="2026-11-01"),
        cp.Expected("002", due_date="2026-11-01"),
        cp.Expected("003", due_date="2026-11-01"),
        cp.Expected("004", due_date="2027-01-01"),
    ]
    have = [
        _c("a", "A-001", revision_date="2026-10-20"),
        _c("b", "A-002", revision_date="2026-11-15"),
    ]
    v = cp.evaluate(expected, have, default_target="S4", today=TODAY)
    assert v.late == ["002", "003"]
    # Lateness moves with the clock and is not part of what announces a change.
    assert "002" not in v.signature.split("|")[-1]


def test_optional_sheets_do_not_decide_the_verdict() -> None:
    expected = [cp.Expected("001"), cp.Expected("002", required=False)]
    v = cp.evaluate(expected, [_c("a", "A-001")], default_target="S4", today=TODAY)
    assert (v.state, v.expected) == ("complete", 1)


def test_without_a_list_the_planned_count_gives_a_count_only_verdict() -> None:
    have = [_c("a", "A-1", linked=True), _c("b", "A-2", linked=True, suit="S1")]
    v = cp.evaluate([], have, default_target="S4", today=TODAY, planned_count=3)
    assert (v.state, v.derived, v.expected, v.present, v.ok, v.missing) == ("incomplete", True, 3, 2, 1, [])
    assert cp.evaluate([], have, default_target="S4", today=TODAY).state == "no_plan"
    assert cp.evaluate(_expected("1"), [], default_target=None, today=TODAY, waived=True).state == "waived"


def test_code_range_pads_prefixes_and_refuses_bad_ranges() -> None:
    assert cp.code_range(1, 3) == ["001", "002", "003"]
    assert cp.code_range(101, 102, pad=0, prefix="A-") == ["A-101", "A-102"]
    for start, end in ((5, 4), (1, cp.MAX_RANGE + 1)):
        with pytest.raises(ValueError, match="range_"):
            cp.code_range(start, end)


def test_csv_import_reads_semicolons_iso_and_dotted_dates() -> None:
    text = "Sheet;Title;Status;Due;Required\n001;Ground floor;S4;2026-12-20;yes\n2;Roof;a1;20.01.2027;no\n"
    r = cp.read_upload("plan.csv", text.encode("utf-8-sig"))
    assert not r.errors
    assert r.rows[0] == {
        "code": "001",
        "title": "Ground floor",
        "required_suitability": "S4",
        "due_date": "2026-12-20",
        "required": True,
        "note": "",
    }
    assert (r.rows[1]["required_suitability"], r.rows[1]["due_date"], r.rows[1]["required"]) == (
        "A1",
        "2027-01-20",
        False,
    )


def test_csv_import_reports_every_bad_row() -> None:
    text = "code,status,due\n001,S9,\n001,,\n002,,31/12/2026\n"
    r = cp.read_upload("plan.csv", text.encode())
    assert [e["code"] for e in r.errors] == ["import_suitability_invalid", "import_date_invalid"]
    assert cp.read_upload("plan.csv", b"title\nx\n").errors[0]["code"] == "import_no_code_column"
    assert cp.read_upload("plan.pdf", b"%PDF").errors[0]["code"] == "import_unreadable"


def test_xlsx_import_reads_numbers_and_date_cells() -> None:
    from datetime import datetime

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Number", "Name", "Deadline"])
    ws.append([11, "Section A", datetime(2027, 2, 1)])
    ws.append(["A-012", "Section B", None])
    buf = io.BytesIO()
    wb.save(buf)
    r = cp.read_upload("plan.xlsx", buf.getvalue())
    assert not r.errors
    assert [(x["code"], x["title"], x["due_date"]) for x in r.rows] == [
        ("11", "Section A", "2027-02-01"),
        ("A-012", "Section B", None),
    ]


def test_missing_rows_list_every_sheet_not_delivered_as_required() -> None:
    v = cp.evaluate(
        [cp.Expected("001", due_date="2026-01-01"), cp.Expected("002")],
        [_c("a", "A-001", revision_date="2026-02-01")],
        default_target="S4",
        today=TODAY,
    )
    rows = cp.missing_rows(v.as_dict())
    assert [r[0] for r in rows] == ["001", "002"]
    assert rows[0][2] == "ok" and rows[0][6] == "yes"
    assert rows[1][2] == "missing"
