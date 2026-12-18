# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A line added to a section is numbered in the scheme its lines already use.

The browser twin is covered by ``features/boq/__tests__/nextOrdinal.test.ts``.
"""

import pytest

from app.modules.boq.service import _next_suffix


@pytest.mark.parametrize(
    ("siblings", "expected"),
    [
        ([], "10"),
        (["10", "20"], "30"),
        (["10", "15", "20"], "30"),
        (["001", "002", "003", "004", "005"], "006"),
        (["0010", "0020", "0030"], "0040"),
        (["1", "2", "3"], "04"),
        (["02"], "03"),
    ],
)
def test_the_next_number_continues_the_sections_own_scheme(siblings: list[str], expected: str) -> None:
    assert _next_suffix(siblings) == expected
