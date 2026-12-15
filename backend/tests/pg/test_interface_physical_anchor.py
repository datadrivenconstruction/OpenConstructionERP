# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A physical interface carries where the two elements meet: a sheet pin and BIM elements."""

from __future__ import annotations

import uuid

import pytest

from app.modules.interface_management.schemas import InterfaceCreate, InterfaceResponse, InterfaceUpdate
from app.modules.interface_management.service import InterfaceManagementService
from app.modules.projects.models import Project
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio

ANCHOR = {
    "sheet": {"document_id": "doc-1", "page": 2, "x": 0.4, "y": 0.6},
    "model": {"bim_model_id": "m-1", "element_stable_ids": ["duct-17", "beam-4"]},
}


async def _project(session) -> uuid.UUID:
    owner = User(email=f"{uuid.uuid4().hex[:8]}@example.test", hashed_password="x", full_name="O")
    session.add(owner)
    await session.flush()
    project = Project(name="Interfaces", owner_id=owner.id)
    session.add(project)
    await session.flush()
    return project.id


async def test_a_physical_interface_stores_and_returns_its_sheet_and_model_anchor(pg_session) -> None:
    pid = await _project(pg_session)
    svc = InterfaceManagementService(pg_session)
    created = await svc.create_interface(
        pid,
        InterfaceCreate(
            reference="IF-P-1",
            title="Duct through beam",
            interface_type="physical",
            owner_party="MEP",
            accepter_party="Structure",
            location="Level 3, grid C/4",
            location_anchor=ANCHOR,
        ),
        None,
    )
    out = InterfaceResponse.model_validate(created)
    assert out.location_anchor["model"]["element_stable_ids"] == ["duct-17", "beam-4"]
    assert out.location_anchor["sheet"]["page"] == 2

    moved = {**ANCHOR, "model": {"bim_model_id": "m-1", "element_stable_ids": ["duct-17"]}}
    updated = await svc.update_interface(pid, created.id, InterfaceUpdate(location_anchor=moved))
    assert InterfaceResponse.model_validate(updated).location_anchor["model"]["element_stable_ids"] == ["duct-17"]
    assert updated.anchor_document_id == "doc-1"
    from app.modules.issue_anchors.sources import get_source

    source = get_source("interface")
    assert source is not None and source.model() is type(created)
    assert source.read_anchor(updated)["sheet"]["document_id"] == "doc-1"
    cleared = await svc.update_interface(pid, created.id, InterfaceUpdate(location_anchor=None))
    assert cleared.location_anchor is None and cleared.anchor_document_id is None


async def test_an_anchor_with_no_place_is_refused() -> None:
    with pytest.raises(ValueError):
        InterfaceCreate(reference="IF-P-2", title="x", location_anchor={"origin": "manual"})
