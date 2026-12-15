# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Takeoff scale validation rules run through the shared rule registry."""

from __future__ import annotations

import pytest

from app.core.validation.engine import ValidationContext, rule_registry
from app.modules.takeoff import validators

SQ_FT = 0.3048**2


def _rows() -> list[dict]:
    return [
        {"id": "u", "type": "area", "page": 1, "measurement_value": 10.0, "volume": None, "metadata_": {}},
        {
            "id": "m",
            "type": "area",
            "page": 2,
            "measurement_value": 300 * SQ_FT,
            "volume": None,
            "metadata_": {"drawing_annotation": {"text": "375 SF"}},
        },
    ]


@pytest.mark.asyncio
async def test_rules_are_registered_in_their_own_set() -> None:
    ids = {r.rule_id for r in rule_registry.get_rules_for_sets([validators.RULE_SET])}
    assert ids == {"takeoff.scale.uncalibrated_page", "takeoff.scale.annotation_mismatch"}


@pytest.mark.asyncio
async def test_uncalibrated_page_and_annotation_mismatch_are_reported() -> None:
    scales = {"byPage": {"2": {"pixelsPerUnit": 59.0551, "unitLabel": "m"}}}
    ctx = ValidationContext(data={"page_scales": scales, "measurements": _rows()})
    uncal = await validators.UncalibratedPageRule().validate(ctx)
    assert [r.details["page"] for r in uncal] == [1]
    mismatch = await validators.AnnotationMismatchRule().validate(ctx)
    assert len(mismatch) == 1
    assert mismatch[0].element_ref == "m"
    assert mismatch[0].details["diff_pct"] == pytest.approx(-20.0, abs=0.1)


@pytest.mark.asyncio
async def test_rules_stay_silent_without_measurements() -> None:
    ctx = ValidationContext(data={"page_scales": None})
    assert await validators.UncalibratedPageRule().validate(ctx) == []
    assert await validators.AnnotationMismatchRule().validate(ctx) == []
