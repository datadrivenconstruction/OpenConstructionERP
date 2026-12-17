"""A site and landscape bill is not missing concrete, metal or electrical work."""

from __future__ import annotations

import asyncio

from app.core.validation.engine import ValidationContext
from app.core.validation.rules import MasterFormatCompleteness


def _run(codes: list[str]) -> list:
    positions = [
        {"id": str(i), "ordinal": str(i), "classification": {"masterformat": code}} for i, code in enumerate(codes)
    ]
    ctx = ValidationContext(
        data={"positions": positions},
        project_id="00000000-0000-0000-0000-000000000000",
        region="US",
        standard="masterformat",
    )
    return asyncio.run(MasterFormatCompleteness().validate(ctx))


def test_landscape_only_bill_raises_no_missing_division() -> None:
    assert _run(["32 90 00", "32 12 16", "31 23 00", "01 50 00"]) == []


def test_building_bill_still_names_the_missing_core_divisions() -> None:
    failed = [r.details["required_div"] for r in _run(["03 30 00", "32 90 00"]) if not r.passed]
    assert failed == ["05", "26"]
