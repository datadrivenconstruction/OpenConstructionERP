# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Topic input that the database cannot hold is refused as 422, not a 500 on flush."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.modules.bcf.schemas import TopicCreate, TopicUpdate


@pytest.mark.parametrize(
    ("field", "size"),
    [("topic_type", 101), ("topic_status", 101), ("priority", 101), ("stage", 101), ("assigned_to", 256)],
)
def test_overlong_values_are_refused(field, size):
    with pytest.raises(ValidationError):
        TopicCreate(title="Duct through beam", **{field: "x" * size})
    with pytest.raises(ValidationError):
        TopicUpdate(**{field: "x" * size})


@pytest.mark.parametrize("field", ["title", "topic_status", "labels", "reference_links"])
def test_required_columns_cannot_be_nulled_by_a_patch(field):
    with pytest.raises(ValidationError):
        TopicUpdate(**{field: None})


def test_nullable_fields_can_be_cleared_and_omitted_fields_stay_unset():
    patch = TopicUpdate(assigned_to=None, due_date=None, priority=None)
    assert patch.model_dump(exclude_unset=True) == {"assigned_to": None, "due_date": None, "priority": None}
    assert TopicUpdate(topic_status="Closed").model_dump(exclude_unset=True) == {"topic_status": "Closed"}
