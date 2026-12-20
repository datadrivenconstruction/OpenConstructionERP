# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Next number in a register of prefixed, zero-padded codes (``VR-0004``, ``PC-0012``).

Registers numbered as "rows so far plus one" hand out a number that is already
taken as soon as a row before the last one is deleted: three requests, the
second deleted, and the next one is numbered like the third. Where the code is
unique that is an integrity error on every create from then on; where it is not,
two payment applications carry the same number. The next number is one past the
highest number in use instead, and never below the old count-based answer.
"""

from __future__ import annotations

import re
from collections.abc import Iterable


def next_sequence_code(prefix: str, existing: Iterable[str | None], *, width: int, floor: int = 0) -> str:
    """Return ``prefix`` followed by one past the highest number used under it.

    Args:
        prefix: The fixed part of the code, e.g. ``"VR-"``.
        existing: Codes already in the register; codes in another shape are ignored.
        width: Zero padding of the number.
        floor: The lowest number to count up from, usually the row count.

    Returns:
        The next free code, e.g. ``"VR-0004"``.
    """
    pattern = re.compile(rf"^{re.escape(prefix)}([0-9]+)$")
    highest = floor
    for code in existing:
        match = pattern.match(code or "")
        if match:
            highest = max(highest, int(match.group(1)))
    return f"{prefix}{highest + 1:0{width}d}"
