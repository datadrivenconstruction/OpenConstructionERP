# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Matching the lines of a formal revision with the bill it was raised from (no database)."""

from __future__ import annotations

import uuid

from app.modules.boq.revision_lines import RevisionBill, RevisionLine, resolve_lineage


def _line(ordinal: str, text: str, *, origin: uuid.UUID | None = None, code: str = "", co: bool = False):
    return RevisionLine(
        id=uuid.uuid4(),
        ordinal=ordinal,
        description=text,
        unit="m2",
        total="1",
        origin=str(origin) if origin else "",
        reference_code=code,
        from_change_order=co,
    )


def _bill(*lines: RevisionLine, parent: RevisionBill | None = None, linked: bool = False) -> RevisionBill:
    return RevisionBill(
        id=uuid.uuid4(), name="B", parent_id=parent.id if parent else None, lines=lines, lines_linked=linked
    )


def test_a_linked_copy_shares_its_key_through_every_revision() -> None:
    slab = _line("1", "Slab")
    r0 = _bill(slab)
    r1_slab, extra = _line("7", "Slab, renumbered", origin=slab.id), _line("2", "Extra")
    r1 = _bill(r1_slab, extra, parent=r0, linked=True)
    r2_slab, r2_extra = _line("1", "Slab", origin=slab.id), _line("2", "Extra", origin=extra.id)
    r2 = _bill(r2_slab, r2_extra, parent=r1, linked=True)

    # The order the bills arrive in does not matter.
    keys = resolve_lineage([r2, r1, r0]).keys
    assert keys[slab.id] == keys[r1_slab.id] == keys[r2_slab.id]
    assert keys[extra.id] == keys[r2_extra.id] != keys[slab.id]


def test_a_copy_inside_the_revision_is_new_work_even_with_the_same_origin() -> None:
    slab = _line("1", "Slab")
    r0 = _bill(slab)
    first, twin = _line("1", "Slab", origin=slab.id), _line("1.1", "Slab", origin=slab.id)
    lineage = resolve_lineage([r0, _bill(first, twin, parent=r0, linked=True)])
    assert lineage.keys[first.id] == lineage.keys[slab.id]
    assert lineage.keys[twin.id] == str(twin.id)
    assert not lineage.doubtful


def test_an_older_revision_is_paired_by_code_then_number_then_text() -> None:
    by_code, by_number, by_text = _line("1", "A", code="R-1"), _line("2", "B"), _line("3", "C")
    r0 = _bill(by_code, by_number, by_text)
    c1, c2, c3 = _line("9", "A reworded", code="R-1"), _line("2", " b "), _line("8", "C")
    added = _line("4", "D")
    lineage = resolve_lineage([r0, _bill(c1, c2, c3, added, parent=r0)])
    assert [lineage.keys[c.id] for c in (c1, c2, c3)] == [str(o.id) for o in (by_code, by_number, by_text)]
    # Every original is accounted for, so the remaining line can only be new.
    assert lineage.keys[added.id] == str(added.id)
    assert not lineage.doubtful


def test_leftovers_on_both_sides_of_an_older_revision_are_doubtful_but_a_change_order_line_is_not() -> None:
    slab, walls = _line("1", "Slab"), _line("2", "Walls")
    r0 = _bill(slab, walls)
    same, unclear = _line("1", "Slab"), _line("5", "Walls, revised text")
    change = _line("CO-1.001", "Extra wall", co=True)
    lineage = resolve_lineage([r0, _bill(same, unclear, change, parent=r0)])
    assert lineage.doubtful == {str(walls.id), str(unclear.id)}
    assert lineage.keys[change.id] == str(change.id)


def test_equal_lines_that_cannot_be_told_apart_are_doubtful() -> None:
    a, b = _line("1", "Door"), _line("1", "Door")
    r0 = _bill(a, b)
    c, d = _line("1", "Door"), _line("1", "Door")
    assert resolve_lineage([r0, _bill(c, d, parent=r0)]).doubtful == {str(x.id) for x in (a, b, c, d)}
