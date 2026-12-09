# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The project's display unit system (metric or imperial) is saved on the project, owner-only."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.projects.router import update_project
from app.modules.projects.schemas import ProjectUpdate


@pytest.mark.parametrize("value", ["metric", "imperial"])
def test_a_known_unit_system_is_accepted(value: str) -> None:
    patch = ProjectUpdate(metadata={"unit_system": value})
    assert patch.model_dump(exclude_unset=True) == {"metadata": {"unit_system": value}}


@pytest.mark.parametrize("value", ["Imperial", "us", "", None, 1])
def test_any_other_unit_system_is_refused(value: object) -> None:
    with pytest.raises(ValidationError):
        ProjectUpdate(metadata={"unit_system": value})


def test_other_metadata_is_untouched() -> None:
    assert ProjectUpdate(metadata={"note": "x"}).metadata == {"note": "x"}


class _Service:
    def __init__(self, owner: uuid.UUID) -> None:
        self.project = SimpleNamespace(owner_id=owner)
        self.updated = False

    async def get_project(self, _pid: uuid.UUID) -> SimpleNamespace:
        return self.project

    async def update_project(self, *_a: object, **_k: object) -> None:
        self.updated = True
        raise AssertionError("must not be reached")


@pytest.mark.asyncio
async def test_a_stranger_cannot_change_the_unit_system() -> None:
    service = _Service(uuid.uuid4())
    with pytest.raises(HTTPException) as err:
        await update_project(
            uuid.uuid4(),
            ProjectUpdate(metadata={"unit_system": "imperial"}),
            str(uuid.uuid4()),
            {"role": "estimator"},
            service,  # type: ignore[arg-type]
        )
    assert err.value.status_code == 403
    assert service.updated is False
