# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A task whose stored checklist holds plain texts is still shown."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.modules.tasks.models import Task
from app.modules.tasks.router import _to_response
from app.modules.tasks.schemas import TaskUpdate


def _task(checklist: Any) -> Task:
    now = datetime(2026, 5, 6, tzinfo=UTC)
    return Task(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        task_type="task",
        title="Shell",
        checklist=checklist,
        persons_involved=[],
        bim_element_ids=[],
        status="open",
        priority="normal",
        is_private=False,
        metadata_={},
        created_at=now,
        updated_at=now,
    )


def test_plain_texts_are_open_entries() -> None:
    done = {"id": "1", "text": "Schalung prüfen", "completed": True}
    answer = _to_response(_task(["Bewehrung prüfen", done, "", None]))
    assert answer.checklist == [{"id": None, "text": "Bewehrung prüfen", "completed": False}, done]
    assert answer.checklist_progress == 50.0


def test_the_shown_entries_can_be_saved_again() -> None:
    answer = _to_response(_task(["a", 7]))
    assert [entry.text for entry in TaskUpdate(checklist=answer.checklist).checklist or []] == ["a", "7"]


@pytest.mark.parametrize("stored", [None, [], {}, "text"])
def test_no_list_is_an_empty_checklist(stored: Any) -> None:
    answer = _to_response(_task(stored))
    assert (answer.checklist, answer.checklist_progress) == ([], 0.0)
